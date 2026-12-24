# Coding papers at scale: runbook

For coding 1,000 or more papers under the codebook (`CODEBOOK.md`, v1.2.0), with the scripts in `tools/`. Everything written goes under `private/` (a separate repository, pushed to the private GitHub repository Denolle-Lab/metascience-private; full texts and keys stay out of it, gitignored); nothing here publishes data. For the roadmap codings, publication is a separate step: `tools/roadmap/g22_release.py` copies codings with quotes, derived tables and figure provenance into `data/roadmap-release/`, without paper texts, abstracts or review texts, and holds back per-paper records of the papers in human coding until that coding is done.

## 0. Before the first run

| Need | How |
|:--|:--|
| Python packages | `pip install anthropic` (the other scripts use the standard library; `pypdf` is not needed) |
| Claude credentials | `ant auth login`, or `export ANTHROPIC_API_KEY=...` |
| `pdftotext` | already at `/usr/local/bin/pdftotext`; used to check that each PDF is the paper |
| Optional, for full texts | `UNPAYWALL_EMAIL` (Unpaywall needs an email; none is sent without it), `WILEY_TDM_TOKEN` (Wiley text-and-data-mining token, covers AGU journals), `ELSEVIER_API_KEY` and optionally `ELSEVIER_INSTTOKEN` (from UW Libraries), `OPENALEX_API_KEY` |

**Licence check.** Open-access papers under CC BY can be sent to a model API. For subscription PDFs, check the University of Washington's licence with each publisher before sending them to a commercial model service; many text-and-data-mining licences restrict use with generative AI or third-party processing. `fetch_pdfs.py` records the route each file came by, so subscription files can be filtered out.

## 1. Build a corpus

```bash
# Nature and Science Earth-science research articles, 2005-2015, 1,000 drawn across citation deciles
python3 tools/corpus.py --name ns2005 --sources S137773608,S3880285 --years 2005-2015 --n 1000 --strata citation-decile
# Geoscience flagship journals by ISSN (GRL, JGR Solid Earth, EPSL, GJI, BSSA, WRR), 2010-2020
python3 tools/corpus.py --name geo2010 --issn 0094-8276,2169-9313,0012-821X,0956-540X,0037-1106,0043-1397 --years 2010-2020 --n 1000
```

Each run writes `private/corpus/<name>.jsonl` (one paper per line, with its stratum and citation metrics) and `<name>.meta.json` (the query, pool size, and seed). The Nature and Science pool for 2005 to 2015 holds about 1,700 qualifying papers, so a draw of 1,000 is most of it.

## 2. Get the full texts

```bash
python3 tools/fetch_pdfs.py add-manifest private/corpus/ns2005.jsonl
python3 tools/fetch_pdfs.py run            # about 5 requests per paper, 1 s between requests to one host
```

Papers it cannot fetch go into `private/download-list.md`, grouped by stratum, with APA citations and UW Libraries proxy links. PDFs saved anywhere under `~/Dropbox/ARTICLES/METASCIENCE/` are found on the next run by the DOI printed inside them. On the first run (66 papers) the open routes alone found 9; the Wiley and Elsevier tokens should raise that substantially for geoscience journals.

## 3. Pilot (do this before any large batch)

```bash
python3 tools/code_papers.py submit --limit 20 --tag pilot --dry-run   # count and rough cost
python3 tools/code_papers.py submit --limit 20 --tag pilot
python3 tools/code_papers.py collect --tag pilot --wait
python3 tools/code_papers.py cost --tag pilot                          # measured, from recorded usage
python3 tools/code_papers.py submit --keys <the same 20> --tag pilot-b # second independent run
python3 tools/check_coding.py agree-dir private/analysis/codings/api/pilot private/analysis/codings/api/pilot-b
python3 tools/check_coding.py agree-dir private/analysis/codings/agent private/analysis/codings/api/pilot
```

Include in the pilot the papers already coded by the Claude Code agent (`private/analysis/codings/agent/`) so the API coder can be compared with it.

**Go on to the full run only if:** every coding validates; test-retest agreement (pilot against pilot-b) reaches a node-set Jaccard of at least 0.7 and agreement on entry state and outcome in at least 80% of papers; and the measured cost per paper fits the budget. These thresholds are the seminar's, provisional.

## 4. Full run

```bash
python3 tools/code_papers.py submit --manifest private/corpus/ns2005.jsonl --tag ns2005-v1.1 --batch-size 200
python3 tools/code_papers.py collect --tag ns2005-v1.1 --wait     # batches finish within 24 hours, usually within 1
python3 tools/code_papers.py retry --tag ns2005-v1.1              # errored, expired, invalid, truncated
python3 tools/code_papers.py cleanup-files                        # delete uploaded PDFs afterwards
```

The tag names the corpus and codebook version; a codebook change gets a new tag, never an overwrite. State is in `private/analysis/codings/api/state.json`; every command can be rerun after an interruption.

## 5. Aggregate

```bash
python3 tools/aggregate_codings.py private/analysis/codings/api/ns2005-v1.1 --manifest private/corpus/ns2005.jsonl
```

Writes `papers.csv`, `transitions.csv`, `nodes.csv`, `tree.csv`, and `summary.md` to `private/analysis/codings/summary/`. The first comparison the seminar needs: do papers in the top citation deciles walk the tree differently from the bottom deciles (entry state, returns to a mode, use of H and D, outcome)?

## 6. Quality control throughout

- **Test-retest**: recode a random 5% under a second tag and report agreement with `check_coding.py agree-dir`.
- **Human check**: one human coding of at least four papers per corpus, with Cohen's kappa on entry state and outcome, before any count is cited.
- **Drift**: rerun the eight success papers under every new codebook version and compare.

## 7. Open models on a local GPU machine

Codes the same papers with open-weight models (Gemma, Kimi, OLMo 3, ...) served locally, for comparison with the Claude codings. `tools/code_papers_open.py` sends the same system prompt (codebook, schema, review addendum) and the same instruction as `tools/code_papers.py`, at temperature 0, to any OpenAI-compatible endpoint, and validates each reply with `tools/check_coding.py`. Local inference also keeps subscription full texts off third-party services (see the licence check in section 0).

**What git carries and what it does not.** Both repositories on branch `framework-v0.5` carry the code, codebook, schemas, manifests, handoff packages (`private/data/roadmap/handoff/`), review discussion texts and the Claude codings. Full texts are gitignored (`*.pdf`, `private/data/roadmap/pdfs/`) and go by rsync, listed by `tools/roadmap/g39_gpu_bundle.py`:

| List (under `private/data/roadmap/gpu_bundle/`) | Contents | Destination |
|:--|:--|:--|
| `files.txt` | `pdfs/` (PDFs, publisher XML, `<key>.xml.txt`, `.pdftotext/` cache) and every review PDF (referee reports, author responses, Nature peer review files) | same paths under `private/` |
| `external.txt` | papers the queue records by absolute path (Dropbox `ARTICLES/METASCIENCE/`, `private/pdfs/`) | `private/external/<name>`; `code_papers.queue_file` falls back there when the recorded path does not exist |
| `SHA256SUMS` | checksum of every file in both lists | |
| `coverage.json` | per paper: PDF, XML, `.xml.txt`, pdftotext cache | |

Full bundle on December 17, 2026: 5,598 files, 17.3 GB. Never copied: `keys.env`, `raw/` (API cache), `app/packets/` (human coders' copies).

**Use `--pdf-text` on every run.** Publisher XML exists for only part of each set; without the flag the rest is skipped. Papers exported on December 17, 2026 (`code_papers_open.py export`, no model called):

| Manifest | XML text only | with `--pdf-text` |
|:--|--:|--:|
| `derived/calc1/manifest.jsonl` (434 papers) | 188 | 431 |
| `derived/r2calc/manifest.jsonl` (205 papers) | 132 | 203 |

**Steps**

1. On this machine, refresh the lists after any new download: `python3 tools/roadmap/g39_gpu_bundle.py`, then commit and push `private/data/roadmap/gpu_bundle/`.
2. On the GPU machine, clone both repositories and check out the branch:
   ```bash
   git clone git@github.com:Denolle-Lab/metascience-and-AI.git && cd metascience-and-AI
   git checkout framework-v0.5
   git clone git@github.com:Denolle-Lab/metascience-private.git private && git -C private checkout framework-v0.5
   ```
3. From this machine, copy the full texts (`HOST` is the GPU machine; the clone sits in its home folder):
   ```bash
   cd ~/GitHub/metascience-and-AI
   rsync -av --files-from=private/data/roadmap/gpu_bundle/files.txt private/ HOST:metascience-and-AI/private/
   rsync -av --no-relative --files-from=private/data/roadmap/gpu_bundle/external.txt / HOST:metascience-and-AI/private/external/
   ```
4. On the GPU machine, check the copy; no output means every file matches:
   ```bash
   cd metascience-and-AI/private && shasum -a 256 -c data/roadmap/gpu_bundle/SHA256SUMS | grep -v ': OK$'; cd ..
   ```
5. Install the environment with pixi (no sudo, no conda; `pixi.toml` and `pixi.lock` at the repository root pin python 3.12, poppler for `pdftotext`, jsonschema, anthropic, and in the `gpu` environment vLLM 0.35.0 with torch 2.14.0 for CUDA 12):
   ```bash
   curl -fsSL https://pixi.sh/install.sh | bash && exec $SHELL      # once per machine
   cd ~/metascience-and-AI && pixi install -e gpu                    # about 10 GB under .pixi/, next to the clone
   pixi run -e gpu python -c "import vllm, torch; print(vllm.__version__, torch.cuda.is_available(), torch.cuda.device_count())"
   ```
   Clone onto a disk with room, or set `PIXI_CACHE_DIR` to one, if the home quota is small. Run every command below as `pixi run -e gpu <command>`, or open a shell in the environment with `pixi shell -e gpu`.
6. Serve a model and point the coder at it:
   ```bash
   export OPEN_LLM_MODEL=<model> OPEN_LLM_BASE_URL=http://localhost:8000/v1
   pixi run -e gpu serve        # vllm serve $OPEN_LLM_MODEL --max-model-len 131072; in tmux; add --tensor-parallel-size for several GPUs
   pixi run -e gpu code-smoke   # 3 papers of calc1, tag smoke; then pixi run compare-smoke
   ```
   Papers longer than `--max-chars` (default 200,000 characters, about 74,000 tokens at 2.7 characters per token) are skipped and listed, so the context length must hold that plus the system prompt and up to `--max-tokens` (default 32,000) of output.
7. Pilot on ten papers, read the codings, then run the set:
   ```bash
   python tools/code_papers_open.py run --pdf-text --manifest private/data/roadmap/derived/calc1/manifest.jsonl --tag gemma-calc1 --limit 10
   python tools/code_papers_open.py status --tag gemma-calc1
   python tools/code_papers_open.py run --pdf-text --manifest private/data/roadmap/derived/calc1/manifest.jsonl --tag gemma-calc1 --workers 8
   ```
   Add `--review-dir private/data/roadmap/review` to code review sequences and disclosures as well. Codings go to `private/analysis/codings/open/<tag>/<key>.json`; `run.json` beside them records the model, endpoint, prompt sha256, the sha256 of each input text, its source (`xml` or `pdftotext`), tokens and seconds.
8. Compare with Claude, with two Claude runs on the same papers as the noise floor:
   ```bash
   python tools/roadmap/g38_model_agreement.py --name calc1 \
       claude=private/analysis/codings/api/calc1 \
       gemma=private/analysis/codings/open/gemma-calc1 olmo=private/analysis/codings/open/olmo-calc1 \
       --floor p1=private/analysis/codings/api/fmt-P1 p2=private/analysis/codings/api/fmt-P2
   ```
   The output is `private/data/roadmap/derived/model_agreement/calc1.json`, with the same measures as the human agreement (`g11`), so model-model, model-human and human-human numbers line up. Invalid codings are listed and left out.
9. Commit and push `private/analysis/codings/open/` and `derived/model_agreement/` from the GPU machine; full texts stay out of git.

The Claude codings were read from page images as well as text when the PDF was sent, and the open models read text only. The format test found XML-only and PDF Claude codings agree within noise (`derived/format_test`). The `source` field in `run.json` lets agreement be split by text source.

### 7a. siletzia: what is set up (December 19, 2026)

4 × A100 80GB, vLLM 0.35.0 in the pixi `gpu` environment. Ampere has no native FP8 or NVFP4, so the presets are bf16 (gpt-oss: MXFP4).

| Where | What |
|:--|:--|
| `/fd1/paper_data` | full texts, laid out as the private root (`data/roadmap/pdfs/…`, `data/roadmap/review/…`, `external/…`): rsync to `HOST:/fd1/paper_data/` instead of `HOST:metascience-and-AI/private/` in step 3, then `pixi run link-papers` links them into `private/` file by file and checks every sha256 (rerun after each copy; files it cannot find go to `/fd1/paper_data/missing.txt`; it also finds files by name if the layout differs) |
| `/fd3/hf_cache` | model weights (`HF_HOME`; `/fd1` has too little room) |
| `~/.config/metascience/keys.env` | `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `HF_TOKEN` (mode 600, outside the repositories) |
| `~/.pixi/bin/codex` | OpenAI Codex CLI 0.177.4 (`pixi global install codex`); `codex login` once |

**Open models** (`tools/open_models.json`, updated December 20, 2026; `pixi run -e gpu models` lists them). The same builds as Repère's size sweep (`~/repere/config/models/open_models.yaml`): same names, pinned revisions, thinking off. Served offline at the pinned revision, context 65,536 tokens (98% of the 581 handoff papers fit with an 8,192-token answer; 571 are sent), temperature 0.

| Group | Family | Sizes (names) | GPUs each |
|:--|:--|:--|:--|
| sweep (thinking off) | Qwen | `qwen3.5-4b`, `qwen3.5-9b`, `qwen3.5-27b`, `qwen3.6-27b` | 1 |
| sweep | Gemma 4 | `gemma4-e4b`, `gemma4-12b`, `gemma4-31b` | 1 |
| sweep | OLMo 3 (no thinking mode) | `olmo3-7b`, `olmo3.1-32b` | 1, 2 |
| extra | reasoning, large tier | `olmo3.1-32b-think` (32k answer budget, about 70% of papers fit), `gpt-oss-120b` (effort low), `qwen3.5-122b-a10b` (thinking off) | 2, 2, 4 |

`sweep` serves each model in turn, codes, stops the server and goes on; a rerun resumes every tag where it stopped, and a tag refuses a different model, revision or request setting. Logs go to `/fd3/metascience_runs/logs/`, codings to `private/analysis/codings/open/<prefix>-<model>/`:

```bash
# in tmux; one sweep per free GPU (or GPU pair), each on its own port
pixi run -e gpu sweep qwen3.5-4b,qwen3.5-9b,qwen3.5-27b,qwen3.6-27b --gpus 3 --port 8000 --tag-prefix s1 -- \
    --handoff private/data/roadmap/handoff/inquiry --workers 8
pixi run -e gpu sweep olmo3.1-32b --gpus 0,1 --port 8001 --tag-prefix s1 -- --handoff private/data/roadmap/handoff/inquiry --workers 8
# one model by hand
pixi run -e gpu serve-preset gemma4-31b --gpus 0 --port 8000
eval "$(pixi run -e gpu python tools/serve_open.py env gemma4-31b --port 8000)"
pixi run -e gpu python tools/code_papers_open.py run --handoff private/data/roadmap/handoff/inquiry $OPEN_LLM_FLAGS --tag s1-gemma4-31b --limit 10
```

The GPUs are shared (Repère's evaluation server, other users' jobs): check `nvidia-smi` and pick free ones. NCCL on this machine needs InfiniBand and peer-to-peer off; `serve_open.py` sets both.

**Before the full texts arrive**, `--handoff private/data/roadmap/handoff/inquiry` codes from the g33 handoff prompts (577 of 581 papers, 377 of calc1; refused if the codebook changed since). `run.json` records `text_source: handoff`.

**Commercial models.** Claude: `tools/code_papers.py` as in sections 3 and 4 (needs `ANTHROPIC_API_KEY`). OpenAI models go through the same open coder, text only, so they compare with the open models on equal inputs:

```bash
export OPEN_LLM_BASE_URL=https://api.openai.com/v1 OPEN_LLM_MODEL=<model id from /v1/models>
export OPEN_LLM_TOKEN_PARAM=max_completion_tokens OPEN_LLM_TEMPERATURE=none OPEN_LLM_REASONING_EFFORT=high
pixi run python tools/code_papers_open.py run --pdf-text --manifest <manifest> --tag <model>-calc1 --limit 3
```

`OPENAI_API_KEY` is used when `OPEN_LLM_API_KEY` is unset; the request settings go into `run.json`.

## Cost and time (measured on the format test, October 25, 2026)

| Item | Assumption | Per paper | 1,000 papers |
|:--|:--|:--|:--|
| Input | about 2,300 tokens per PDF page (text plus page image), 10 to 20 pages, codebook cached | 23,000 to 46,000 tokens | |
| Output | about 10,000 tokens, thinking included | | |
| Price, estimated beforehand | Claude Opus 5.5, $4 input and $20 output per million tokens, batches at half price | about $0.15 to $0.20 | about $150 to $200 |
| Price, measured | 24 batch requests on six papers, effort high (`code_papers.py cost --tag fmt-P1` etc.): PDF alone $0.26 to $0.27; PDF plus the located XML text $0.34 to $0.39 | $0.27 to $0.39 | about $270 to $390 |

Long Methods sections or supplements can double the input. Batches finish within 24 hours. Fetching runs about one paper every 5 to 10 seconds.

## Change log

| Date | Change |
|:--|:--|
| 2026-12-20 | Section 7a: open models aligned with Repère's size sweep (12 pinned builds, thinking off, 65,536 context), `sweep` runner, revision and thinking switch recorded in `run.json` |
| 2026-12-19 | Section 7a: siletzia setup (`/fd1/paper_data` linker, `/fd3/hf_cache`, five open-model presets and `serve_open.py`, `--handoff` input, OpenAI request settings, Codex CLI) |
| 2026-12-18 | Section 7, steps 5 and 6: pixi environments (`pixi.toml`, `pixi.lock`) replace pip and venv |
| 2026-12-17 | Section 7: open models on a local GPU machine (rsync bundle from g39, `--pdf-text`, comparison with g38) |
| 2026-10-25 | Measured cost from the format test replaces the estimate; the batch coder now puts the schema in the prompt (constrained decoding refused the schema as too large) |
| 2026-10-21 | First runbook: corpus builder, manifest queueing, Files API batches with state and retries, aggregation, pilot gates |
