"""Run the remaining feasible measurements in sequence and keep a report across stages."""

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import yaml

from analyze_benchmark_campaign import ledger_snapshot
from pilot_power import record_window
from power_monitor import PowerMonitor
from run_benchmark_day import meter_lock, repeat_panel, suites
from run_cloud_receipt_pilot import PROVIDERS, USD
from run_direct_pilot import CONTEXT, OUTPUT_LIMIT, ROOT, LocalOllama, baseline_drift_reason, persist, utc_now


SAVED_CAMPAIGN = 'benchmark_day_20261126T164014_770018Z'
SAVED_AGENT = 'benchmark_day_20261127T001431_308090Z'
SAVED_OFFLINE = 'offline_check_20261127T012927_469985Z'
TRAIN_PYTHON = ROOT / '.venv-train' / 'Scripts' / 'python.exe'
TRAIN_INDEX = 'https://download.pytorch.org/whl/cu128'
TORCH_VERSION = '2.10.0+cu128'
TRAIN_REQUIREMENTS = ROOT / 'requirements-training.txt'
FOLLOWUP_SEEDS = {'cloud_panel': 20261130, 'local_pass_2': 20261201, 'local_pass_3': 20261202}


def plan(skip_cloud=False, skip_training=False):
    steps = [('initial_idle', 'Two-minute no-model idle trace before the new work')]
    if not skip_training:
        steps.append(('training', 'Four domain LoRA jobs and one small from-scratch job, with holdout and checkpoint checks'))
    steps.append(('local_diagnostics', 'Six blocks at 4,096 and 8,192 context tokens, with cold loads and warm batches'))
    if not skip_cloud:
        steps.append(('cloud_panel', 'One paired cloud pass over 14 direct tasks and eight receipts'))
    steps.extend((('local_pass_2', 'Local repeat over 57 direct and receipt tasks and up to five agent tasks per model'),
                  ('local_pass_3', 'Second local repeat over the same tasks per model'),
                  ('final_idle', 'Two-minute no-model idle trace after the new work')))
    return steps


def read(path):
    return json.loads(path.read_bytes())


def budget():
    path = ROOT / 'runs' / 'cloud_budget.sqlite3'
    actual = {row['provider']: row for row in ledger_snapshot(path)} if path.exists() else {}
    count = sum(len(section['tasks']) for section in repeat_panel(suites()).values())
    return [{
        'provider': label, 'cap_microdollars': settings['budget_microdollars'],
        'settled_microdollars': actual.get(label, {}).get('settled_microdollars', 0),
        'held_microdollars': actual.get(label, {}).get('held_microdollars', 0),
        'planned_upper_microdollars': count * ((CONTEXT - OUTPUT_LIMIT) * settings['input_rate']
                                              + OUTPUT_LIMIT * settings['output_rate']),
    } for label, settings in PROVIDERS.items()]


def artifact_status(path):
    return read(path).get('status', 'unknown') if path.is_file() else 'missing'


def repeat_energy(folder, stages):
    sources = [('Pass 1', ROOT / 'runs' / run_id / 'manifest.json', sections) for run_id, sections in
               [(SAVED_CAMPAIGN, ('direct', 'receipts')), (SAVED_AGENT, ('agent',))]]
    for number in (2, 3):
        stage = next((step for step in stages if step['name'] == f'local_pass_{number}'), {})
        if stage.get('artifact'):
            sources.append((f'Pass {number}', (folder / stage['artifact']).with_name('manifest.json'),
                            ('direct', 'receipts', 'agent')))

    groups = {}
    for label, path, sections in sources:
        if not path.is_file():
            continue
        manifest = read(path)
        for section in sections:
            controls = [manifest.get('ollama_version'), manifest['context_tokens'], manifest['settle_seconds'], manifest['idle_seconds']]
            if section == 'agent':
                controls.extend(manifest[field] for field in ('agent_protocol', 'worker_image_id', 'agent_output_limit',
                                                               'agent_turn_limit', 'agent_task_seconds'))
            else:
                controls.append(manifest['direct_output_limit'])
            for step in manifest['sections'][section]:
                if step['condition'] != 'local' or step['status'] != 'recorded':
                    continue
                block = step['block']
                placement = block.get('placement_before_work') if section != 'agent' else block.get('placement')
                if not placement or not placement.get('digest'):
                    continue
                key = (section, step['model'], placement['digest'], (*controls, placement.get('runner'), placement.get('size_vram')),
                       tuple(manifest['fingerprints'][section]))
                groups.setdefault(key, []).append({'pass': label, 'run': manifest['run_id'],
                    'attempt_status_counts': block.get('statuses', block.get('attempt_status_counts')),
                    'gross_joules': block['workload']['gross_joules'],
                    'adjusted_joules': block.get('idle_adjusted_joules', block.get('incremental_batch_joules'))})
    return [{'section': section, 'model': model, 'digest': digest, 'controls': controls,
             'fingerprints': fingerprints, 'energy': energy}
            for (section, model, digest, controls, fingerprints), energy in sorted(groups.items(), key=lambda row: row[0][:3])]


def save_report(folder, report):
    report['local_repeat_energy'] = repeat_energy(folder, report['stages'])
    offline = ROOT / 'runs' / SAVED_OFFLINE / 'offline_inference.json'
    offline_status = artifact_status(offline)
    report['prior_offline_evidence'] = {'status': offline_status, 'run': SAVED_OFFLINE}
    persist(folder / 'followup_manifest.json', report)
    lines = ['# Remaining research checks', '', f"Run `{folder.name}`", '',
             f"Status **{report['status']}**", '',
             '| Stage | Status | Evidence |', '| --- | --- | --- |']
    for stage in report['stages']:
        artifact = stage.get('artifact')
        reference = f"[Saved evidence]({artifact})" if artifact and (folder / artifact).is_file() else '—'
        log = stage.get('log')
        if log and (folder / log).is_file():
            reference += f' · [Log]({log})'
        info = stage.get('note', '')
        if info:
            reference += ' · ' + info.replace('|', '/').replace('\n', ' ')[:240]
        lines.append(f"| {stage['name'].replace('_', ' ')} | {stage['status']} | {reference} |")
    if report['local_repeat_energy']:
        lines.extend(['', '## Local repeat energy', '',
                      'Each cell shows gross / idle-adjusted batch Wh. Separate rows indicate different controls or model digests.', '',
                      '| Section | Model | Digest | Pass 1 | Pass 2 | Pass 3 |', '| --- | --- | --- | ---: | ---: | ---: |'])
        for group in report['local_repeat_energy']:
            def wh(joules):
                return f'{joules / 3600:.3f}' if joules is not None else '—'

            cells = {row['pass']: f"{wh(row['gross_joules'])} / {wh(row['adjusted_joules'])}" for row in group['energy']}
            values = ' | '.join(cells.get(f'Pass {n}', '—') for n in (1, 2, 3))
            lines.append(f"| {group['section']} | {group['model']} | `{group['digest'][:12]}` | {values} |")
    if offline_status != 'missing':
        lines.extend(['', '## Prior offline check', '',
                      f'Ollama firewall isolation **{offline_status}**. This evidence covers the tested Ollama executables.',
                      f'[Saved offline evidence](../{SAVED_OFFLINE}/offline_inference.json)'])
    lines.extend(['', '## Controls and follow-up', '',
                  '- Pass 1 uses the original campaign for direct tasks and receipts and the later v3 campaign for agent tasks.',
                  '- Review failed or skipped blocks and warm-idle flags before pooling energy. Direct writing and refactor quality may have pending blind reviews.',
                  '- The local diagnostic uses the same short receipt prompts at both settings. It tests allocation and load behavior.',
                  '- The training runs use authored fixtures and fixed source groups. Results describe feasibility on this workstation.',
                  '- Cloud server electricity, provider invoices and account settings require separate evidence.', ''])
    if report.get('budget'):
        lines.extend(['## Cloud budget before this run', '',
                      '| Provider | Settled plus held | Campaign limit | Repeat panel conservative ceiling |',
                      '| --- | ---: | ---: | ---: |'])
        for row in report['budget']:
            used = (row['settled_microdollars'] + row['held_microdollars']) / USD
            lines.append(f"| {row['provider']} | ${used:.3f} | ${row['cap_microdollars'] / USD:.2f} | "
                         f"${row['planned_upper_microdollars'] / USD:.3f} |")
    if report.get('revision_check'):
        lines.extend(['', f"Local revision comparison **{report['revision_check']}**."])
    (folder / 'followup_report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def run_process(command, log):
    with log.open('a', encoding='utf-8') as log_file:
        log_file.write('\n[' + utc_now() + '] starting ' + Path(command[0]).name + '\n')
        log_file.flush()
        process = subprocess.Popen(command, cwd=ROOT, stdout=log_file, stderr=subprocess.STDOUT)
        try:
            return process.wait()
        except KeyboardInterrupt:
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait()
            raise


def require_process(command, log, message):
    if run_process(command, log) != 0:
        raise RuntimeError(f'{message}. See {log.name}.')


def prepare_training(log):
    if not TRAIN_PYTHON.is_file():
        require_process([sys.executable, '-m', 'venv', str(TRAIN_PYTHON.parent.parent)], log,
                        'Could not create the isolated training environment')
    python = str(TRAIN_PYTHON)
    versions = dict(line.split('==') for line in TRAIN_REQUIREMENTS.read_text(encoding='utf-8').splitlines() if line)
    versions['torch'] = TORCH_VERSION
    check = ('import importlib.metadata as m, sys\n'
             'expected = ' + repr(versions) + '\n'
             'try: correct = all(m.version(name) == version for name, version in expected.items())\n'
             'except m.PackageNotFoundError: correct = False\n'
             'sys.exit(0 if correct else 1)')
    if run_process([python, '-c', check], log) != 0:
        require_process([python, '-m', 'pip', 'install', f'torch=={TORCH_VERSION}', '--index-url', TRAIN_INDEX], log,
                        'Could not install CUDA PyTorch')
        require_process([python, '-m', 'pip', 'install', '--only-binary', ':all:', '-r', str(TRAIN_REQUIREMENTS)], log,
                        'Could not install training requirements')
        require_process([python, '-c', check], log, 'Training dependency versions did not match')
    require_process([python, '-c', 'import torch; assert torch.cuda.is_available(); '
                     'assert (torch.ones(1, device="cuda")+1).item() == 2; print(torch.cuda.get_device_name())'],
                    log, 'CUDA training device did not pass the tensor check')


def configured_revisions(config):
    expected_file = ROOT / 'runs' / SAVED_CAMPAIGN / 'analysis' / 'analysis.json'
    with requests.Session() as http:
        ollama = LocalOllama(config['ollama']['host'], http)
        if ollama.call('/api/ps')['models']:
            raise RuntimeError('Unload the running Ollama models before using this measurement command')
        tags = ollama.call('/api/tags')['models']
    installed = {item.get('model') or item.get('name'): item.get('digest') for item in tags}
    current = {model: installed.get(model) for model in config['ollama']['models']}
    if not all(current.values()):
        return 'one or more configured local models are missing', current
    if not expected_file.is_file():
        return 'first-pass evidence unavailable in this checkout', current
    original = {item['model']: item['reported_revisions'][0] for item in read(expected_file)['blocks']
                if item['condition'] == 'local' and item['reported_revisions']}
    return ('all local digests match the first pass' if original == current else 'local digests differ from the first pass', current)


def capture_idle(folder, config, name):
    with meter_lock(), requests.Session() as http:
        ollama = LocalOllama(config['ollama']['host'], http)
        if ollama.call('/api/ps')['models']:
            raise RuntimeError('Idle capture requires unloaded Ollama models')
        monitor = PowerMonitor.from_config(config['shelly'])
        time.sleep(60)
        _, trace = record_window(monitor, folder / f'{name}.csv', lambda _: time.sleep(120))
        if ollama.call('/api/ps')['models']:
            raise RuntimeError('A model was loaded during the unloaded baseline')
    drift = baseline_drift_reason(trace, 'unloaded idle')
    state = 'recorded' if trace['gross_joules'] is not None and drift is None else 'complete_with_flags'
    persist(folder / f'{name}.json', {'status': state, 'trace': trace, 'drift_reason': drift})
    return state


def execute_stage(folder, stage, config, report):
    name = stage['name']
    if name in ('initial_idle', 'final_idle'):
        stage['artifact'] = name + '.json'
        return capture_idle(folder, config, name)

    log = folder / f'{name}.log'
    stage['log'] = log.name
    python = sys.executable
    if name == 'training':
        prepare_training(log)
        output = folder / 'training'
        artifact = output / 'training_report.json'
        command = [str(TRAIN_PYTHON), 'src/run_training_smoke.py', '--output', str(output)]
    elif name == 'local_diagnostics':
        output = folder / 'local_diagnostics'
        artifact = output / 'diagnostic_report.json'
        command = [python, 'src/run_local_diagnostics.py', '--output', str(output)]
    else:
        output = ROOT / 'runs' / f'benchmark_day_{folder.name.removeprefix("research_followup_")}_{name}'
        artifact = output / 'benchmark_report.md'
        target = 'cloud' if name == 'cloud_panel' else 'local'
        command = [python, 'src/run_benchmark_day.py', '--execute', '--target', target,
                   '--seed', str(FOLLOWUP_SEEDS[name]), '--output', str(output)]
        if target == 'cloud':
            command.append('--repeat-panel')
        else:
            command.append('--allow-missing-worker')
    stage['artifact'] = Path('..', output.name, artifact.name).as_posix() if output.parent != folder else artifact.relative_to(folder).as_posix()
    rc = run_process(command, log)
    stage['exit_code'] = rc
    if rc == 130:
        raise KeyboardInterrupt
    if rc == 0 and artifact.is_file():
        return 'recorded'
    if rc == 2 and artifact.is_file():
        report_path = output / 'manifest.json' if name in FOLLOWUP_SEEDS else artifact
        status = artifact_status(report_path)
        if status == 'complete_with_flags':
            return status
    stage['note'] = f'Exit {rc}. See {log.name}.'
    return 'failed'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--plan', action='store_true')
    mode.add_argument('--execute', action='store_true')
    parser.add_argument('--skip-cloud', action='store_true')
    parser.add_argument('--skip-training', action='store_true')
    parser.add_argument('--resume', type=Path)
    args = parser.parse_args()
    if args.resume and not args.execute:
        parser.error('Use --resume only with --execute')
    steps = plan(args.skip_cloud, args.skip_training)
    if args.plan:
        for name, detail in steps:
            print(f'{name}: {detail}')
        return 0

    runs = ROOT / 'runs'
    folder = args.resume.resolve() if args.resume else runs / datetime.now(timezone.utc).strftime('research_followup_%Y%m%dT%H%M%S_%fZ')
    if folder.parent != runs.resolve() or not folder.name.startswith('research_followup_'):
        parser.error('Resume requires a research_followup folder directly under runs')
    config = yaml.safe_load((ROOT / 'config.yaml').read_text(encoding='utf-8'))
    try:
        with meter_lock('.research-followup.lock'):
            # A previously interrupted child may still own the meter.
            with meter_lock():
                revision, digests = configured_revisions(config)
            if args.resume:
                report = read(folder / 'followup_manifest.json')
                if [s['name'] for s in report['stages']] != [name for name, _ in steps]:
                    raise ValueError('Resume with the same stage options')
            else:
                folder.mkdir(parents=True)
                report = {'started_utc': utc_now(), 'status': 'running', 'budget': budget() if not args.skip_cloud else None,
                          'stages': [{'name': name, 'description': text, 'status': 'pending'} for name, text in steps]}
            report.update(status='running', revision_check=revision, local_digests=digests)
            save_report(folder, report)
            print(f'Follow-up report: {folder / "followup_report.md"}', flush=True)
            for stage in report['stages']:
                if stage['status'] == 'running':
                    stage.update(status='interrupted', note='Partial artifacts were preserved; this stage was not replayed.')
                if stage['status'] != 'pending':
                    continue
                stage.update(status='running', started_utc=utc_now())
                save_report(folder, report)
                print(stage['description'], flush=True)
                try:
                    stage['status'] = execute_stage(folder, stage, config, report)
                except KeyboardInterrupt:
                    stage.update(status='interrupted', note='Partial artifacts retained.', ended_utc=utc_now())
                    report['status'] = 'interrupted'
                    save_report(folder, report)
                    return 130
                except (RuntimeError, ValueError, OSError, KeyError, requests.RequestException, subprocess.SubprocessError) as exc:
                    stage.update(status='failed', note=str(exc))
                stage['ended_utc'] = utc_now()
                save_report(folder, report)
            report['status'] = 'complete' if all(s['status'] == 'recorded' for s in report['stages']) else 'complete_with_flags'
            report['ended_utc'] = utc_now()
            save_report(folder, report)
            print(f"Follow-up status: {report['status']}")
            return 0 if report['status'] == 'complete' else 2
    except (OSError, RuntimeError, ValueError, KeyError, requests.RequestException) as exc:
        print(f'Follow-up stopped: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
