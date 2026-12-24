#!/usr/bin/env python3
"""Link full texts kept outside the clone (on siletzia, /fd1/paper_data) into private/, where the coders look for them.

The GPU bundle (g39_gpu_bundle.py) lists every full text relative to the private root: files.txt
(data/roadmap/pdfs/..., data/roadmap/review/...) and external.txt (papers recorded by absolute path, which
code_papers.queue_file finds under private/external/<name>). Copy them to PAPER_DATA with the same relative paths:

  rsync -av --files-from=private/data/roadmap/gpu_bundle/files.txt private/ HOST:/fd1/paper_data/
  rsync -av --no-relative --files-from=private/data/roadmap/gpu_bundle/external.txt / HOST:/fd1/paper_data/external/

then run this. Each file is found at PAPER_DATA/<path>, or else by its name anywhere under PAPER_DATA (names in the
bundle are unique), and linked as private/<path>, in real directories so the private repository's ignore rules
(pdfs/, *.pdf) keep the links out of git. Files already in private/ are left alone. Rerun after more files arrive.

  python tools/roadmap/link_paper_data.py [--root /fd1/paper_data] [--verify] [--dry-run]

--verify checks the sha256 of every linked file against gpu_bundle/SHA256SUMS. Missing files are listed in
PAPER_DATA/missing.txt (outside both repositories).
"""
from __future__ import annotations
import argparse
import hashlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PRIVATE = Path(os.environ['METASCIENCE_PRIVATE']).resolve() if os.environ.get('METASCIENCE_PRIVATE') else ROOT / 'private'
BUNDLE = PRIVATE / 'data' / 'roadmap' / 'gpu_bundle'


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--root', default=os.environ.get('PAPER_DATA', '/fd1/paper_data'))
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--dry-run', action='store_true')
    a = ap.parse_args()
    root = Path(a.root)
    if not root.is_dir():
        sys.exit(f'{root} does not exist yet')

    want = [l for l in (BUNDLE / 'files.txt').read_text().splitlines() if l.strip()]
    want += ['external/' + Path(l).name for l in (BUNDLE / 'external.txt').read_text().splitlines() if l.strip()]
    by_name = {}
    for dirpath, _, names in os.walk(root):
        for n in names:
            by_name.setdefault(n, Path(dirpath) / n)

    n_have = n_linked = 0
    missing, linked = [], []
    for rel in want:
        dest = PRIVATE / rel
        if dest.exists():
            n_have += 1
            if dest.is_symlink():
                linked.append(rel)
            continue
        src = root / rel
        if not src.is_file():
            src = by_name.get(Path(rel).name)
        if src is None:
            missing.append(rel)
            continue
        if not a.dry_run:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.is_symlink():  # dangling link from an earlier layout
                dest.unlink()
            dest.symlink_to(src.resolve())
        n_linked += 1
        linked.append(rel)

    print(f'{len(want)} files in the bundle: {n_have} already in private/, {n_linked} linked now, {len(missing)} missing')
    if missing and not a.dry_run:
        (root / 'missing.txt').write_text('\n'.join(missing) + '\n')
        print(f'missing listed in {root / "missing.txt"}; first: {missing[:3]}')

    if a.verify and linked and not a.dry_run:
        sums = dict(reversed(l.split('  ', 1)) for l in (BUNDLE / 'SHA256SUMS').read_text().splitlines() if '  ' in l)
        bad = [r for r in linked if r in sums and sha256(PRIVATE / r) != sums[r]]
        print(f'verified {sum(r in sums for r in linked)} linked files: {len(bad)} mismatches', *bad[:10], sep='\n  ')


if __name__ == '__main__':
    main()
