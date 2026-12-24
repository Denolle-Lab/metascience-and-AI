#!/usr/bin/env python3
"""Step 41: the tables of the open-model sweep report, from the audit (g40) and the agreement files (g38).

Inputs : derived/open_sweep/<prefix>_audit.json (g40_open_sweep_audit.py)
         derived/model_agreement/<prefix>-<set>-<mode>.json for set in calc1, r2 and mode in strict, tolerant (g38)
Output : derived/open_sweep/<prefix>_tables.md (markdown tables the report includes verbatim) and
         derived/open_sweep/<prefix>_tables.json (the same numbers)
Intervals: 95%. Proportions (valid share, match rates): Wilson score interval. Means of per-paper similarities
         (Jaccard, sequence similarity): percentile bootstrap over papers, 2,000 resamples; every interval draws
         from its own generator seeded 0, so an interval does not depend on which tables were built before it.
Common subset: the calc1 agreement is also given on the papers that every model of 12B or more with at least
         100 valid codings coded validly, so that those rows compare the same papers.
Run    : python tools/roadmap/g41_open_sweep_tables.py --prefix s1
"""
from __future__ import annotations
import argparse
import json
import math
import random

from common import DERIVED, log, write_json

MODELS = [('qwen3.5-4b', 'Qwen 3.5', 4), ('qwen3.5-9b', 'Qwen 3.5', 9), ('qwen3.5-27b', 'Qwen 3.5', 27), ('qwen3.6-27b', 'Qwen 3.6', 27),
          ('gemma4-e4b', 'Gemma 4', 4), ('gemma4-12b', 'Gemma 4', 12), ('gemma4-31b', 'Gemma 4', 31),
          ('olmo3-7b', 'OLMo 3', 7), ('olmo3.1-32b', 'OLMo 3.1', 32)]
BINARY = ('entry_state', 'entry_node', 'decisive_mode', 'outcome')
MEANS = ('node_set_jaccard', 'mode_set_jaccard', 'node_seq_similarity', 'mode_seq_similarity')


def wilson(k: int, n: int) -> tuple[float, float]:
    if not n:
        return (float('nan'), float('nan'))
    z, p = 1.96, k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (max(0.0, c - h), min(1.0, c + h))


def boot(xs: list[float], b: int = 2000, seed: int = 0) -> tuple[float, float]:
    if not xs:
        return (float('nan'), float('nan'))
    rng = random.Random(seed)
    ms = sorted(sum(rng.choices(xs, k=len(xs))) / len(xs) for _ in range(b))
    return (ms[int(0.025 * b)], ms[int(0.975 * b) - 1])


def fmt(v, lo, hi) -> str:
    return '–' if v is None or math.isnan(v) else f'{v:.2f} [{lo:.2f}, {hi:.2f}]'


def agreement(prefix: str, name: str, only: set | None = None) -> dict:
    f = DERIVED / 'model_agreement' / f'{prefix}-{name}.json'
    if not f.is_file():
        return {}
    d = json.loads(f.read_text())['data']
    out = {}
    coders = [c['label'] for c in d['coders'][1:]]
    for lab in coders:
        rows = [v[lab] for k, v in d['per_paper'].items() if lab in v and (only is None or k in only)]
        n = len(rows)
        r = {'n': n}
        for m in BINARY:
            k = sum(bool(x[m]) for x in rows)
            r[m] = (k / n if n else None, *wilson(k, n))
        for m in MEANS:
            xs = [float(x[m]) for x in rows]
            r[m] = (sum(xs) / n if n else None, *boot(xs))
        out[lab] = r
    rows = list(((d.get('floor') or {}).get('per_paper') or {}).values())
    if rows and only is None:
        n = len(rows)
        out['_floor'] = {'n': n, **{m: (sum(bool(x[m]) for x in rows) / n, *wilson(sum(bool(x[m]) for x in rows), n)) for m in BINARY},
                         **{m: (sum(float(x[m]) for x in rows) / n, *boot([float(x[m]) for x in rows])) for m in MEANS}}
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--prefix', required=True)
    a = ap.parse_args()
    audit = {r['tag'].split('-', 1)[1]: r for r in json.loads((DERIVED / 'open_sweep' / f'{a.prefix}_audit.json').read_text())['data']}
    agr = {f'{s}-{m}': agreement(a.prefix, f'{s}-{m}') for s in ('calc1', 'r2') for m in ('strict', 'tolerant')}
    f = DERIVED / 'model_agreement' / f'{a.prefix}-calc1-strict.json'
    common, big = None, []
    if f.is_file():
        pp = json.loads(f.read_text())['data']['per_paper']
        big = [m for m, _, size in MODELS if size >= 12 and agr['calc1-strict'].get(m, {}).get('n', 0) >= 100]
        common = {k for k, v in pp.items() if all(m in v for m in big)}
        agr['calc1-strict-common'] = agreement(a.prefix, 'calc1-strict', common)
    md = []

    md += ['### Table 1. Validity of the codings (strict validator, one draw per paper)', '',
           '| Model | Family | Size (B) | Sent | Valid | Valid share [95% CI] | Invalid | Failed | Answer cut at budget | Invalid only for quote length | Valid if long quotes tolerated | Median output tokens | Median s per request (includes queueing) | Full-length requests the KV cache holds at once |',
           '|:--|:--|--:|--:|--:|:--|--:|--:|--:|--:|--:|--:|--:|--:|']
    for m, fam, size in MODELS:
        r = audit.get(m)
        if not r:
            md.append(f'| `{m}` | {fam} | {size} | pending | | | | | | | | | | |'); continue
        s, o = r['outcome']['status'], r['outcome']
        n, ok = r['coverage']['sent'], s.get('ok', 0)
        lo, hi = wilson(ok, n)
        md.append(f"| `{m}` | {fam} | {size} | {n} | {ok} | {ok / n:.2f} [{lo:.2f}, {hi:.2f}] | {s.get('invalid', 0)} | {s.get('failed', 0)} | "
                  f"{o['finish_reason'].get('length', 0)} | {o['invalid_only_quote_length']} | {ok + o['invalid_only_quote_length']} | "
                  f"{r['cost']['median_completion_tokens']:.0f} | {r['cost']['median_seconds']:.0f} | "
                  f"{(r['protocol'].get('max_concurrency_full_length') or float('nan')):.2f} |")

    cats = sorted({c for r in audit.values() for c in r['outcome']['invalid_by_category']},
                  key=lambda c: -sum(r['outcome']['invalid_by_category'].get(c, 0) for r in audit.values()))
    md += ['', '### Table 2. Invalid codings by kind of problem (papers; a coding can have several kinds)', '',
           '| Problem | ' + ' | '.join(f'`{m}`' for m, _, _ in MODELS if m in audit) + ' |',
           '|:--|' + '--:|' * sum(m in audit for m, _, _ in MODELS)]
    for c in cats:
        md.append(f'| {c} | ' + ' | '.join(str(audit[m]['outcome']['invalid_by_category'].get(c, 0)) for m, _, _ in MODELS if m in audit) + ' |')

    for s in ('calc1', 'r2'):
        for mode in ('strict', 'tolerant'):
            d = agr.get(f'{s}-{mode}') or {}
            if not d:
                continue
            title = {'strict': 'valid codings only (primary)', 'tolerant': 'codings whose only problem is quote length also counted (sensitivity)'}[mode]
            md += ['', f'### Agreement with Claude Opus 5.5 on the {s} papers: {title}', '',
                   '| Coder | Papers | Entry state | Decisive mode | Node set (Jaccard) | Mode set (Jaccard) | Node sequence similarity | Mode sequence similarity |',
                   '|:--|--:|:--|:--|:--|:--|:--|:--|']
            for lab in [m for m, _, _ in MODELS] + ['_floor']:
                r = d.get(lab)
                if not r:
                    continue
                name = 'Claude vs Claude, second independent run (noise floor; calc1 gold papers)' if lab == '_floor' else f'`{lab}`'
                md.append(f"| {name} | {r['n']} | " + ' | '.join(fmt(*r[k]) for k in ('entry_state', 'decisive_mode') + MEANS) + ' |')
    d = agr.get('calc1-strict-common') or {}
    if d:
        md += ['', f'### Agreement with Claude Opus 5.5 on the {len(common)} calc1 papers that all of '
               + ', '.join(f'`{m}`' for m in big) + ' coded validly (same papers in every row)', '',
               '| Coder | Papers | Entry state | Decisive mode | Node set (Jaccard) | Mode set (Jaccard) | Node sequence similarity | Mode sequence similarity |',
               '|:--|--:|:--|:--|:--|:--|:--|:--|']
        for lab in big:
            r = d[lab]
            md.append(f"| `{lab}` | {r['n']} | " + ' | '.join(fmt(*r[k]) for k in ('entry_state', 'decisive_mode') + MEANS) + ' |')
    out = DERIVED / 'open_sweep' / f'{a.prefix}_tables.md'
    out.write_text('\n'.join(md) + '\n')
    write_json(DERIVED / 'open_sweep' / f'{a.prefix}_tables.json', {'agreement': agr},
               [f'data/roadmap/derived/open_sweep/{a.prefix}_audit.json'] +
               [f'data/roadmap/derived/model_agreement/{a.prefix}-{k}.json' for k in agr], {'ci': 0.95, 'bootstrap': 2000, 'seed': 0, 'seed_scope': 'per interval',
                'common_subset_models': big, 'common_subset_papers': sorted(common or [])})
    print(f'written {out}')
    log('g41_open_sweep_tables.py', f'open-model sweep tables {a.prefix}', len(audit))


if __name__ == '__main__':
    main()
