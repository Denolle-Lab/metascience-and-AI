#!/usr/bin/env python3
"""Step 38: agreement between independent model coders (Gemma, Kimi, OLMo 3, ...) and the Claude reference.

Input : two or more coder folders, each holding <key>.json codings under agents/coder/coding.schema.json
        (open models: private/analysis/codings/open/<tag>/, written by tools/code_papers_open.py;
         Claude: private/analysis/codings/api/<tag>/; humans: derived/gold/human/<ID>/ once g11 has collected them)
        given as LABEL=DIR. The first coder is the reference.
        Optionally --floor A=DIR B=DIR: two runs of the same model on the same papers (e.g. api/fmt-P1 and api/fmt-P2),
        whose agreement is the run-to-run noise floor that between-model agreement is read against.
Output: derived/model_agreement/<name>.json
          coders           label, folder, files read, valid, invalid (with the first validator message)
          vs_reference     per coder: tools/check_coding.py agree() means against the reference on shared papers
          pairs            the same for every pair of coders
          alpha            Krippendorff's alpha (nominal) per field over all coders, on papers every coder coded
                           (fields and node-presence units exactly as g11_human_agreement.py)
          floor            agree() means and alpha for the --floor pair, if given
          per_paper        key -> coder -> agree() against the reference (to find the papers a model gets wrong)
Measures: same definitions as g11 (human agreement), so model-model, model-human and human-human numbers line up:
  entry_node, entry_state, outcome, decisive_mode   share of papers where the two codings match
  node_set_jaccard, mode_set_jaccard                Jaccard of the node / mode sets of the final-paper sequence
  node_seq_similarity, mode_seq_similarity          1 - edit distance / longer length, on the final-paper sequence
Invalid codings (failing tools/check_coding.py validate) are listed and left out, never repaired. Sensitivity only:
--tolerate-long-quotes counts a coding as valid when its sole problems are quotes over 25 words (the coding itself is
used unchanged); the choice is recorded in the output's params.
Run   : python tools/roadmap/g38_model_agreement.py --name calc1 \\
            claude=private/analysis/codings/api/calc1 gemma=private/analysis/codings/open/gemma-calc1 \\
            olmo=private/analysis/codings/open/olmo-calc1 --floor p1=private/analysis/codings/api/fmt-P1 p2=private/analysis/codings/api/fmt-P2
"""
from __future__ import annotations
import argparse
import itertools
import json
import sys
from pathlib import Path
from common import DERIVED, ROOT, log, rel, write_json
from g11_human_agreement import NODES, alpha_nominal

sys.path.insert(0, str(ROOT / 'tools'))
from check_coding import agree, validate  # noqa: E402

MEANS = ('entry_node', 'entry_state', 'outcome', 'decisive_mode', 'node_set_jaccard', 'mode_set_jaccard',
         'node_seq_similarity', 'mode_seq_similarity')
FIELDS = {
    'entry_state': lambda c: c['entry']['state'], 'entry_node': lambda c: c['entry']['node'],
    'outcome': lambda c: c['end']['outcome'], 'claim_status': lambda c: c['end']['claim_status'],
    'composition': lambda c: c['composition'], 'decisive_node': lambda c: c['decisive_move']['node'],
    'decisive_mode': lambda c: c['decisive_move']['mode'], 'gate_action': lambda c: c['gates']['action'],
    'gate_claim': lambda c: c['gates']['claim'], 'gate_registration': lambda c: c['gates']['registration'],
}


def coder_arg(s: str) -> tuple[str, Path]:
    if '=' not in s:
        raise argparse.ArgumentTypeError(f'expected LABEL=DIR, got {s}')
    k, v = s.split('=', 1)
    p = Path(v).resolve()
    if not p.is_dir():
        raise argparse.ArgumentTypeError(f'not a folder: {v}')
    return k, p


TOLERATE_LONG_QUOTES = False  # set from --tolerate-long-quotes (sensitivity analysis)


def load(label: str, folder: Path) -> tuple[dict, dict]:
    """Valid codings by paper key, and a record of what was read. Human files are <key>.<ID>.coding.json."""
    files = [f for f in sorted(folder.glob('*.json')) if f.name != 'run.json' and not f.name.endswith('.ratings.json')]
    ok, bad, mismatch = {}, [], []
    for f in files:
        try:
            c = json.loads(f.read_text())
            errs = validate(c)
            if TOLERATE_LONG_QUOTES:
                errs = [e for e in errs if 'over 25 words' not in e]
        except Exception as e:  # noqa: BLE001
            errs = [str(e).splitlines()[0]]
        if errs:
            bad.append({'file': f.name, 'error': str(errs[0])[:200], 'n_errors': len(errs)})
        else:
            # the paper is the one the file is named after: a model can misspell the key it writes inside the coding
            k = f.name.split('.')[0]
            if c.get('key') != k:
                mismatch.append({'file': f.name, 'key_written': c.get('key')})
            ok[k] = c
    return ok, {'label': label, 'folder': rel(folder), 'files': len(files), 'valid': len(ok), 'invalid': bad,
                'key_written_differs': mismatch}


def means(rows: list[dict]) -> dict:
    if not rows:
        return {'n': 0}
    return {'n': len(rows), **{k: round(sum(float(r[k]) for r in rows) / len(rows), 3) for k in MEANS}}


def alphas(cods: list[dict], keys: list[str]) -> dict:
    fp = lambda c: next(s for s in c['sequences'] if s['kind'] == 'final_paper')['steps']
    out = {}
    for name, get in FIELDS.items():
        try:
            out[name] = alpha_nominal([[get(c[k]) for c in cods] for k in keys])
        except (KeyError, TypeError, StopIteration):
            out[name] = None
    out['node_presence'] = alpha_nominal([[n in {s['node'] for s in fp(c[k])} for c in cods] for k in keys for n in NODES])
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('coders', nargs='+', type=coder_arg, help='LABEL=DIR, reference first')
    ap.add_argument('--name', required=True, help='output name: derived/model_agreement/<name>.json')
    ap.add_argument('--floor', nargs=2, type=coder_arg, metavar='LABEL=DIR', help='two runs of one model: noise floor')
    ap.add_argument('--tolerate-long-quotes', action='store_true',
                    help='sensitivity: a coding whose only problems are quotes over 25 words counts as valid')
    a = ap.parse_args()
    global TOLERATE_LONG_QUOTES
    TOLERATE_LONG_QUOTES = a.tolerate_long_quotes
    if len(a.coders) < 2:
        ap.error('need at least two coders')

    data, info = {}, []
    for label, folder in a.coders:
        data[label], i = load(label, folder)
        info.append(i)
    labels = [l for l, _ in a.coders]
    ref = labels[0]

    per_paper = {}
    vs_ref = {}
    for l in labels[1:]:
        shared = sorted(set(data[ref]) & set(data[l]))
        rows = []
        for k in shared:
            r = agree(data[ref][k], data[l][k]); rows.append(r)
            per_paper.setdefault(k, {})[l] = r
        vs_ref[l] = {**means(rows), 'only_reference': len(set(data[ref]) - set(data[l])), 'only_this': len(set(data[l]) - set(data[ref]))}

    pairs = {}
    for x, y in itertools.combinations(labels, 2):
        shared = sorted(set(data[x]) & set(data[y]))
        pairs[f'{x}|{y}'] = means([agree(data[x][k], data[y][k]) for k in shared])

    common_keys = sorted(set.intersection(*(set(data[l]) for l in labels)))
    out = {'reference': ref, 'coders': info, 'papers_coded_by_all': len(common_keys),
           'vs_reference': vs_ref, 'pairs': pairs,
           'alpha': alphas([data[l] for l in labels], common_keys) if common_keys else None}

    inputs = [rel(f) for _, f in a.coders]
    if a.floor:
        (la, fa), (lb, fb) = a.floor
        da, ia = load(la, fa); db, ib = load(lb, fb)
        shared = sorted(set(da) & set(db))
        frows = {k: agree(da[k], db[k]) for k in shared}
        out['floor'] = {'coders': [ia, ib], **means(list(frows.values())),
                        'alpha': alphas([da, db], shared) if shared else None, 'per_paper': frows}
        inputs += [rel(fa), rel(fb)]
    out['per_paper'] = per_paper

    dest = DERIVED / 'model_agreement' / f'{a.name}.json'
    write_json(dest, out, inputs + ['agents/coder/coding.schema.json'], {'tolerate_long_quotes': TOLERATE_LONG_QUOTES})
    log('g38_model_agreement.py', f'model agreement {a.name}', len(common_keys),
        f"reference {ref}; coders {', '.join(labels[1:])}; {len(common_keys)} papers coded by all")

    print(f'reference: {ref}; papers coded by all {len(common_keys)}; written {rel(dest)}')
    for i in info:
        print(f"  {i['label']:<12} {i['valid']:>4} valid of {i['files']:>4} files ({len(i['invalid'])} invalid)  {i['folder']}")
    cols = ('n',) + MEANS
    print('\n' + ' ' * 14 + ' '.join(f'{c[:10]:>10}' for c in cols))
    rows = list(vs_ref.items()) + ([('FLOOR', out['floor'])] if a.floor else [])
    for l, m in rows:
        print(f'{l:<14}' + ' '.join(f"{m.get(c, ''):>10}" for c in cols))
    if out['alpha']:
        print('\nalpha over all coders:', json.dumps(out['alpha']))


if __name__ == '__main__':
    main()
