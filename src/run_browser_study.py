"""Collect one browser benchmark session while the researcher operates the chat UI."""

import argparse
import csv
import ctypes
import hashlib
import json
import math
import random
import secrets
import sys
import threading
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path

import requests
import yaml
from flask import Flask, Response, abort, jsonify, render_template, request
from werkzeug.serving import WSGIRequestHandler, make_server

from browser_meter import browser_meter
from buffered_browser_meter import BufferedMeter
from pilot_power import NoInitialReading, integrate, record_window
from power_monitor import PowerMonitor
from run_benchmark_day import loaded, meter_lock, repeat_panel, suites
from run_direct_pilot import CONTEXT, DEADLINE, KEEP_ALIVE, OUTPUT_LIMIT, ROOT, THINK, LocalOllama, baseline_drift_reason, persist, utc_now
from score_receipt_pilot import score_attempt


CONDITIONS = {
    'chatgpt-free': ('ChatGPT Free', 'https://chatgpt.com/'),
    'chatgpt-plus': ('ChatGPT Plus', 'https://chatgpt.com/'),
    'gemini-free': ('Gemini Free', 'https://gemini.google.com/'),
    'gemini-plus': ('Gemini paid', 'https://gemini.google.com/'),
    'ollama': ('Local GPT-OSS', None),
}
MODEL = 'gpt-oss:20b'
BASELINE_SECONDS = 120
SESSION_LIMIT = 3 * 60 * 60
OUTCOMES = ('completed', 'rate_limited', 'timeout', 'refusal', 'output_limit', 'error', 'unavailable')


def packet(repetition):
    raw = (ROOT / 'data/browser_study_v1.json').read_bytes()
    study = json.loads(raw)
    direct = repeat_panel(suites())['direct']
    entries = [{**task, **direct['scoring']['criteria'][task['item_id']], 'fresh_chat': True}
               for task in direct['tasks']]
    random.Random(study['shuffle_seeds'][repetition - 1]).shuffle(entries)
    entries.extend({**turn, 'fresh_chat': i == 0, 'turn': i + 1} for i, turn in enumerate(study['multi_turn']))
    fingerprints = {'version': study['version'], 'browser_packet_sha256': hashlib.sha256(raw).hexdigest(),
                    'direct_task_packet_sha256': direct['task_packet_sha256'],
                    'direct_scoring_packet_sha256': direct['scoring_packet_sha256'],
                    'residential_usd_per_kwh': study['residential_arkansas_usd_per_kwh']}
    return entries, fingerprints


def samples_from(path):
    with path.open(newline='', encoding='utf-8') as source:
        reader = csv.DictReader(source)
        if 'aligned_elapsed_sec' in reader.fieldnames:
            return [(float(row['aligned_elapsed_sec']), float(row['power_w']) if row['power_w'] else None)
                    for row in reader if row['aligned_elapsed_sec']]
        return [((float(row['request_start_elapsed_sec']) + float(row['request_end_elapsed_sec'])) / 2,
                 float(row['power_w']) if row['power_w'] else None) for row in reader]


def meter_for(settings, transport, folder, http):
    if transport == 'buffered':
        http.trust_env = False
        return BufferedMeter(http, PowerMonitor.from_config(settings).base_url, folder)
    return browser_meter(settings, transport)


def capture_power(monitor, path, action):
    if isinstance(monitor, BufferedMeter):
        return monitor.record_window(path, action)
    return record_window(monitor, path, action)


def check_meter(monitor, transport, folder):
    path = folder / 'power.csv'
    folder.mkdir(parents=True, exist_ok=True)
    print(f'Checking Shelly over {transport} for {BASELINE_SECONDS} seconds. Leave the PC idle. Evidence: {folder}', flush=True)
    try:
        _, trace = capture_power(monitor, path, lambda _: time.sleep(BASELINE_SECONDS))
    except NoInitialReading as exc:
        persist(folder / 'meter_check.json', {'transport': transport, 'passed': False, 'issue': str(exc), 'trace_file': path.name})
        print(str(exc))
        return 1
    with path.open(newline='', encoding='utf-8') as source:
        all_samples = list(csv.DictReader(source))
    valid = sum(row['status'] == 'ok' for row in all_samples)
    issue = trace['energy_unavailable_reason'] or baseline_drift_reason(trace, 'meter-check idle')
    persist(folder / 'meter_check.json', {'transport': transport, 'passed': issue is None, 'valid_samples': valid,
                                         'issue': issue, 'trace': trace})
    print(f'Shelly: {valid}/{len(all_samples)} readings valid. ' + (f'Coverage issue: {issue}.' if issue else 'Meter check passed.'))
    return 1 if issue else 0


class StudyRequestHandler(WSGIRequestHandler):
    def log_request(self, code='-', size='-'):
        if self.path != '/state' or str(code) != '200':
            super().log_request(code, size)


class Session:
    def __init__(self, folder, monitor, condition, repetition, tasks, fingerprints, placement=None):
        self.folder, self.monitor, self.tasks = folder, monitor, tasks
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.thread = None
        self.baseline_deadline = None
        self.origin = None
        self.active = None
        self.timing = None
        self.messages = []
        self.local_busy = False
        self.local_sent = False
        self.manifest = {**fingerprints, 'condition': condition, 'session': repetition, 'placement': placement,
                         'state': 'setup', 'started_utc': utc_now(), 'task_order': [task['item_id'] for task in tasks],
                         'attempts': [], 'measurement_scope': 'workstation wall', 'clock': 'operator hotkeys and monotonic clock'}
        self.save()

    def save(self):
        persist(self.folder / 'session.json', self.manifest)

    def view(self):
        with self.lock:
            index = len(self.manifest['attempts'])
            task = self.tasks[index] if index < len(self.tasks) else None
            visible = None if task is None else {name: task[name] for name in ('item_id', 'prompt', 'fresh_chat')}
            return {'state': self.manifest['state'], 'error': self.manifest.get('error'), 'task': visible,
                    'index': index, 'total': len(self.tasks), 'running': self.active is not None,
                    'marked': self.timing is not None, 'local_busy': self.local_busy,
                    'idle_warning': self.manifest.get('idle_drift_reason'),
                    'baseline_seconds_left': max(0, math.ceil(self.baseline_deadline - time.monotonic()))
                    if self.baseline_deadline is not None else None}

    def begin(self, metadata):
        with self.lock:
            if self.manifest['state'] != 'setup':
                raise ValueError('This session has already started')
            self.manifest['metadata'] = metadata
            self.manifest['state'] = 'baseline'
            self.save()
            self.thread = threading.Thread(target=self.collect, daemon=True)
            self.thread.start()

    def capture_baseline(self):
        def wait(_):
            with self.lock:
                self.baseline_deadline = time.monotonic() + BASELINE_SECONDS
            self.stop.wait(BASELINE_SECONDS)

        for name in ('idle.csv', 'idle_retry.csv'):
            try:
                _, idle = capture_power(self.monitor, self.folder / name, wait)
                reason = idle['energy_unavailable_reason'] or baseline_drift_reason(idle, 'browser-ready idle')
            except NoInitialReading as exc:
                idle, reason = None, str(exc)
            with self.lock:
                self.baseline_deadline = None
                self.manifest.setdefault('idle_attempts', []).append({'trace_file': name, 'trace': idle, 'issue': reason})
                self.manifest['idle'] = idle
                self.manifest['idle_drift_reason'] = reason
                if reason and name == 'idle.csv' and not self.stop.is_set():
                    self.manifest['state'] = 'baseline_retry'
                self.save()
            if reason is None or self.stop.is_set():
                break
        return idle

    def collect(self):
        try:
            idle = self.capture_baseline()
            if self.stop.is_set():
                with self.lock:
                    self.manifest['state'] = 'partial'
                    self.save()
                return
            if idle is None:
                raise RuntimeError('Shelly did not supply the initial baseline reading after retry.')

            def observe(origin):
                with self.lock:
                    self.origin = origin
                    self.manifest['state'] = 'collecting'
                    self.save()
                self.stop.wait(SESSION_LIMIT)
                with self.lock:
                    self.origin = None
                    self.manifest['state'] = 'finalizing'
                    self.save()

            _, work = capture_power(self.monitor, self.folder / 'session_power.csv', observe)
            with self.lock:
                self.manifest['session_trace'] = work
                self.finish_summary(work)
        except Exception as exc:
            with self.lock:
                self.manifest.update(state='failed', error=str(exc))
                self.save()

    def mark(self, start):
        with self.lock:
            if self.origin is None or len(self.manifest['attempts']) == len(self.tasks):
                return False
            now = time.monotonic() - self.origin
            if start and self.active is None and self.timing is None:
                self.active = now
            elif not start and self.active is not None:
                self.timing = (self.active, now)
                self.active = None
            else:
                return False
            return True

    def save_answer(self, outcome, answer, displayed_mode, note):
        with self.lock:
            index = len(self.manifest['attempts'])
            if self.manifest['state'] != 'collecting' or index >= len(self.tasks) or self.active is not None or self.local_busy:
                raise ValueError('Stop timing and wait for the response before saving')
            if self.timing is None and outcome not in ('unavailable', 'rate_limited'):
                raise ValueError('Mark both timing edges before saving this outcome')
            if outcome == 'completed' and not answer.strip():
                raise ValueError('Paste the complete response before saving')
            task = self.tasks[index]
            start, end = self.timing or (None, None)
            row = {'task_id': task['item_id'], 'category': task['domain'], 'status': outcome, 'response': answer,
                   'displayed_mode': displayed_mode, 'note': note, 'started_elapsed_sec': start, 'ended_elapsed_sec': end,
                   'latency_sec': end - start if start is not None else None}
            self.manifest['attempts'].append(row)
            self.timing = None
            self.local_sent = False
            self.save()
            if len(self.manifest['attempts']) == len(self.tasks):
                self.stop.set()

    def finish_summary(self, work):
        rows = self.manifest['attempts']
        idle = self.manifest['idle']
        samples = samples_from(self.folder / work['trace_file'])
        rate = self.manifest['residential_usd_per_kwh']
        answers = {}
        blind = []
        for row, task in zip(rows, self.tasks):
            start, end = row['started_elapsed_sec'], row['ended_elapsed_sec']
            gross, reason = ((None, 'no timing markers') if start is None else
                             integrate(samples, start, end, work['max_allowed_gap_sec']))
            if gross is not None and work.get('alignment_guard_sec') is not None:
                guard = work['alignment_guard_sec']
                _, reason = integrate(samples, start - guard, end + guard, work['max_allowed_gap_sec'])
                if reason is not None:
                    gross = None
            adjusted = (gross - idle['mean_watts'] * (end - start) if gross is not None and
                        not self.manifest['idle_drift_reason'] else None)
            row.update(gross_joules=gross, idle_adjusted_joules=adjusted, energy_unavailable_reason=reason,
                       client_electricity_usd=gross * rate / 3_600_000 if gross is not None else None)
            expected = task.get('verification', {}).get('expected_json')
            if row['status'] != 'completed':
                row['adequate'] = False
            elif expected is not None:
                grade = score_attempt({'status': 'completed', 'raw_response': {'response': row['response']}}, expected)
                row['adequate'] = grade['pass']
                row['scoring_reason'] = grade['reason']
            else:
                row['adequate'] = None
                aid = secrets.token_hex(8)
                answers[aid] = row['task_id']
                blind.append({'id': aid, 'task_id': row['task_id'], 'prompt': task['prompt'], 'answer': row['response'],
                              'required': task['required'], 'automatic_failure': task['automatic_failure'],
                              'reference_cases': task.get('verification', {}),
                              'preceding_turn': {'prompt': self.tasks[-2]['prompt'], 'answer': rows[-2]['response']}
                              if task.get('turn') == 2 else None})
        persist(self.folder / 'review_entries.json', blind)
        persist(self.folder / 'review_map_private.json', answers)
        csv_fields = [key for key in rows[0] if key != 'response'] if rows else ['task_id', 'status']
        if any('scoring_reason' in row for row in rows) and 'scoring_reason' not in csv_fields:
            csv_fields.append('scoring_reason')
        with (self.folder / 'attempts.csv').open('w', newline='', encoding='utf-8') as output:
            writer = csv.DictWriter(output, fieldnames=csv_fields)
            writer.writeheader()
            for row in rows:
                fields = {key: row.get(key) for key in csv_fields}
                for key in ('displayed_mode', 'note'):
                    if fields[key].lstrip().startswith(('=', '+', '-', '@')):
                        fields[key] = "'" + fields[key]
                writer.writerow(fields)
        count = sum(row['gross_joules'] is not None for row in rows)
        self.manifest.update(state='complete' if len(rows) == len(self.tasks) else 'partial', ended_utc=utc_now())
        self.save()
        (self.folder / 'session_report.md').write_text('\n'.join([
            '# Browser study session', '', f"{self.manifest['condition']} · session {self.manifest['session']}", '',
            f"{len(rows)}/{len(self.tasks)} scheduled submissions or availability outcomes recorded.",
            f'{count}/{len(rows)} attempt windows have integrated gross power. {len(blind)} answers require blind review.',
            f"Idle baseline: {self.manifest['idle_drift_reason'] or 'within the limit'}.", '',
            'The continuous trace includes time between submissions. Use marked windows for request-level energy.', '',
            '[Attempt metrics](attempts.csv) · [Raw session](session.json) · [Power trace](session_power.csv) · [Review entries](review_entries.json)', '',
        ]), encoding='utf-8')


class Hotkeys:
    def __init__(self, mark):
        self.mark = mark
        self.ready = threading.Event()
        self.success = False
        self.thread = threading.Thread(target=self.listen, daemon=True)

    def listen(self):
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        msg = wintypes.MSG()
        self.thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        keys = []
        try:
            for ident, key in ((1, 0x77), (2, 0x78)):
                if not user32.RegisterHotKey(None, ident, 0x4003, key):  # Ctrl+Alt, no repeat
                    return
                keys.append(ident)
            self.success = True
            self.ready.set()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:
                    self.mark(msg.wParam == 1)
        finally:
            for ident in keys:
                user32.UnregisterHotKey(None, ident)
            self.ready.set()

    def __enter__(self):
        self.thread.start()
        if not self.ready.wait(5) or not self.success:
            raise RuntimeError('Could not register Ctrl+Alt+F8 and Ctrl+Alt+F9. Close software using those shortcuts.')
        return self

    def __exit__(self, *args):
        ctypes.windll.user32.PostThreadMessageW(self.thread_id, 0x0012, 0, 0)
        self.thread.join(timeout=5)


def create_app(study, condition, ollama=None):
    app = Flask(__name__)
    app.config.update(TRUSTED_HOSTS=['127.0.0.1'], MAX_CONTENT_LENGTH=300_000)
    token = secrets.token_urlsafe(24)
    label, target = CONDITIONS[condition]

    @app.before_request
    def protect():
        if request.method == 'POST' and request.headers.get('X-Study-Token') != token:
            abort(403)

    @app.get('/')
    def home():
        return render_template('browser_study.html', label=label, target=target, token=token,
                               baseline=BASELINE_SECONDS, outcomes=OUTCOMES)

    @app.get('/state')
    def state():
        return jsonify(study.view())

    @app.post('/begin')
    def begin():
        data = request.get_json()
        fields = ('browser_version', 'plan', 'default_mode', 'settings_notes')
        metadata = {name: str(data.get(name, '')).strip()[:500] for name in fields}
        if any(not metadata[name] for name in fields[:3]):
            return {'error': 'Enter the browser version, plan and displayed default before starting'}, 400
        study.begin(metadata)
        return study.view()

    @app.post('/answer')
    def answer():
        data = request.get_json()
        outcome = data.get('outcome')
        if outcome not in OUTCOMES:
            return {'error': 'Select a recorded outcome'}, 400
        body = str(data.get('answer', ''))
        if len(body) > 100_000:
            return {'error': 'Response exceeds the saved response limit'}, 400
        study.save_answer(outcome, body, str(data.get('displayed_mode', ''))[:120], str(data.get('note', ''))[:500])
        return study.view()

    @app.post('/finish')
    def finish():
        study.stop.set()
        return study.view()

    @app.post('/local')
    def local():
        if ollama is None:
            abort(404)
        with study.lock:
            index = len(study.manifest['attempts'])
            if study.local_sent:
                raise ValueError('This task has already been sent. Save its outcome before advancing.')
            if study.local_busy or index >= len(study.tasks) or study.active is None:
                raise ValueError('Start timing before sending the current prompt')
            task = study.tasks[index]
            if task['fresh_chat']:
                study.messages.clear()
            message = {'role': 'user', 'content': task['prompt']}
            payload = {'model': MODEL, 'messages': [*study.messages, message], 'stream': True, 'keep_alive': KEEP_ALIVE, 'think': THINK,
                       'options': {'num_ctx': CONTEXT, 'num_predict': OUTPUT_LIMIT}}
            study.local_busy = True
            study.local_sent = True

        def chunks():
            complete = []
            try:
                with requests.Session() as session:
                    session.trust_env = False
                    with session.post(ollama.host + '/api/chat', json=payload, stream=True, timeout=DEADLINE,
                                      allow_redirects=False) as reply:
                        if reply.status_code != 200:
                            raise ValueError('Ollama chat returned an HTTP error')
                        for line in reply.iter_lines(chunk_size=32):
                            data = json.loads(line)
                            if data.get('error'):
                                raise ValueError('Ollama reported a chat error')
                            content = data.get('message', {}).get('content', '')
                            if content:
                                complete.append(content)
                                yield json.dumps({'text': content}) + '\n'
                            if data.get('done'):
                                if complete:
                                    study.messages.extend((message, {'role': 'assistant', 'content': ''.join(complete)}))
                                yield json.dumps({'done': True, 'limited': data.get('done_reason') == 'length'}) + '\n'
                                return
                    raise ValueError('Ollama stream ended before completion')
            except (ValueError, requests.RequestException):
                yield '{"error":"Local chat failed or was interrupted"}\n'
            finally:
                with study.lock:
                    study.local_busy = False

        return Response(chunks(), mimetype='application/x-ndjson')

    @app.errorhandler(ValueError)
    def invalid(exc):
        return {'error': str(exc)}, 409

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--plan', action='store_true')
    mode.add_argument('--execute', action='store_true')
    mode.add_argument('--meter-check', action='store_true', help='Check a full idle trace without opening the browser or sending prompts')
    parser.add_argument('--condition', choices=CONDITIONS)
    parser.add_argument('--session', type=int, choices=(1, 2))
    parser.add_argument('--meter-transport', choices=('websocket', 'http', 'buffered'), default='websocket')
    args = parser.parse_args()
    if args.plan:
        for n in (1, 2):
            tasks, _ = packet(n)
            print(f"Session {n}: " + ', '.join(x['item_id'] for x in tasks))
        print('Conditions: ' + ', '.join(CONDITIONS) + '. Ten sessions, 160 planned submissions total.')
        return 0
    if args.meter_check:
        config = yaml.safe_load((ROOT / 'config.yaml').read_text(encoding='utf-8'))
        folder = ROOT / 'runs' / datetime.now(timezone.utc).strftime('browser_meter_check_%Y%m%dT%H%M%S_%fZ')
        with meter_lock(), requests.Session() as http, meter_for(config['shelly'], args.meter_transport, folder, http) as monitor:
            status = check_meter(monitor, args.meter_transport, folder)
        if isinstance(monitor, BufferedMeter) and monitor.record['cleanup'] != 'verified_absent':
            return 1
        return status
    if not args.condition or not args.session:
        parser.error('--execute needs --condition and --session')
    if sys.platform != 'win32':
        parser.error('Measured sessions require Windows global timing shortcuts')
    config = yaml.safe_load((ROOT / 'config.yaml').read_text(encoding='utf-8'))
    folder = ROOT / 'runs' / datetime.now(timezone.utc).strftime(f'browser_study_%Y%m%dT%H%M%S_%fZ_{args.condition}_{args.session}')
    with meter_lock(), requests.Session() as meter_http, requests.Session() as http, \
            meter_for(config['shelly'], args.meter_transport, folder, meter_http) as monitor:
        if args.meter_transport != 'buffered' and not any(monitor.test_connection() for _ in range(3)):
            raise RuntimeError('Shelly did not return a power reading')
        is_local = args.condition == 'ollama'
        ollama = LocalOllama(config['ollama']['host'], http)
        try:
            active_models = ollama.call('/api/ps')['models']
        except requests.ConnectionError as exc:
            if is_local:
                raise RuntimeError('Start the Ollama app before collecting the local browser condition') from exc
            active_models = []
        if active_models:
            raise RuntimeError('Unload Ollama models before starting a browser condition')
        if is_local:
            model_info = {'ollama_version': ollama.call('/api/version')['version'], 'context_tokens': CONTEXT,
                          'output_limit': OUTPUT_LIMIT, 'think_requested': THINK, 'stream': True}
        else:
            model_info = {}
        with loaded(ollama, MODEL) if is_local else nullcontext() as placement:
            tasks, fingerprints = packet(args.session)
            folder.mkdir(parents=True, exist_ok=True)
            metadata = {**fingerprints, **model_info, 'meter_transport': args.meter_transport}
            study = Session(folder, monitor, args.condition, args.session, tasks, metadata, placement)
            with Hotkeys(study.mark):
                server = make_server('127.0.0.1', 8768, create_app(study, args.condition, ollama if is_local else None),
                                     threaded=True, request_handler=StudyRequestHandler)
                print('Open http://127.0.0.1:8768 in the study browser. Ctrl+C closes the collector.', flush=True)
                print(f'Browser results: {folder}', flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
                finally:
                    server.server_close()
                    study.stop.set()
                    if study.thread:
                        study.thread.join()
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, requests.RequestException) as exc:
        print(f'Browser study stopped: {exc}', file=sys.stderr)
        raise SystemExit(1) from None
