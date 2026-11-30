"""Measure cold loads and warmed receipt batches at two Ollama context sizes."""

import argparse
import hashlib
import json
import random
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import yaml

from pilot_power import record_window
from power_monitor import PowerMonitor
from run_benchmark_day import meter_lock
from run_direct_pilot import (DEADLINE, KEEP_ALIVE, OUTPUT_LIMIT, ROOT, LocalOllama, attempt,
                              baseline_drift_reason, persist, utc_now)
from score_receipt_pilot import score_attempt


CONTEXTS = (4096, 8192)
TASK_IDS = ('R-V01', 'R-V02', 'R-V03', 'R-V04')
REPETITIONS = 3
SETTLE_SECONDS = 180
IDLE_SECONDS = 120
SEED = 20261129


def packet():
    base = ROOT / 'data' / 'receipt_variants_v1'
    raw_tasks = (base / 'tasks.json').read_bytes()
    raw_scoring = (base / 'scoring.json').read_bytes()
    tasks = {task['item_id']: task for task in json.loads(raw_tasks)['items']}
    scores = json.loads(raw_scoring)['expected_by_task']
    return ([tasks[task] for task in TASK_IDS], {task: scores[task] for task in TASK_IDS},
            {'task_packet_sha256': hashlib.sha256(raw_tasks).hexdigest(),
             'scoring_packet_sha256': hashlib.sha256(raw_scoring).hexdigest()})


def measure_block(ollama, monitor, folder, block, tasks, expected, checkpoint):
    if ollama.call('/api/ps')['models']:
        raise RuntimeError('Unload active Ollama models before diagnostics')
    model, context = block['model'], block['context_tokens']
    name = block['id']
    print(f'{model}, {context} context: idle, cold load, loaded idle, then warm receipt batch.', flush=True)
    time.sleep(60)
    _, idle = record_window(monitor, folder / f'{name}_unloaded_idle.csv', lambda _: time.sleep(IDLE_SECONDS))
    block['unloaded_idle'] = idle
    block['unloaded_idle_drift_reason'] = baseline_drift_reason(idle, 'unloaded idle')
    load_requested = False
    try:
        if ollama.call('/api/ps')['models']:
            raise RuntimeError('An Ollama model was loaded during the unloaded baseline')

        def load(_):
            nonlocal load_requested
            load_requested = True
            return ollama.call('/api/generate', {'model': model, 'stream': False, 'keep_alive': KEEP_ALIVE,
                               'options': {'num_ctx': context, 'num_predict': OUTPUT_LIMIT}}, timeout=DEADLINE)

        reply, cold = record_window(monitor, folder / f'{name}_cold_load.csv', load)
        block['cold_load'] = cold
        gross = cold['gross_joules']
        block['cold_adjusted_joules'] = (gross - idle['mean_watts'] * cold['duration_sec']
                                        if gross is not None and block['unloaded_idle_drift_reason'] is None else None)
        block['ollama_load_duration_ns'] = reply.get('load_duration')
        if reply.get('done') is not True:
            raise RuntimeError('Model load did not finish')
        placement = ollama.placement(model)
        block['placement'] = placement
        checkpoint()
        time.sleep(SETTLE_SECONDS)
        ollama.placement(model)
        _, loaded = record_window(monitor, folder / f'{name}_loaded_idle.csv', lambda _: time.sleep(IDLE_SECONDS))
        block['loaded_idle'] = loaded
        drift = baseline_drift_reason(loaded)
        block['loaded_idle_drift_reason'] = drift
        if loaded['mean_watts'] is None:
            raise RuntimeError('Loaded idle power could not be validated')

        # Keep scoring outside the power measurement window.
        def run_warm(origin):
            path = folder / f'{name}_attempts.jsonl'
            with path.open('x', encoding='utf-8') as stream:
                for repeat in range(1, REPETITIONS + 1):
                    for task in tasks:
                        attempt(ollama, model, task, repeat, origin, stream)
            return path

        path, trace = record_window(monitor, folder / f'{name}_warm.csv', run_warm)
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
        scores = [{'task_id': row['task_id'], 'repeat': row['repetition'], 'elapsed_sec': row['duration_sec'],
                   **score_attempt(row, expected[row['task_id']])} for row in rows]
        block.update(status='recorded', warm=trace, strict_scores=scores)
        gross = trace['gross_joules']
        block['warm_adjusted_joules'] = (gross - loaded['mean_watts'] * trace['duration_sec']
                                        if gross is not None and drift is None else None)
        if ollama.placement(model).get('digest') != placement.get('digest') or not placement.get('digest'):
            raise RuntimeError('Model digest changed or could not be confirmed')
    finally:
        if load_requested:
            ollama.unload(model)
    checkpoint()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    folder = args.output or ROOT / 'runs' / datetime.now(timezone.utc).strftime('local_diagnostics_%Y%m%dT%H%M%S_%fZ')
    folder.mkdir(parents=True)
    tasks, expected, fingerprints = packet()
    config = yaml.safe_load((ROOT / 'config.yaml').read_text(encoding='utf-8'))
    schedule = [(model, context) for model in config['ollama']['models'] for context in CONTEXTS]
    random.Random(SEED).shuffle(schedule)
    report = {**fingerprints, 'status': 'running', 'seed': SEED, 'started_utc': utc_now(),
              'task_ids': TASK_IDS, 'repetitions': REPETITIONS, 'blocks': [],
              'scope': 'cold residency and warm short-prompt allocation; workstation wall electricity'}

    def checkpoint():
        persist(folder / 'diagnostic_report.json', report)

    try:
        with meter_lock(), requests.Session() as http:
            monitor = PowerMonitor.from_config(config['shelly'])
            if not monitor.test_connection():
                raise RuntimeError('Shelly did not return a reading')
            host = config['ollama']['host']
            report['ollama_version'] = LocalOllama(host, http).call('/api/version')['version']
            for index, (model, context) in enumerate(schedule, 1):
                block = {'id': f'block_{index:02}', 'model': model, 'context_tokens': context, 'status': 'started'}
                report['blocks'].append(block)
                checkpoint()
                try:
                    measure_block(LocalOllama(host, http, context), monitor, folder, block, tasks, expected, checkpoint)
                except (OSError, RuntimeError, ValueError, KeyError, requests.RequestException) as exc:
                    block.update(status='failed', error=str(exc))
                    print(f'{model} diagnostics stopped: {exc}', flush=True)
                checkpoint()
        report['status'] = ('complete' if all(block['status'] == 'recorded' and block['warm_adjusted_joules'] is not None
                                             for block in report['blocks']) else 'complete_with_flags')
    except KeyboardInterrupt:
        report['status'] = 'interrupted'
        return 130
    except (OSError, RuntimeError, ValueError, KeyError, requests.RequestException) as exc:
        report.update(status='failed', error=str(exc))
    finally:
        report['ended_utc'] = utc_now()
        checkpoint()
    print(f'Diagnostic report: {folder / "diagnostic_report.json"}', flush=True)
    return 0 if report['status'] == 'complete' else 2


if __name__ == '__main__':
    raise SystemExit(main())
