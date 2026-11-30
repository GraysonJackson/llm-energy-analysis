"""Assemble saved browser-study sessions and export a combined blind review packet."""

import argparse
import random
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

from run_benchmark_day import read
from run_browser_study import CONDITIONS, ROOT, packet
from run_direct_pilot import persist
from score_receipt_pilot import score_attempt


def browser_copy_sensitivity(response, expected):
    """Test the observed escaped-line copy format without changing the raw verdict."""
    lines = response.strip().splitlines()
    if len(lines) < 3 or lines[0] != '{\\' or lines[-1] != '}':
        return None
    if any(not line.startswith('&#x20;') or not line.endswith('\\') for line in lines[1:-1]):
        return None
    fields = [re.sub(r'^(?:&#x20;)+', '', line[:-1]) for line in lines[1:-1]]
    normalized = '\n'.join(['{', *fields, '}'])
    return score_attempt({'status': 'completed', 'raw_response': {'response': normalized}}, expected)['pass']


def analyze(folders, output):
    cells = {}
    review = []
    mapping = {}
    for folder in folders:
        run = read(folder / 'session.json')
        if run['state'] not in ('complete', 'partial') or 'session_trace' not in run:
            raise ValueError(f'Session is missing finalized measurements: {folder.name}')
        condition, number = run['condition'], run['session']
        key = condition, number
        if condition not in CONDITIONS or number not in (1, 2) or key in cells:
            raise ValueError(f'Expected one run per condition and session. Check {folder.name}.')
        tasks, fingerprints = packet(number)
        if any(run[name] != value for name, value in fingerprints.items()):
            raise ValueError(f'Study packet differs in {folder.name}')
        expected = [x['item_id'] for x in tasks]
        rows = run['attempts']
        if run['task_order'] != expected or [x['task_id'] for x in rows] != expected[:len(rows)]:
            raise ValueError(f'Unexpected attempt order in {folder.name}')
        blind = read(folder / 'review_entries.json')
        private = read(folder / 'review_map_private.json')
        pending = {row['task_id'] for row in rows if row['adequate'] is None}
        if ({r['id']: r['task_id'] for r in blind} != private or set(private.values()) != pending
                or len(private) != len(pending) or set(private) & mapping.keys()):
            raise ValueError(f'Invalid or duplicate review entries in {folder.name}')
        review.extend(blind)
        mapping.update({aid: {'condition': condition, 'session': number, 'task_id': tid} for aid, tid in private.items()})
        timed = [row['latency_sec'] for row in rows if row['status'] == 'completed' and row['latency_sec'] is not None]
        gross = [r['gross_joules'] for r in rows if r['gross_joules'] is not None]
        adjusted = [r['idle_adjusted_joules'] for r in rows if r['idle_adjusted_joules'] is not None]
        copy_checks = {}
        for row, task in zip(rows, tasks):
            expected_json = task.get('verification', {}).get('expected_json')
            if expected_json is not None and row['status'] == 'completed' and not row['adequate']:
                adjusted_grade = browser_copy_sensitivity(row['response'], expected_json)
                if adjusted_grade is not None:
                    copy_checks[row['task_id']] = adjusted_grade
        cells[key] = {'run': folder.name, 'condition': condition, 'session': number, 'planned': len(expected),
                      'recorded': len(rows), 'outcomes': dict(Counter(row['status'] for row in rows)),
                      'pending_review': len(pending), 'timed_completed': len(timed),
                      'median_completed_seconds': median(timed) if timed else None,
                      'gross_covered': len(gross), 'adjusted_covered': len(adjusted),
                      'gross_marked_wh': sum(gross) / 3600 if gross else None,
                      'gross_marked_electricity_usd': sum(gross) * run['residential_usd_per_kwh'] / 3_600_000 if gross else None,
                      'workstation_session_wh': (run['session_trace']['gross_joules'] / 3600
                                                 if run['session_trace']['gross_joules'] is not None else None),
                      'idle_drift_reason': run['idle_drift_reason'],
                      'meter_transport': run.get('meter_transport', 'http'),
                      'browser_copy_sensitivity': copy_checks,
                      'metadata': run['metadata'], 'attempts': [{k: v for k, v in r.items() if k != 'response'} for r in rows]}

    random.Random(20261127).shuffle(review)
    missing = [[condition, n] for condition in CONDITIONS for n in (1, 2) if (condition, n) not in cells]
    output.mkdir(parents=True)
    persist(output / 'browser_results.json', {'sessions': list(cells.values()), 'missing': missing})
    persist(output / 'blind_review.json', review)
    persist(output / 'answer_map_private.json', mapping)
    lines = ['# Consumer browser study', '',
             'Marked energy sums only requests with valid power coverage. The household estimate uses the same covered windows. The continuous session trace also includes operator time between prompts.', '',
             '| Condition | Session | Meter transport | Recorded | Completed | Pending review | Median completed seconds | Gross energy coverage | Marked gross Wh | Household electricity USD |',
             '| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |']
    for condition, number in [(k, n) for k in CONDITIONS for n in (1, 2)]:
        item = cells.get((condition, number))
        label = CONDITIONS[condition][0]
        if item is None:
            lines.append(f'| {label} | {number} | — | missing | — | — | — | — | — | — |')
            continue
        duration = item['median_completed_seconds']
        energy, cost = item['gross_marked_wh'], item['gross_marked_electricity_usd']
        lines.append(f"| {label} | {number} | {item['meter_transport']} | {item['recorded']}/{item['planned']} | {item['outcomes'].get('completed', 0)} | "
                     f"{item['pending_review']} | {f'{duration:.2f}' if duration is not None else '—'} | "
                     f"{item['gross_covered']}/{item['recorded']} | {f'{energy:.4f}' if energy is not None else '—'} | "
                     f"{f'{cost:.6f}' if cost is not None else '—'} |")
    for key, item in cells.items():
        checks = item['browser_copy_sensitivity']
        if checks:
            lines.extend(['', f"Browser-copy sensitivity for {CONDITIONS[key[0]][0]}, session {key[1]}: "
                          f"{sum(checks.values())}/{len(checks)} flagged responses match after removing the observed escaped-line markers. "
                          'The primary strict grades use the saved response text.'])
    lines.extend(['', '[Per-task results](browser_results.json) · [Combined blind review packet](blind_review.json)', ''])
    (output / 'study_report.md').write_text('\n'.join(lines), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='append', type=Path, help='Include this session folder. Repeat to select multiple runs.')
    parser.add_argument('--meter-transport', choices=('buffered', 'websocket', 'http'),
                        help='Select sessions measured with this transport')
    args = parser.parse_args()
    folders = args.run or sorted(path for path in (ROOT / 'runs').glob('browser_study_*')
                                 if (path / 'session_report.md').is_file())
    output = ROOT / 'runs' / datetime.now(timezone.utc).strftime('browser_comparison_%Y%m%dT%H%M%S_%fZ')
    try:
        if args.meter_transport:
            folders = [path for path in folders if read(path / 'session.json').get('meter_transport', 'http') == args.meter_transport]
        if not folders:
            parser.error('No completed or partial browser study sessions matched this selection')
        analyze(folders, output)
    except (ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))
    print(f'Report: {output / "study_report.md"}')


if __name__ == '__main__':
    main()
