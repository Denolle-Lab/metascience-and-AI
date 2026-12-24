#!/usr/bin/env python3
"""Download, serve and sweep the open models of tools/open_models.json with vLLM, for tools/code_papers_open.py.

Weights live in the preset file's hf_home (/fd3/hf_cache on siletzia) unless HF_HOME is set; `serve` and `sweep` run
offline (HF_HUB_OFFLINE=1) at each model's pinned revision. Run inside the gpu environment:
`pixi run -e gpu python tools/serve_open.py ...`.

Commands
  list [--group sweep|extra]   models, GPUs each needs, revision, and whether the weights are on disk
  download NAME [NAME ...]     fetch weights at the pinned revision (`all` for every model); resumes
  serve NAME [--gpus 0] [--port 8000] [-- vllm flags]
                               exec `vllm serve` with the model's settings; run it in tmux
  env NAME [--port 8000]       print the coder's exports for that model:
                                 eval "$(python tools/serve_open.py env gemma4-31b)"
  sweep MODELS --gpus G --tag-prefix P [--port 8000] -- <code_papers_open.py run flags>
                               for each model in turn (MODELS: names, comma-separated, or a group: sweep, extra):
                               serve it on G, wait until ready, run code_papers_open.py with tag <P>-<model>, stop the
                               server. Resumable: rerun the same command and each tag codes only the papers not yet ok.
                               Two sweeps on different GPUs and ports run side by side. Logs in LOG_DIR.
                                 sweep qwen3.5-4b,qwen3.5-9b --gpus 3 --tag-prefix s1 -- \\
                                     --handoff private/data/roadmap/handoff/inquiry --workers 8
"""
from __future__ import annotations
import argparse
import json
import os
import shlex
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRESETS = json.loads((ROOT / 'tools' / 'open_models.json').read_text())
MODELS = PRESETS['models']
LOG_DIR = Path(os.environ.get('OPEN_LLM_LOG_DIR', '/fd3/metascience_runs/logs'))


def hf_home() -> str:
    return os.environ.get('HF_HOME') or PRESETS['hf_home']


def preset(name: str) -> dict:
    if name not in MODELS:
        sys.exit(f'unknown model {name}; known: {", ".join(MODELS)}')
    return {**PRESETS['defaults'], **MODELS[name], 'name': name}


def names(spec: str) -> list[str]:
    groups = {g for m in MODELS.values() for g in [m.get('group')]}
    out = []
    for s in spec.split(','):
        out += [n for n, m in MODELS.items() if m.get('group') == s] if s in groups else [preset(s)['name']]
    return out


def on_disk(m: dict) -> bool:
    d = Path(hf_home()) / 'hub' / ('models--' + m['repo'].replace('/', '--'))
    return (d / 'snapshots' / m['revision'] / 'config.json').exists() and not any((d / 'blobs').glob('*.incomplete'))


def cmd_list(a) -> None:
    print(f'HF_HOME={hf_home()}')
    for n in names(a.group) if a.group else MODELS:
        m = preset(n)
        print(f"{n:18s} {m['group']:5s} {m['repo']:30s} {m['size_b']:>4}B {m['gpus']} GPU  ctx {m['max_model_len']}  "
              f"out {m['max_tokens']:>5}  {m['revision'][:8]}  {'on disk' if on_disk(m) else 'NOT ON DISK'}")


def cmd_download(a) -> None:
    os.environ['HF_HOME'] = hf_home()
    os.environ.setdefault('HF_XET_HIGH_PERFORMANCE', '1')  # about 4x faster here (14 -> 60 MB/s, December 19, 2026)
    from huggingface_hub import snapshot_download
    for n in (list(MODELS) if a.names == ['all'] else a.names):
        m = preset(n)
        print(f'== {n}: {m["repo"]}@{m["revision"][:8]} -> {hf_home()}', flush=True)
        snapshot_download(m['repo'], revision=m['revision'],
                          allow_patterns=['*.json', '*.safetensors', '*.txt', '*.model', '*.jinja', '*.py', '*.tiktoken'],
                          ignore_patterns=['original/*', 'metal/*', '*.gguf', 'consolidated*'])
        print(f'== {n}: done', flush=True)


def serve_command(m: dict, gpus: str | None, port: int, extra: list[str]) -> tuple[list[str], dict]:
    gpus = gpus or ','.join(str(i) for i in range(m['gpus']))
    tp = len(gpus.split(','))
    env = {**os.environ, 'HF_HOME': hf_home(), 'HF_HUB_OFFLINE': '1', 'CUDA_VISIBLE_DEVICES': gpus}
    # siletzia (December 19, 2026): NCCL hangs at its first collective unless InfiniBand is off (a broken verbs library
    # is probed), and GPUs 0 and 1 (same PCIe switch) hang with peer-to-peer on; shared memory works for every pair.
    # vLLM's custom all-reduce uses peer-to-peer too, so it is off. Set the variables in the shell to override.
    env.setdefault('NCCL_IB_DISABLE', '1')
    env.setdefault('NCCL_P2P_DISABLE', '1')
    cmd = ['vllm', 'serve', m['repo'], '--revision', m['revision'], '--host', '127.0.0.1', '--port', str(port),
           '--tensor-parallel-size', str(tp), '--max-model-len', str(m['max_model_len']),
           '--gpu-memory-utilization', str(m['gpu_util']), '--generation-config', 'vllm']
    if tp > 1:
        cmd += ['--disable-custom-all-reduce']
    if m.get('reasoning_parser'):
        cmd += ['--reasoning-parser', m['reasoning_parser']]
    return cmd + m.get('extra_args', []) + extra, env


def coder_env(m: dict, port: int) -> dict:
    return {'OPEN_LLM_BASE_URL': f'http://127.0.0.1:{port}/v1', 'OPEN_LLM_MODEL': m['repo'], 'OPEN_LLM_REVISION': m['revision'],
            'OPEN_LLM_CHAT_TEMPLATE_KWARGS': json.dumps(m.get('chat_template_kwargs') or {}),
            'OPEN_LLM_REASONING_EFFORT': m.get('reasoning_effort') or '',
            'OPEN_LLM_FLAGS': f"--max-chars {m['max_chars']} --max-tokens {m['max_tokens']}"}


def cmd_serve(a) -> None:
    cmd, env = serve_command(preset(a.name), a.gpus, a.port, a.extra)
    print(f"CUDA_VISIBLE_DEVICES={env['CUDA_VISIBLE_DEVICES']}", ' '.join(shlex.quote(c) for c in cmd), flush=True)
    os.execvpe(cmd[0], cmd, env)


def cmd_env(a) -> None:
    for k, v in coder_env(preset(a.name), a.port).items():
        print(f'export {k}={shlex.quote(v)}')


def ready(port: int) -> bool:
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/v1/models', timeout=5):
            return True
    except Exception:
        return False


def cmd_sweep(a) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if ready(a.port):
        sys.exit(f'port {a.port} already serves a model: pick another --port')
    todo = names(a.models)
    missing = [n for n in todo if not on_disk(preset(n))]
    if missing:
        sys.exit(f'not on disk at the pinned revision: {missing}')
    for n in todo:
        m = preset(n)
        if len(a.gpus.split(',')) != m['gpus']:
            print(f'== {n}: needs {m["gpus"]} GPU(s), --gpus {a.gpus} has {len(a.gpus.split(","))}; skipped', flush=True)
            continue
        tag = f'{a.tag_prefix}-{n}'
        stamp = time.strftime('%Y%m%dT%H%M%S')
        cmd, env = serve_command(m, a.gpus, a.port, [])
        slog = LOG_DIR / f'serve_{n}_{stamp}.log'
        print(f'== {n}: serving on GPU {a.gpus}, port {a.port} (log {slog})', flush=True)
        with open(slog, 'w') as f:
            srv = subprocess.Popen(cmd, env=env, stdout=f, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            t0 = time.time()
            while not ready(a.port):
                if srv.poll() is not None:
                    raise RuntimeError(f'server exited with {srv.returncode}; see {slog}')
                if time.time() - t0 > a.start_timeout:
                    raise RuntimeError(f'not ready after {a.start_timeout} s; see {slog}')
                time.sleep(10)
            print(f'== {n}: ready after {time.time() - t0:.0f} s; coding under tag {tag}', flush=True)
            cenv = {**os.environ, **coder_env(m, a.port)}
            ccmd = [sys.executable, str(ROOT / 'tools' / 'code_papers_open.py'), 'run', '--tag', tag,
                    *shlex.split(cenv['OPEN_LLM_FLAGS']), *a.coder]
            clog = LOG_DIR / f'code_{tag}_{stamp}.log'
            with open(clog, 'w') as f:
                rc = subprocess.run(ccmd, env=cenv, stdout=f, stderr=subprocess.STDOUT).returncode
            tail = clog.read_text().strip().splitlines()[-1:] or ['']
            print(f'== {n}: coder exit {rc}; {tail[0]} (log {clog})', flush=True)
        except Exception as e:  # keep going with the next model
            print(f'== {n}: FAILED: {e}', flush=True)
        finally:
            os.killpg(srv.pid, signal.SIGTERM)
            try:
                srv.wait(120)
            except subprocess.TimeoutExpired:
                os.killpg(srv.pid, signal.SIGKILL); srv.wait()
            time.sleep(15)  # let the GPU memory go before the next model


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('list').add_argument('--group')
    sub.add_parser('download').add_argument('names', nargs='+')
    s = sub.add_parser('serve'); s.add_argument('name'); s.add_argument('--gpus'); s.add_argument('--port', type=int, default=8000)
    e = sub.add_parser('env'); e.add_argument('name'); e.add_argument('--port', type=int, default=8000)
    w = sub.add_parser('sweep'); w.add_argument('models'); w.add_argument('--gpus', required=True)
    w.add_argument('--port', type=int, default=8000); w.add_argument('--tag-prefix', required=True)
    w.add_argument('--start-timeout', type=int, default=1800)
    argv = sys.argv[1:]
    extra = argv[argv.index('--') + 1:] if '--' in argv else []  # after --: vllm flags (serve) or coder flags (sweep)
    a = ap.parse_args(argv[:len(argv) - len(extra) - (1 if '--' in argv else 0)])
    a.extra = a.coder = extra
    {'list': cmd_list, 'download': cmd_download, 'serve': cmd_serve, 'env': cmd_env, 'sweep': cmd_sweep}[a.cmd](a)


if __name__ == '__main__':
    main()
