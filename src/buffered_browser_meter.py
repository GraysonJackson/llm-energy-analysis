"""Fetch device-side samples in pages and align them to the PC monotonic clock."""

import csv
import hashlib
import math
import secrets
import time
from threading import Event, Thread

from check_shelly_buffer import Shelly, install
from pilot_power import NoInitialReading, integrate
from run_direct_pilot import ROOT, persist, utc_now


CODE = ROOT / 'tools/shelly_browser_buffer.js'
MAX_ANCHOR_RTT = 0.25
GUARD_SEC = 0.05
DEADLINE_SEC = 35
MAX_GAP_SEC = 2.5


def align_clock(anchors, start, end):
    trusted = [item for item in anchors if item[2] - item[1] <= MAX_ANCHOR_RTT]
    prior = [item for item in trusted if item[2] <= start]
    later = [item for item in trusted if item[1] >= end]
    if not prior or not later:
        return None, 'no low-latency clock readings bracket the window'
    first, last = prior[-1], later[0]
    start_uptime, end_uptime = first[0], last[0]
    if end_uptime <= start_uptime:
        return None, 'device uptime did not advance'
    pc_first, pc_last = (first[1] + first[2]) / 2, (last[1] + last[2]) / 2
    scale = (pc_last - pc_first) / (end_uptime - start_uptime)
    bound = max(first[2] - first[1], last[2] - last[1]) / 2 + GUARD_SEC
    skew_limit = 0.0005 + 2 * bound / (end_uptime - start_uptime)
    if abs(scale - 1) > skew_limit:
        return None, 'device and PC clocks disagree over the measured window'
    for uptime, before, after in trusted:
        if start_uptime <= uptime <= end_uptime:
            predicted = pc_first + (uptime - start_uptime) * scale
            if not before - bound <= predicted <= after + bound:
                return None, 'an intermediate clock reading disagrees with the alignment'
    return {'device_anchor_sec': start_uptime, 'pc_anchor_sec': pc_first,
            'scale': scale, 'alignment_guard_sec': bound, 'first_anchor': first, 'last_anchor': last}, None


class BufferedMeter:
    def __init__(self, http, base_url, folder):
        self.meter = Shelly(http, base_url)
        self.folder = folder
        self.epoch = None
        self.script_id = None
        self.record = {'script_name': 'llm-meter-' + secrets.token_hex(5), 'started_utc': utc_now(), 'cleanup': 'not_needed'}

    def save(self):
        persist(self.folder / 'buffer_check.json', self.record)

    def __enter__(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        code = CODE.read_text(encoding='utf-8')
        self.record.update(device=self.meter.device(), cleanup='pending', script_sha256=hashlib.sha256(code.encode()).hexdigest())
        self.save()
        try:
            self.script_id = install(self.meter, self.record, code)
            self.record['script_id'] = self.script_id
            self.save()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *unused):
        try:
            self.meter.cleanup(self.record)
            self.record['cleanup'] = 'verified_absent'
            print('Shelly temporary sampler removed.', flush=True)
        except (RuntimeError, ValueError, OSError, KeyError, TypeError) as exc:
            self.record.update(cleanup='needs_cleanup', cleanup_error=str(exc))
            print(f"Shelly cleanup needs review. Evidence: {self.folder}", flush=True)
        self.record['ended_utc'] = utc_now()
        self.save()

    def page(self, cursor, samples, anchors):
        path = f'/script/{self.script_id}/samples' + (f'?{cursor}' if cursor is not None else '')
        before = time.monotonic()
        page = self.meter.request('GET', path, attempts=1)
        after = time.monotonic()
        if self.epoch is None:
            self.epoch = page['epoch']
        if page['epoch'] != self.epoch:
            raise ValueError('Shelly sampler restarted during the run')
        if type(page['now']) is not int or page['now'] < page['epoch']:
            raise ValueError('Invalid Shelly clock reading')
        first, latest, rows = page['first'], page['next'], page['rows']
        if not 0 <= first <= first + len(rows) <= latest or (cursor is not None and first < cursor):
            raise ValueError('Invalid Shelly sample sequence')
        anchors.append((page['now'] / 1000, before, after))
        for index, (stamp, watts) in enumerate(rows, first):
            if (type(stamp) is not int or not self.epoch <= stamp <= page['now'] or
                    (samples and stamp <= samples[-1][1])):
                raise ValueError('Shelly sample time is invalid or repeated')
            if watts is not None and (type(watts) not in (int, float) or not math.isfinite(watts) or watts < 0):
                raise ValueError('Shelly returned invalid wattage')
            samples.append((index, stamp, watts))
        return first + len(rows), latest

    def record_window(self, path, action):
        samples, anchors = [], []
        deadline = time.monotonic() + DEADLINE_SEC
        cursor = None
        while time.monotonic() < deadline:
            try:
                tail = []
                cursor, _ = self.page(None, tail, anchors)
                if len(tail) >= 2 and anchors[-1][2] - anchors[-1][1] <= MAX_ANCHOR_RTT:
                    # Re-read this small tail so the samples bracketing start are saved.
                    cursor = max(0, cursor - 3)
                    break
            except RuntimeError:
                pass
            time.sleep(1)
        else:
            raise NoInitialReading('No low-latency clock reading from the buffered Shelly')

        stop = Event()
        errors = []

        def poll():
            nonlocal cursor
            while not stop.is_set():
                try:
                    cursor, latest = self.page(cursor, samples, anchors)
                except RuntimeError:
                    stop.wait(2)
                    continue
                except (ValueError, KeyError, TypeError) as exc:
                    errors.append(str(exc))
                    return
                if cursor == latest:
                    stop.wait(4)

        worker = Thread(target=poll, daemon=True)
        origin = time.monotonic()
        worker.start()
        try:
            result = action(origin)
        finally:
            end = time.monotonic()
            stop.set()
            worker.join()
            deadline = end + DEADLINE_SEC
            clock = None
            issue = None
            while not errors and time.monotonic() < deadline:
                try:
                    cursor, latest = self.page(cursor, samples, anchors)
                except RuntimeError:
                    time.sleep(1)
                    continue
                except (ValueError, KeyError, TypeError) as exc:
                    errors.append(str(exc))
                    break
                clock, issue = align_clock(anchors, origin, end)
                if clock and samples and cursor == latest:
                    aligned_end = clock['pc_anchor_sec'] + (samples[-1][1] / 1000 - clock['device_anchor_sec']) * clock['scale']
                    if aligned_end >= end + clock['alignment_guard_sec']:
                        break
                time.sleep(1)
            trace = write_trace(path, samples, anchors, clock, errors[0] if errors else issue, origin, end)
        return result, trace


def write_trace(path, samples, anchors, clock, issue, origin, end):
    aligned = []
    previous_sequence = None
    with path.open('x', newline='', encoding='utf-8') as file:
        writer = csv.writer(file)
        writer.writerow(['sequence', 'device_uptime_ms', 'aligned_elapsed_sec', 'power_w', 'status'])
        for sequence, stamp, power in samples:
            elapsed = None
            if clock is not None and not issue:
                elapsed = clock['pc_anchor_sec'] + (stamp / 1000 - clock['device_anchor_sec']) * clock['scale'] - origin
                if previous_sequence is not None and sequence > previous_sequence + 1:
                    missing_time = (aligned[-1][0] + elapsed) / 2
                    aligned.append((missing_time, None))
                    writer.writerow([previous_sequence + 1, '', missing_time, '', 'sequence_gap'])
                aligned.append((elapsed, power))
            writer.writerow([sequence, stamp, elapsed, power, 'ok' if power is not None else 'unavailable'])
            previous_sequence = sequence
    duration = end - origin
    gross, integration_issue = integrate(aligned, 0, duration, MAX_GAP_SEC)
    if gross is not None:
        bound = clock['alignment_guard_sec']
        _, integration_issue = integrate(aligned, -bound, duration + bound, MAX_GAP_SEC)
        if integration_issue:
            gross = None
    thirds = []
    if gross is not None and duration >= 30:
        third = duration / 3
        for i in range(3):
            energy, _ = integrate(aligned, i * third, duration if i == 2 else (i + 1) * third, MAX_GAP_SEC)
            thirds.append(energy / third if energy is not None else None)
    evidence = path.with_suffix('.clock.json')
    persist(evidence, {'anchors': anchors, 'alignment': clock, 'issue': issue, 'pc_start': origin, 'pc_end': end})
    return {'started_elapsed_sec': 0.0, 'ended_elapsed_sec': duration, 'duration_sec': duration,
            'attempted_samples': len(samples), 'max_allowed_gap_sec': MAX_GAP_SEC, 'gross_joules': gross,
            'mean_watts': gross / duration if gross is not None else None, 'third_means_watts': thirds,
            'energy_unavailable_reason': issue or integration_issue, 'trace_file': path.name, 'clock_file': evidence.name,
            'alignment_guard_sec': clock['alignment_guard_sec'] if clock and not issue else None}
