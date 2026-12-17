#!/usr/bin/env python3
"""Step 39: list the gitignored data sources an offline coding machine needs, for rsync, with checksums and coverage.

Git carries code, prompts, handoff packages, manifests and review discussion texts. It does not carry the full texts
(*.pdf is ignored everywhere; data/roadmap/pdfs/ is ignored). This lists them, relative to the private repository root:
  pdfs/**            paper PDFs, publisher XML, <key>.xml.txt (located text, what code_papers_open.py reads first),
                     .pdftotext/ cache (page text, the --pdf-text fallback when a paper has no XML)
  review/<key>/*.pdf referee reports, author responses (AR files, read by author_responses_for), Nature peer review files
With --text-only, only the derived text (*.xml.txt, .pdftotext/**/*.txt): enough for code_papers_open.py with or without
--pdf-text when the .pdftotext cache covers the papers, without the 15 GB of PDFs; review AR pages then come from the
tracked derived/review/author_responses/ cache, not rebuilt.
Never listed: keys.env, *.env, raw/ (API cache), app/packets/ (human coders' copies), logs.

Output: data/roadmap/gpu_bundle/files.txt     one path per line, relative to the private root (rsync --files-from)
        data/roadmap/gpu_bundle/SHA256SUMS    sha256 of each (check on the other side: cd private && shasum -a 256 -c)
        data/roadmap/gpu_bundle/coverage.json per paper in download-queue.json with status 'have': pdf, xml, xml.txt,
                                              pdftotext cache; counts of xml only / pdf only / both
Run   : python tools/roadmap/g39_gpu_bundle.py [--text-only]
Then  : rsync -av --files-from=private/data/roadmap/gpu_bundle/files.txt private/ HOST:metascience-and-AI/private/
        rsync -av --files-from=private/data/roadmap/gpu_bundle/external.txt --no-relative / HOST:metascience-and-AI/private/external/
        (on HOST) cd metascience-and-AI/private && shasum -a 256 -c data/roadmap/gpu_bundle/SHA256SUMS | grep -v ': OK$'
"""
from __future__ import annotations
import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from common import ROOT, log, write_json

sys.path.insert(0, str(ROOT / 'tools'))
import code_papers as cp  # noqa: E402

PRIV = cp.PRIVATE
RD = PRIV / 'data' / 'roadmap'
OUT = RD / 'gpu_bundle'
NEVER = ('.env', '.log', '.DS_Store')


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--text-only', action='store_true')
    a = ap.parse_args()

    files = []
    for p in sorted((RD / 'pdfs').rglob('*')):
        if not p.is_file() or p.name.endswith(NEVER):
            continue
        if a.text_only and not (p.name.endswith('.xml.txt') or ('.pdftotext' in p.parts and p.suffix == '.txt')):
            continue
        files.append(p)
    if not a.text_only:
        files += sorted(p for p in (RD / 'review').rglob('*.pdf') if p.is_file())

    q = json.loads(cp.QUEUE.read_text())
    cache = RD / 'pdfs' / '.pdftotext' / 'papers'
    cov, kinds = {}, Counter()
    for k, v in q.items():
        if v.get('status') != 'have' or not v.get('file'):
            continue
        pdf = cp.queue_file(v['file'])
        row = {'pdf': pdf.is_file(), 'xml': pdf.with_suffix('.xml').is_file(), 'xml_txt': pdf.with_suffix('.xml.txt').is_file(),
               'pdftotext_cache': any(cache.rglob(pdf.name + '.txt'))}
        cov[k] = row
        kinds['both' if row['pdf'] and row['xml_txt'] else 'xml_only' if row['xml_txt'] else 'pdf_only' if row['pdf']
              else 'neither'] += 1
        if row['pdf'] and not row['xml_txt'] and not row['pdftotext_cache']:
            kinds['pdf_only_without_cache'] += 1

    # papers the queue records by absolute path outside the private repository: copied as external/<name>
    # (code_papers.queue_file falls back to private/external/<name> when the recorded path does not exist)
    ext = sorted({Path(v['file']) for v in q.values() if v.get('status') == 'have' and str(v.get('file', '')).startswith('/')
                  and Path(v['file']).is_file()}, key=str)
    if len({p.name for p in ext}) != len(ext):
        sys.exit('two external papers share a file name; external/<name> would collide')
    outside = ext  # all of them, even those under private/pdfs/: the queue records the absolute path, so the fallback is by name
    OUT.mkdir(parents=True, exist_ok=True)
    relp = [str(p.relative_to(PRIV)) for p in files]
    (OUT / 'files.txt').write_text('\n'.join(relp) + '\n')
    (OUT / 'external.txt').write_text(''.join(f'{p}\n' for p in outside))
    (OUT / 'SHA256SUMS').write_text(''.join(f'{sha(p)}  {r}\n' for p, r in zip(files, relp))
                                    + ''.join(f'{sha(p)}  external/{p.name}\n' for p in outside))
    total = sum(p.stat().st_size for p in files + outside)
    files_n = len(files) + len(outside)
    write_json(OUT / 'coverage.json', {'mode': 'text-only' if a.text_only else 'full', 'files': len(files),
                                       'bytes': total, 'papers': dict(kinds), 'per_paper': cov},
               ['download-queue.json', 'data/roadmap/pdfs/', 'data/roadmap/review/'])
    log('g39_gpu_bundle.py', 'offline coding bundle', len(files), f"{total / 1e9:.1f} GB; {dict(kinds)}")
    print(f'{files_n} files ({len(outside)} recorded by absolute path, listed in external.txt), {total / 1e9:.2f} GB')
    print('papers with status have:', dict(kinds))


if __name__ == '__main__':
    main()
