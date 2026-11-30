"""Pilot device-side Shelly sampling without changing relay or Wi-Fi settings."""

import argparse
import csv
import hashlib
import json
import math
import re
import secrets
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import yaml

from pilot_power import integrate
from power_monitor import PowerMonitor
from run_benchmark_day import meter_lock
from run_direct_pilot import ROOT, baseline_drift_reason, persist, utc_now


SCRIPT = ROOT / 'tools/shelly_buffer_pilot.js'
NAME_PATTERN = re.compile(r'llm-meter-[0-9a-f]{10}')
SAMPLES = 124
GAP_SEC = 2.5


class Shelly:
    def __init__(self, session, base_url):
        self.session, self.base_url = session, base_url

    def request(self, method, path, body=None, attempts=6):
        for attempt in range(attempts):
            try:
                with self.session.request(method, self.base_url + path, json=body, timeout=2.5,
                                          allow_redirects=False) as reply:
                    if reply.status_code in (401, 403):
                        raise RuntimeError('The meter requires authentication for this operation')
                    if reply.status_code != 200:
                        raise requests.HTTPError(f'Meter returned HTTP {reply.status_code}')
                    return reply.json()
            except (requests.RequestException, ValueError) as exc:
                if attempt + 1 == attempts:
                    raise RuntimeError(f'Meter request failed for {path} ({type(exc).__name__})') from exc
                time.sleep(1)

    def rpc(self, method, params=None, attempts=6):
        if params is None:
            return self.request('GET', f'/rpc/{method}', attempts=attempts)
        message = {'id': 1, 'method': method, 'params': params}
        if len(json.dumps(message).encode('utf-8')) > 2400:
            raise ValueError('Shelly RPC body exceeds the pilot limit')
        frame = self.request('POST', '/rpc', message, attempts)
        if isinstance(frame, dict) and frame.get('error'):
            error = frame['error']
            raise RuntimeError(f"{method} returned RPC error {error.get('code', 'unavailable')}")
        if frame is None and method == 'Script.Delete':
            return None
        if not isinstance(frame, dict) or 'result' not in frame:
            raise RuntimeError(f'{method} returned an unexpected RPC response')
        return frame['result']

    def device(self):
        info = self.rpc('Shelly.GetDeviceInfo')
        return {'model': info['model'], 'firmware': info['ver'],
                'identity_sha256': hashlib.sha256(info['id'].encode()).hexdigest()}

    def find_script(self, name):
        if not NAME_PATTERN.fullmatch(name):
            raise ValueError('Invalid pilot script name')
        matches = [x for x in self.rpc('Script.List')['scripts'] if x['name'] == name]
        if len(matches) > 1:
            raise RuntimeError('Pilot script name is ambiguous. Review the device script list.')
        return matches[0] if matches else None

    def cleanup(self, record):
        if self.device()['identity_sha256'] != record['device']['identity_sha256']:
            raise RuntimeError('The configured device differs from the one used for the pilot')
        script = self.find_script(record['script_name'])
        if script is not None:
            if script['running']:
                self.rpc('Script.Stop', {'id': script['id']})
            try:
                self.rpc('Script.Delete', {'id': script['id']}, attempts=1)
            except RuntimeError:
                if self.find_script(record['script_name']) is not None:
                    raise
        if self.find_script(record['script_name']) is not None:
            raise RuntimeError('The meter still lists the pilot script')


def trace_metrics(rows):
    if len(rows) != SAMPLES:
        raise ValueError('Buffered trace has the wrong number of samples')
    samples = []
    for stamp, watts in rows:
        if type(stamp) is not int or stamp < 0 or (samples and stamp / 1000 <= samples[-1][0]):
            raise ValueError('Device timestamps must be nonnegative and increasing')
        if watts is not None and (type(watts) not in (int, float) or not math.isfinite(watts) or watts < 0):
            raise ValueError('Invalid device wattage in buffered trace')
        samples.append((stamp / 1000, watts))
    start, end = samples[0][0], samples[-1][0]
    gross, issue = integrate(samples, start, end, GAP_SEC)
    part = (end - start) / 3
    means = []
    for index in range(3):
        stop = end if index == 2 else start + (index + 1) * part
        joules, _ = integrate(samples, start + index * part, stop, GAP_SEC)
        means.append(joules / part if joules is not None else None)
    summary = {'valid_samples': sum(watts is not None for _, watts in samples), 'attempted_samples': len(samples),
               'duration_sec': end - start, 'max_gap_sec': max(b[0] - a[0] for a, b in zip(samples, samples[1:])),
               'gross_joules': gross, 'mean_watts': gross / (end - start) if gross is not None else None,
               'third_means_watts': means}
    span_issue = 'Device buffer does not span at least 120 seconds' if end - start < 120 else None
    summary['issue'] = issue or span_issue or baseline_drift_reason(summary, 'buffered idle')
    return summary


def install(meter, record, code):
    name = record['script_name']
    try:
        script_id = meter.rpc('Script.Create', {'name': name}, attempts=1)['id']
    except RuntimeError:
        entry = meter.find_script(name)
        if entry is None:
            raise
        script_id = entry['id']
    config = meter.rpc('Script.GetConfig', {'id': script_id})
    if config['name'] != name or config['enable'] is not False:
        raise RuntimeError('Could not confirm a non-autostart pilot script')
    meter.rpc('Script.PutCode', {'id': script_id, 'code': code, 'append': False})
    uploaded = meter.rpc('Script.GetCode', {'id': script_id})
    if uploaded['left'] != 0 or uploaded['data'] != code:
        raise RuntimeError('Could not verify the exact uploaded pilot code')
    meter.rpc('Script.Start', {'id': script_id})
    return script_id


def retrieve(meter, script_id, record, save):
    base = f'/script/{script_id}'
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        before = time.monotonic()
        try:
            status = meter.request('GET', f'{base}/status', attempts=1)
        except RuntimeError:
            time.sleep(3)
            continue
        after = time.monotonic()
        record.setdefault('clock_observations', []).append({'device_uptime_ms': status['now'],
            'pc_before_monotonic_sec': before, 'pc_after_monotonic_sec': after})
        if status['done'] and status['count'] == SAMPLES:
            break
        time.sleep(5)
    else:
        raise RuntimeError('The on-device sample buffer did not finish or could not be reached')

    rows = []
    for page in range(4):
        item = meter.request('GET', f'{base}/samples{page}')
        if item['started'] != status['started'] or item['first'] != len(rows) or len(item['rows']) != 31:
            raise ValueError('The meter restarted or returned an incomplete buffer page')
        rows.extend(item['rows'])
        record['downloaded_samples'] = rows
        save()
    return rows


def pilot(meter):
    folder = ROOT / 'runs' / datetime.now(timezone.utc).strftime('shelly_buffer_%Y%m%dT%H%M%S_%fZ')
    folder.mkdir(parents=True)
    code = SCRIPT.read_text(encoding='utf-8')
    record = {'started_utc': utc_now(), 'script_name': 'llm-meter-' + secrets.token_hex(5),
              'status': 'started', 'cleanup': 'not_needed', 'script_sha256': hashlib.sha256(code.encode()).hexdigest()}

    def save():
        persist(folder / 'buffer_check.json', record)

    save()
    print(f'Buffered meter evidence: {folder}', flush=True)
    try:
        record['device'] = meter.device()
        record['cleanup'] = 'pending'
        save()
        script_id = install(meter, record, code)
        record['script_id'] = script_id
        save()
        print('Shelly is sampling on-device for about two minutes. Leave the PC idle.', flush=True)
        rows = retrieve(meter, script_id, record, save)
        metrics = trace_metrics(rows)
        with (folder / 'device_power.csv').open('w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(['device_uptime_ms', 'power_w'])
            writer.writerows(rows)
        record.update(metrics=metrics, status='passed' if not metrics['issue'] else 'coverage_review')
    except KeyboardInterrupt:
        record['status'] = 'interrupted'
    except (OSError, KeyError, TypeError, ValueError, RuntimeError) as exc:
        record.update(status='failed', error=str(exc))
    finally:
        if record['cleanup'] == 'pending':
            try:
                meter.cleanup(record)
                record['cleanup'] = 'verified_absent'
            except (KeyError, TypeError, ValueError, RuntimeError) as exc:
                record.update(cleanup='needs_cleanup', cleanup_error=str(exc))
                print(f"Cleanup could not be verified for {record['script_name']}. Evidence: {folder}", flush=True)
        record['ended_utc'] = utc_now()
        save()
    print(f"Buffered check: {record['status']}. Cleanup: {record['cleanup']}.")
    if record.get('error'):
        print(record['error'])
    return 0 if record['status'] == 'passed' and record['cleanup'] == 'verified_absent' else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--execute', action='store_true', help='Install and remove a temporary meter-sampling script')
    mode.add_argument('--cleanup', type=Path, help='Remove only the temporary script recorded in this run folder')
    args = parser.parse_args()
    settings = yaml.safe_load((ROOT / 'config.yaml').read_text(encoding='utf-8'))['shelly']
    with meter_lock(), requests.Session() as http:
        http.trust_env = False
        meter = Shelly(http, PowerMonitor.from_config(settings).base_url)
        if args.cleanup is None:
            return pilot(meter)
        folder = args.cleanup.resolve()
        if folder.parent != (ROOT / 'runs').resolve() or not folder.name.startswith(('shelly_buffer_', 'browser_study_', 'browser_meter_check_')):
            parser.error('Use the printed run folder that contains buffered meter evidence')
        evidence = folder / 'buffer_check.json'
        record = json.loads(evidence.read_bytes())
        meter.cleanup(record)
        record['cleanup'] = 'verified_absent'
        record.pop('cleanup_error', None)
        persist(evidence, record)
        print('Verified that the named Shelly pilot script is absent.')
        return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        print(f'Buffered meter check stopped: {exc}', file=sys.stderr)
        raise SystemExit(1) from None
