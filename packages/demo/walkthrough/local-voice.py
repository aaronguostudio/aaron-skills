"""Local voice environment discovery, isolated provisioning and offline Qwen worker."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import wave

HERE = Path(__file__).resolve().parent
MODELS = json.loads((HERE / 'qwen-models.json').read_text(encoding='utf8'))
for model in MODELS.values():
    model['files'] = {entry['path']: entry['sha256'] for entry in model['files']}
PACKAGES = {
    'mlx': ['mlx-audio==0.6.5', 'mlx==0.32.5', 'transformers==5.25.1'],
    'torch': ['qwen-tts==0.1.1', 'torch==2.10.0', 'torchaudio==2.10.0', 'huggingface-hub==0.36.2'],
}
STYLE = ('You are a helpful colleague explaining a software screen in a calm, natural American voice. '
         'Sound relaxed, friendly and matter-of-fact. Let your last word finish gently.')


def backend(system, machine):
    return {('darwin', 'arm64'): 'mlx', ('win32', 'amd64'): 'torch'}.get((system, machine.lower()))


def readiness(engine, free, installed):
    if not engine:
        return 'unsupported here (use Apple silicon or Windows x64)'
    if installed:
        return 'installed'
    minimum = 7 if engine == 'mlx' else 12
    return 'available' if free >= minimum * 2**30 else f'needs {minimum} GiB of free space for setup'


def missing(folder, files):
    bad = []
    for name, digest in files.items():
        path = folder / name
        if path.is_symlink() or not path.resolve().is_relative_to(folder.resolve()):
            raise ValueError('Use a private model folder without linked files')
        if not path.is_file():
            bad.append(name)
            continue
        with path.open('rb') as src:
            checksum = hashlib.sha256()
            for chunk in iter(lambda: src.read(1024 * 1024), b''):
                checksum.update(chunk)
            if checksum.hexdigest() != digest:
                bad.append(name)
    return bad


def download(folder, engine):
    from huggingface_hub import hf_hub_download
    spec = MODELS[engine]
    for name in missing(folder, spec['files']):
        print('Downloading and verifying', name, file=sys.stderr, flush=True)
        hf_hub_download(spec['repo'], name, revision=spec['revision'], local_dir=folder,
                        force_download=(folder / name).exists(), token=False)
        if missing(folder, {name: spec['files'][name]}):
            raise ValueError(f'Checksum mismatch for {name}. Retry setup.')


def run(*args):
    subprocess.run(args, stdout=sys.stderr, check=True)


def python_in(folder):
    return folder / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python3')


def python_for(root, requested=None):
    # Use a compatible installed Python first, including a non-default Windows launcher version.
    candidates = [[sys.executable], ['python3.12'], ['python3.11']]
    if os.name == 'nt':
        candidates.extend([['py', '-3.12'], ['py', '-3.11']])
    managed = root / 'python'
    if managed.exists():
        candidates.extend([str(p)] for p in managed.glob('*/python.exe' if os.name == 'nt' else '*/bin/python3.12'))
    if requested:
        candidates = [[requested]]
    for command in candidates:
        try:
            result = subprocess.run([*command, '-I', '-X', 'utf8', '-c',
                'import sys,platform;print(sys.executable,sys.version_info[:2] in [(3,11),(3,12)],platform.machine(),sep="|")'],
                capture_output=True, text=True, timeout=15, encoding='utf8')
            path, valid, arch = result.stdout.strip().split('|')
            if not result.returncode and valid == 'True' and arch.lower() == platform.machine().lower():
                return path
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    if requested:
        raise ValueError('Choose a native Python 3.11 or 3.12 executable for --python')
    # Bootstrap a private interpreter only after a local voice was selected.
    env = root / 'bootstrap'
    run(sys.executable, '-m', 'venv', env)
    run(python_in(env), '-m', 'pip', 'install', '--disable-pip-version-check', 'uv==0.11.16')
    uv = python_in(env).parent / ('uv.exe' if os.name == 'nt' else 'uv')
    os.environ['UV_PYTHON_INSTALL_DIR'] = str(root / 'python')
    run(uv, '--no-config', 'python', 'install', '--no-bin', '3.12')
    return subprocess.check_output([uv, '--no-config', 'python', 'find', '--managed-python', '3.12'],
                                   text=True, encoding='utf8').strip()


def load(engine, folder):
    os.environ.update(HF_HUB_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1',
                      TRANSFORMERS_OFFLINE='1', TOKENIZERS_PARALLELISM='false')
    if engine == 'mlx':
        import mlx.core as mx
        from mlx_audio.tts.utils import load_model
        mx.random.seed(163)
        return load_model(str(folder))
    if engine != 'torch':
        raise ValueError('Use Apple silicon or Windows x64 for Qwen')
    import torch
    from qwen_tts import Qwen3TTSModel
    torch.manual_seed(163)
    torch.set_num_threads(min(6, os.cpu_count() or 1))
    return Qwen3TTSModel.from_pretrained(str(folder), device_map='cpu', dtype=torch.float32,
                                        attn_implementation='sdpa', local_files_only=True)


def speech(engine, model, req):
    import numpy as np
    args = dict(speaker=req['voice'], language='English', instruct=STYLE, temperature=0.65)
    if engine == 'mlx':
        parts = list(model.generate_custom_voice(text=req['text'], max_tokens=2048, **args))
        samples = np.concatenate([np.asarray(p.audio).flatten() for p in parts])
        rate = parts[0].sample_rate
    else:
        audio, rate = model.generate_custom_voice(text=req['text'], max_new_tokens=2048, **args)
        samples = np.asarray(audio[0]).flatten()
    if not samples.size or not np.isfinite(samples).all() or np.max(np.abs(samples)) < 0.001:
        raise ValueError('Empty or invalid Qwen audio')
    result = io.BytesIO()
    with wave.open(result, 'wb') as f:
        f.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        f.writeframes((np.clip(samples, -1, 1) * 32767).astype('<i2').tobytes())
    return result.getvalue()


def main():
    action = sys.argv[1]
    root = Path(sys.argv[2]).resolve()
    engine = backend(sys.platform, platform.machine())
    folder = root / 'model'
    python = python_in(root / 'env')
    parent = next(p for p in (root, *root.parents) if p.exists())
    status = readiness(engine, shutil.disk_usage(parent).free, python.is_file() and (root / 'ready.json').is_file())
    if action == 'options':
        print(json.dumps(dict(engine=engine, state=status, machine=platform.machine(), system=sys.platform)))
    elif action == 'python':
        print(python_for(root, *sys.argv[3:]))
    elif action == 'install':
        if status not in ('available', 'installed'):
            raise ValueError(status)
        os.environ.update(HF_HUB_DISABLE_TELEMETRY='1', HF_HUB_DISABLE_IMPLICIT_TOKEN='1')
        if not python.is_file():
            run(python_for(root, *sys.argv[3:]), '-m', 'venv', root / 'env')
        if status == 'installed':
            check = subprocess.run([python, '-I', '-c', 'import mlx_audio, mlx.core, transformers' if engine == 'mlx'
                                    else 'import qwen_tts, torch, torchaudio'], capture_output=True)
            if check.returncode:
                status = 'repair'
        if status != 'installed':
            run(python, '-m', 'pip', 'install', '--disable-pip-version-check', *PACKAGES[engine])
        run(python, '-I', '-X', 'utf8', __file__, 'prepare', root)
    elif action in ('prepare', 'doctor'):
        if action == 'prepare':
            download(folder, engine)
        elif missing(folder, MODELS[engine]['files']):
            raise ValueError('Model verification failed. Run voice setup --provider qwen --replace')
        # Some libraries print errors for unused audio tools even on successful loads.
        # Keep install progress visible and forward loader diagnostics only on failure.
        print('Checking local Qwen model...', file=sys.stderr, flush=True)
        check = subprocess.run([sys.executable, '-I', '-X', 'utf8', __file__, 'load', root],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if check.returncode:
            sys.stderr.buffer.write(check.stdout)
            raise ValueError('Qwen could not load. Check dependencies and available memory.')
    elif action == 'load':
        load(engine, folder)
    elif action == 'speak':
        req = json.loads(sys.stdin.buffer.read())
        data = speech(engine, load(engine, folder), req)
        sys.__stdout__.buffer.write(data)
    else:
        raise ValueError('Unknown local voice command')


if __name__ == '__main__':
    try:
        if sys.argv[1] in ('speak', 'prepare', 'doctor'):
            with contextlib.redirect_stdout(sys.stderr):
                main()
        else:
            main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f'Local voice setup or inference failed: {exc}')
