"""Run bounded LoRA and from-scratch feasibility jobs using separate synthetic splits."""

import argparse
import gc
import hashlib
import importlib.metadata
import json
import math
import os
import random
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

import yaml

from pilot_power import record_window
from power_monitor import PowerMonitor
from run_benchmark_day import meter_lock
from run_direct_pilot import ROOT, persist, utc_now
from training_smoke_data import corpus, validate


BASE = 'HuggingFaceTB/SmolLM2-135M'
REVISION = '93efa2f097d58c2a74874c7e644dbc9b0cee75a2'
DOMAINS = ('coding', 'document_qa', 'defensive_logs', 'reasoning')
SEED = 20261126
MAX_INPUT = 192
MAX_NEW_TOKENS = 12
DEFAULT_STEPS = 256


class ByteTokenizer:
    pad_token_id = 0
    bos_token_id = 1
    eos_token_id = 2

    def encode(self, text, add_special_tokens=False):
        return [value + 3 for value in text.encode('utf-8')]

    def decode(self, ids, skip_special_tokens=True):
        return bytes(value - 3 for value in ids if value >= 3).decode('utf-8', errors='replace')


def prompt(row):
    return f'Question: {row["prompt"]}\nGive only the integer answer.\nAnswer:'


def encoded(tokenizer, row):
    prefix = tokenizer.encode(prompt(row), add_special_tokens=False)
    suffix = tokenizer.encode(' ' + row['answer'], add_special_tokens=False) + [tokenizer.eos_token_id]
    if not prefix or len(prefix) + len(suffix) > MAX_INPUT:
        raise ValueError(f'Input exceeds the fixed training context for {row["id"]}')
    return prefix, suffix


def make_batch(torch, tokenizer, row, device):
    prefix, suffix = encoded(tokenizer, row)
    return (torch.tensor([prefix + suffix], device=device, dtype=torch.long),
            torch.tensor([[-100] * len(prefix) + suffix], device=device, dtype=torch.long))


def train(torch, model, tokenizer, rows, device, steps, seed):
    model.train()
    fitted = [p for p in model.parameters() if p.requires_grad]
    if not fitted:
        raise ValueError('No trainable parameters')
    optimizer = torch.optim.AdamW(fitted, lr=0.0005)
    sampler = random.Random(seed)
    order = []
    losses = []
    tokens = 0
    while len(losses) < steps:
        epoch = list(rows)
        sampler.shuffle(epoch)
        for row in epoch[:steps - len(losses)]:
            input_ids, labels = make_batch(torch, tokenizer, row, device)
            optimizer.zero_grad(set_to_none=True)
            loss = model(input_ids=input_ids, labels=labels, use_cache=False).loss
            value = loss.item()
            if not math.isfinite(value):
                raise ValueError(f'Nonfinite loss at optimizer step {len(losses) + 1}')
            loss.backward()
            torch.nn.utils.clip_grad_norm_(fitted, 1.0, error_if_nonfinite=True)
            optimizer.step()
            losses.append(value)
            order.append(row['id'])
            tokens += input_ids.numel()
    return {'steps': len(losses), 'training_examples': len(rows), 'processed_tokens': tokens,
            'trainable_parameters': sum(p.numel() for p in fitted), 'example_order': order,
            'first_loss': losses[0], 'last_loss': losses[-1], 'step_losses': losses}


def evaluate(torch, model, tokenizer, rows, device, generate=False):
    model.eval()
    results = []
    with torch.no_grad():
        for row in rows:
            ids, labels = make_batch(torch, tokenizer, row, device)
            value = model(input_ids=ids, labels=labels, use_cache=False).loss.item()
            if not math.isfinite(value):
                raise ValueError(f'Nonfinite evaluation loss for {row["id"]}')
            entry = {'id': row['id'], 'domain': row['domain'], 'loss': value}
            if generate:
                prefix, _ = encoded(tokenizer, row)
                input_ids = torch.tensor([prefix], device=device, dtype=torch.long)
                started = time.perf_counter()
                continuation = model.generate(input_ids=input_ids, attention_mask=torch.ones_like(input_ids),
                                              max_new_tokens=MAX_NEW_TOKENS, do_sample=False,
                                              eos_token_id=tokenizer.eos_token_id, pad_token_id=tokenizer.pad_token_id
                                              if tokenizer.pad_token_id is not None else tokenizer.eos_token_id)
                decoded = tokenizer.decode(continuation[0, len(prefix):].tolist(), skip_special_tokens=True).strip()
                entry.update(expected=row['answer'], response=decoded, exact=decoded == row['answer'],
                             generated_tokens=continuation.shape[1] - len(prefix), elapsed_sec=time.perf_counter() - started)
            results.append(entry)
    return {'examples': len(results), 'mean_example_loss': mean(row['loss'] for row in results),
            'exact_matches': sum(row['exact'] for row in results) if generate else None, 'results': results}


def measured(torch, device, monitor, output, report, phase, action):
    cuda = str(device).startswith('cuda')
    if cuda:
        torch.cuda.synchronize(device)
        torch.cuda.reset_peak_memory_stats(device)

    def operation(_):
        try:
            return action()
        finally:
            if cuda:
                torch.cuda.synchronize(device)

    started = time.perf_counter()
    item = {'status': 'running', 'started_utc': utc_now()}
    report['phases'][phase] = item
    persist(output / 'training_report.json', report)
    print(f'Training check: {phase}', flush=True)
    try:
        if monitor is None:
            result, trace = operation(None), None
        else:
            result, trace = record_window(monitor, output / f'{phase}_power.csv', operation)
        item.update(status='completed', energy=trace)
        if isinstance(result, dict):
            item['result'] = result
        return result
    except KeyboardInterrupt:
        item['status'] = 'interrupted'
        raise
    except Exception:
        item['status'] = 'failed'
        raise
    finally:
        item['elapsed_sec'] = time.perf_counter() - started
        item['peak_cuda_allocated_bytes'] = torch.cuda.max_memory_allocated(device) if cuda else None
        persist(output / 'training_report.json', report)


def check_reload(before, after):
    if set(row['id'] for row in before['results']) != set(row['id'] for row in after['results']):
        raise ValueError('Reload evaluation used a different split')
    for a, b in zip(before['results'], after['results']):
        if a['id'] != b['id'] or not math.isclose(a['loss'], b['loss'], rel_tol=3e-4, abs_tol=1e-5):
            raise ValueError(f'Checkpoint reload changed evaluation for {a["id"]}')
    return {'held_out_examples_compared': len(before['results']), 'losses_match': True}


def run_lora(torch, device, measure, rows, output, steps):
    from huggingface_hub import snapshot_download
    from peft import LoraConfig, PeftModel, TaskType, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer

    started = time.perf_counter()
    path = snapshot_download(BASE, revision=REVISION, token=False, cache_dir=ROOT / 'artifacts' / 'training_base',
                             allow_patterns=['*.json', '*.txt', 'model.safetensors'])
    tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, trust_remote_code=False)
    setup = {'revision': REVISION, 'artifact_setup_sec': time.perf_counter() - started}

    def fresh():
        return AutoModelForCausalLM.from_pretrained(path, local_files_only=True, trust_remote_code=False,
                                                    use_safetensors=True, dtype=torch.float32).to(device)

    test = [r for r in rows if r['split'] == 'test']
    base = measure('lora_base_load', fresh)
    base_eval = measure('lora_base_held_out', lambda: evaluate(torch, base, tokenizer, test, device, generate=True))
    del base
    comparisons = {}
    for offset, domain in enumerate(DOMAINS):
        torch.manual_seed(SEED + offset)
        training = [r for r in rows if r['domain'] == domain and r['split'] == 'train']
        valid = [r for r in rows if r['domain'] == domain and r['split'] == 'validation']
        held_out = [r for r in test if r['domain'] in (domain, 'regression')]
        config = LoraConfig(task_type=TaskType.CAUSAL_LM, r=4, lora_alpha=8, lora_dropout=0.0,
                            target_modules=['q_proj', 'v_proj'], bias='none')
        model = measure(f'{domain}_adapter_load', lambda: get_peft_model(fresh(), config))
        measure(f'{domain}_optimize', lambda: train(torch, model, tokenizer, training, device, steps, SEED + offset))
        measure(f'{domain}_validation', lambda: evaluate(torch, model, tokenizer, valid, device))
        adapter_eval = measure(f'{domain}_held_out', lambda: evaluate(torch, model, tokenizer, held_out, device, generate=True))
        checkpoint = output / 'adapters' / domain
        measure(f'{domain}_adapter_save', lambda: model.save_pretrained(checkpoint, safe_serialization=True))
        del model
        gc.collect()
        reloaded = measure(f'{domain}_adapter_reload', lambda: PeftModel.from_pretrained(fresh(), checkpoint).to(device))
        reload_eval = measure(f'{domain}_reload_validation', lambda: evaluate(torch, reloaded, tokenizer, held_out, device))
        del reloaded
        gc.collect()
        comparisons[domain] = {'base_vs_adapter': [
            {'id': item['id'], 'base_exact': baseline['exact'], 'adapter_exact': item['exact'],
             'base_loss': baseline['loss'], 'adapter_loss': item['loss']}
            for item in adapter_eval['results'] for baseline in base_eval['results'] if baseline['id'] == item['id']],
            'reload': check_reload(adapter_eval, reload_eval),
            'adapter_sha256': hashlib.sha256((checkpoint / 'adapter_model.safetensors').read_bytes()).hexdigest()}
    return {'base_model': BASE, **setup, 'rank': 4, 'targets': ['q_proj', 'v_proj'], 'comparisons': comparisons}


def run_scratch(torch, device, measure, rows, output, steps):
    from transformers import LlamaConfig, LlamaForCausalLM

    tokenizer = ByteTokenizer()
    torch.manual_seed(SEED)
    data = {name: [r for r in rows if r['domain'] == 'reasoning' and r['split'] == name]
            for name in ('train', 'validation', 'test')}
    config = LlamaConfig(vocab_size=259, hidden_size=64, intermediate_size=128, num_hidden_layers=2,
                         num_attention_heads=4, num_key_value_heads=4, max_position_embeddings=256,
                         pad_token_id=0, bos_token_id=1, eos_token_id=2)
    model = measure('scratch_init', lambda: LlamaForCausalLM(config).to(device))
    initial = measure('scratch_initial_validation', lambda: evaluate(torch, model, tokenizer, data['validation'], device))
    outcome = measure('scratch_optimize', lambda: train(torch, model, tokenizer, data['train'], device, steps, SEED))
    final = measure('scratch_final_validation', lambda: evaluate(torch, model, tokenizer, data['validation'], device))
    held_out = measure('scratch_held_out', lambda: evaluate(torch, model, tokenizer, data['test'], device, generate=True))
    checkpoint = output / 'scratch'
    measure('scratch_save', lambda: model.save_pretrained(checkpoint, safe_serialization=True))
    del model
    restored = measure('scratch_reload', lambda: LlamaForCausalLM.from_pretrained(checkpoint,
                       local_files_only=True, use_safetensors=True).to(device))
    repeated = measure('scratch_reload_validation', lambda: evaluate(torch, restored, tokenizer, data['test'], device))
    return {'tokenizer': 'fixed UTF-8 bytes plus pad, BOS and EOS', 'parameters': outcome['trainable_parameters'],
            'initial_validation_loss': initial['mean_example_loss'], 'final_validation_loss': final['mean_example_loss'],
            'held_out_exact_matches': held_out['exact_matches'], 'reload': check_reload(held_out, repeated),
            'checkpoint_sha256': hashlib.sha256((checkpoint / 'model.safetensors').read_bytes()).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job', choices=('all', 'lora', 'scratch'), default='all')
    parser.add_argument('--steps', type=int, default=DEFAULT_STEPS)
    parser.add_argument('--device', choices=('cuda', 'cpu'), default='cuda')
    parser.add_argument('--unmetered', action='store_true', help='Local smoke test without a Shelly connection')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if not 1 <= args.steps <= 256:
        parser.error('Use 1–256 steps for this bounded training check')
    import torch

    if args.device == 'cuda' and not torch.cuda.is_available():
        parser.error('CUDA is unavailable in the training environment. Verify the NVIDIA driver and CUDA PyTorch wheel.')
    if args.device == 'cpu':
        torch.set_num_threads(min(4, torch.get_num_threads()))
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    os.environ['HF_HUB_DISABLE_IMPLICIT_TOKEN'] = '1'
    config = yaml.safe_load((ROOT / 'config.yaml').read_text(encoding='utf-8'))
    output = args.output or ROOT / 'runs' / datetime.now(timezone.utc).strftime('training_smoke_%Y%m%dT%H%M%S_%fZ')
    output.mkdir(parents=True)
    rows = corpus()
    validate(rows)
    raw = json.dumps(rows, indent=2, ensure_ascii=False).encode('utf-8')
    (output / 'fixtures.json').write_bytes(raw)
    report = {'started_utc': utc_now(), 'status': 'running', 'device': args.device, 'steps_per_job': args.steps,
              'job_requested': args.job, 'seed': SEED, 'dataset_sha256': hashlib.sha256(raw).hexdigest(),
              'versions': {name: importlib.metadata.version(name) for name in ('torch', 'transformers', 'peft', 'accelerate')},
              'cuda': torch.version.cuda if args.device == 'cuda' else None,
              'gpu': torch.cuda.get_device_name() if args.device == 'cuda' else None,
              'energy_scope': 'gross wall electricity in each named phase' if not args.unmetered else 'unmetered',
              'phases': {}, 'jobs': {}}
    device = torch.device(args.device)
    print(f'Training evidence: {output / "training_report.json"}', flush=True)
    try:
        with meter_lock() if not args.unmetered else nullcontext():
            monitor = None if args.unmetered else PowerMonitor.from_config(config.get('shelly', {}))
            if monitor is not None and not monitor.test_connection():
                raise RuntimeError('Shelly could not return a reading before training')

            def measure(phase, action):
                return measured(torch, device, monitor, output, report, phase, action)

            for name, run in [('scratch', run_scratch), ('lora', run_lora)]:
                if args.job not in ('all', name):
                    continue
                try:
                    report['jobs'][name] = {'status': 'completed', **run(torch, device, measure, rows, output, args.steps)}
                except (RuntimeError, ValueError, OSError, ImportError) as exc:
                    report['jobs'][name] = {'status': 'failed', 'error': str(exc)}
                    print(f'{name} check stopped: {exc}', flush=True)
                persist(output / 'training_report.json', report)
            report['optimization_energy_missing'] = [name for name, phase in report['phases'].items()
                                                     if name.endswith('_optimize') and monitor is not None
                                                     and (phase.get('energy') or {}).get('gross_joules') is None]
            complete = (all(row['status'] == 'completed' for row in report['jobs'].values())
                        and not report['optimization_energy_missing'])
            report['status'] = 'complete' if complete else 'complete_with_flags'
    except KeyboardInterrupt:
        report['status'] = 'interrupted'
        return 130
    except (RuntimeError, ValueError, OSError) as exc:
        report.update(status='failed', error=str(exc))
        print(f'Training check stopped: {exc}', flush=True)
    finally:
        report['ended_utc'] = utc_now()
        persist(output / 'training_report.json', report)
    return 0 if report['status'] == 'complete' else 2


if __name__ == '__main__':
    raise SystemExit(main())
