#!/usr/bin/env python3
"""Step 40: audit an open-model coding sweep (tools/serve_open.py sweep -> tools/code_papers_open.py run), one tag per model.

For every tag <prefix>-<model> under private/analysis/codings/open/ this checks the run against the protocol and the
frozen hand-off package (g33), and describes what came back:

  protocol   model and revision in run.json equal tools/open_models.json; the vLLM launch arguments in the serve logs
             (LOG_DIR/serve_<model>_*.log, "non-default args") name the same revision and context; request settings
             (temperature, answer budget, chat_template_kwargs, reasoning_effort); system prompt sha256 equal to the
             frozen one; every paper's input sha256 equal to the frozen user file (code_papers_open --handoff)
  coverage   papers sent, papers never sent (too long for the model's --max-chars), papers not yet attempted
  outcome    ok / invalid / failed; finish_reason (length = the answer hit max_tokens); one draw per paper unless
             retried_invalid lists any; validation problems by category, recomputed with tools/check_coding.py on the
             saved replies (the run log keeps only their first 300 characters)
  cost       prompt, completion and reasoning tokens; seconds per paper

Output: private/data/roadmap/derived/open_sweep/<prefix>_audit.json, and a table on stdout.
Run   : python tools/roadmap/g40_open_sweep_audit.py --prefix s1 [--log-dir /fd3/metascience_runs/logs]
"""
from __future__ import annotations
import argparse
import ast
import json
import re
import statistics as st
import sys
from collections import Counter
from pathlib import Path

from common import DERIVED, PRIVATE, ROOT, log, write_json

sys.path.insert(0, str(ROOT / 'tools'))
import check_coding as cc  # noqa: E402

OPEN = PRIVATE / 'analysis' / 'codings' / 'open'
HANDOFF = PRIVATE / 'data' / 'roadmap' / 'handoff' / 'inquiry'
PRESETS = json.loads((ROOT / 'tools' / 'open_models.json').read_text())

CATEGORIES = [  # (name, test on one problem string); a paper counts once per category
    ('quote over 25 words', lambda e: 'over 25 words' in e),
    ('missing required field', lambda e: ': missing ' in e),
    ('value outside the codebook vocabulary', lambda e: ' not in [' in e),
    ('wrong type', lambda e: ': expected ' in e),
    ('field not in the schema', lambda e: ': unexpected ' in e),
    ('step numbering or page', lambda e: ': numbered ' in e or ': no page' in e),
    ('no final_paper sequence', lambda e: 'no final_paper sequence' in e),
    ('V checks inconsistent', lambda e: 'v_checks' in e and 'performed here' in e),
]


def categories(errs: list[str]) -> set[str]:
    out = set()
    for e in errs:
        hit = [n for n, t in CATEGORIES if t(e)]
        out |= set(hit) if hit else {'other'}
    return out


def served_args(log_dir: Path, model: str) -> list[dict]:
    """vLLM's 'non-default args' of every serve log of this model."""
    out = []
    for f in sorted(log_dir.glob(f'serve_{model}_*.log')):
        rec = None
        for line in f.open(errors='replace'):
            if rec is None and 'non-default args:' in line:
                d = ast.literal_eval(line.split('non-default args:', 1)[1].strip())
                rec = {'log': f.name, **{k: d.get(k) for k in ('model', 'revision', 'max_model_len', 'reasoning_parser',
                                                              'tensor_parallel_size', 'gpu_memory_utilization')}}
            elif rec is not None and 'Maximum concurrency for' in line:
                # vLLM: how many full-length requests the KV cache holds at once (requests beyond it queue)
                m = re.search(r'GPU KV cache size: ([\d,]+) tokens', line) or None
                rec['max_concurrency_full_length'] = float(re.search(r'([\d.]+)x', line).group(1))
                if m:
                    rec['kv_cache_tokens'] = int(m.group(1).replace(',', ''))
                break
        if rec:
            out.append(rec)
    return out


def med(xs):
    return st.median(xs) if xs else None


def audit(tag: str, model: str, frozen: dict, log_dir: Path) -> dict:
    run = json.loads((OPEN / tag / 'run.json').read_text())
    pre = PRESETS['models'][model]
    papers = run['papers']
    status = Counter(p['status'] for p in papers.values())
    finish = Counter(p.get('finish_reason') for p in papers.values() if p['status'] != 'failed')
    cats, only_quote, invalid_json, not_object = Counter(), 0, 0, 0
    for k, p in papers.items():
        if p['status'] != 'invalid':
            continue
        f = OPEN / tag / f'{k}.json'
        if not f.is_file() or str(p.get('why', '')).startswith('invalid_json'):
            invalid_json += 1
            cats['not valid JSON' + (' (answer cut at max_tokens)' if p.get('finish_reason') == 'length' else '')] += 1
            continue
        c = json.loads(f.read_text())
        errs = cc.validate(c)
        if not isinstance(c, dict):
            not_object += 1
        cs = categories(errs)
        cats.update(cs)
        only_quote += cs == {'quote over 25 words'}
    use = [p.get('usage') or {} for p in papers.values() if p['status'] != 'failed']
    srv = served_args(log_dir, model)
    sent = set(papers)
    opts = run.get('request_options', {})
    return {
        'tag': tag, 'model': run['model'], 'revision': run.get('revision'),
        'protocol': {
            'model_matches_preset': run['model'] == pre['repo'],
            'revision_matches_preset': run.get('revision') == pre['revision'],
            'served': srv,
            'served_revision_matches': bool(srv) and all(s['revision'] == pre['revision'] for s in srv),
            'served_context': sorted({s['max_model_len'] for s in srv}),
            'max_concurrency_full_length': min((s['max_concurrency_full_length'] for s in srv if 'max_concurrency_full_length' in s), default=None),
            'reclassified_from_failed': sum(1 for p in papers.values() if p.get('reclassified')),
            'request_options': opts,
            'answer_budget': (run.get('input_limits') or {}).get('max_tokens'),
            'system_prompt_frozen': run.get('system_sha256') == frozen['system_sha256'],
            'inputs_frozen': sum(frozen['user'].get(k) == p.get('xml_sha256') for k, p in papers.items()),
            'one_draw_per_paper': not run.get('retried_invalid'),
            'retried_invalid': len(run.get('retried_invalid', [])),
            'repaired_after_failure': sum(1 for p in papers.values() if p.get('previous')),
        },
        'coverage': {'frozen_papers': len(frozen['user']), 'sent': len(sent),
                     'never_sent': len(set(frozen['user']) - sent),
                     'max_chars': (run.get('input_limits') or {}).get('max_chars')},
        'outcome': {'status': dict(status), 'finish_reason': dict(finish),
                    'invalid_by_category': dict(cats.most_common()),
                    'invalid_only_quote_length': only_quote, 'invalid_json': invalid_json, 'not_an_object': not_object},
        'cost': {'prompt_tokens': sum(u.get('prompt_tokens', 0) for u in use),
                 'completion_tokens': sum(u.get('completion_tokens', 0) for u in use),
                 'reasoning_tokens': sum((u.get('completion_tokens_details') or {}).get('reasoning_tokens') or 0 for u in use),
                 'median_completion_tokens': med([u['completion_tokens'] for u in use if 'completion_tokens' in u]),
                 'median_seconds': med([p['seconds'] for p in papers.values() if p['status'] != 'failed']),
                 'first': min((p['date'] for p in papers.values()), default=None),
                 'last': max((p['date'] for p in papers.values()), default=None)},
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--prefix', required=True)
    ap.add_argument('--log-dir', default='/fd3/metascience_runs/logs')
    a = ap.parse_args()
    h = json.loads((HANDOFF / 'handoff.json').read_text())['data']
    frozen = {'system_sha256': h['system_sha256'],
              'user': {json.loads(l)['key']: json.loads(l)['user_sha256'] for l in (HANDOFF / 'papers.jsonl').read_text().splitlines() if l.strip()}}
    rows = []
    for m in PRESETS['models']:
        tag = f'{a.prefix}-{m}'
        if (OPEN / tag / 'run.json').is_file():
            rows.append(audit(tag, m, frozen, Path(a.log_dir)))
    out = DERIVED / 'open_sweep' / f'{a.prefix}_audit.json'
    write_json(out, rows, [str(Path('analysis/codings/open') / r['tag'] / 'run.json') for r in rows] +
               ['data/roadmap/handoff/inquiry/handoff.json', 'data/roadmap/handoff/inquiry/papers.jsonl', 'tools/open_models.json'],
               {'prefix': a.prefix, 'log_dir': a.log_dir})
    print(f"{'tag':22s} {'rev':5s} {'srv':5s} {'sys':5s} {'inputs':>7s} {'sent':>5s} {'ok':>4s} {'inv':>4s} {'fail':>4s} {'cut':>4s} {'qonly':>5s} {'med s':>6s}")
    for r in rows:
        p, o = r['protocol'], r['outcome']
        print(f"{r['tag']:22s} {str(p['revision_matches_preset']):5s} {str(p['served_revision_matches']):5s} {str(p['system_prompt_frozen']):5s} "
              f"{p['inputs_frozen']:>7d} {r['coverage']['sent']:>5d} {o['status'].get('ok', 0):>4d} {o['status'].get('invalid', 0):>4d} "
              f"{o['status'].get('failed', 0):>4d} {o['finish_reason'].get('length', 0):>4d} {o['invalid_only_quote_length']:>5d} "
              f"{r['cost']['median_seconds'] or 0:>6.0f}")
    print(f'written {out}')
    log('g40_open_sweep_audit.py', f'open-model sweep audit {a.prefix}', len(rows), f'{len(rows)} tags')


if __name__ == '__main__':
    main()
