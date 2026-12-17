import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest

path = Path(__file__).resolve().parents[1] / 'packages/demo/walkthrough/local-voice.py'
spec = importlib.util.spec_from_file_location('local_voice', path)
voice = importlib.util.module_from_spec(spec)
spec.loader.exec_module(voice)


class LocalVoiceTests(unittest.TestCase):
    def test_platform_does_not_offer_mlx_on_intel_or_windows(self):
        self.assertEqual(voice.backend('darwin', 'arm64'), 'mlx')
        self.assertEqual(voice.backend('win32', 'AMD64'), 'torch')
        for host in [('win32','ARM64'), ('darwin','x86_64'), ('linux','x86_64')]:
            self.assertIsNone(voice.backend(*host))

    def test_partial_download_cannot_be_used_and_retry_preserves_good_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            files = {'config.json': hashlib.sha256(b'valid').hexdigest(),
                     'model.safetensors': hashlib.sha256(b'weights').hexdigest()}
            (root / 'config.json').write_bytes(b'valid')
            self.assertEqual(voice.missing(root, files), ['model.safetensors'])
            (root / 'model.safetensors').write_bytes(b'corrupt')
            self.assertEqual(voice.missing(root, files), ['model.safetensors'])
            (root / 'model.safetensors').write_bytes(b'weights')
            self.assertEqual(voice.missing(root, files), [])

    def test_low_disk_blocks_only_a_fresh_install(self):
        self.assertIn('space', voice.readiness('torch', 1, False))
        self.assertEqual(voice.readiness('torch', 1, True), 'installed')
        self.assertEqual(voice.readiness('mlx', 12 * 2**30, False), 'available')
        self.assertIn('unsupported', voice.readiness(None, 12 * 2**30, False))
