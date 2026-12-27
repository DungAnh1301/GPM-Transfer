"""Round-trip real WinRAR files under a temporary directory, never real profiles."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import archive_engine
import rar_bundle as rar


def progress(done, total):
    pass


def running():
    return False


# RAR 6.24 Store output for two short, synthetic payloads. These tests can
# run on a clean PC without any RAR executable, just like the receiving app.
SAMPLE = bytes.fromhex(
    '526172211a070100c1df5f5603010400'
    'e8e3f6871f02028a00048a0020b4747afa8000000f67706d2d62756e646c652e6a736f6e'
    '7b2274657374223a317d'
    '4d431bcf1a02028a00048a0020c6c784a68000000a3030303030312e7a6970'
    '30313233343536373839'
    '513055481a02028b00048b0020015d169a8000000a3030303030322e7a6970'
    '3031323334353637383961'
    '1d77565103050400'
)


class BundleTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix='Thử RAR ')
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.src = self.root / 'Đầu vào'
        self.src.mkdir()
        self.dest = self.root / 'Nhận dữ liệu'
        self.dest.mkdir()
        self.path = self.root / 'Hồ sơ đã nén.rar'

    def test_read_without_winrar(self):
        self.path.write_bytes(SAMPLE)
        with patch.object(rar, '_rar_exe', return_value=None):
            self.assertFalse(rar.can_create())
            with self.assertRaisesRegex(FileNotFoundError, 'WinRAR'):
                rar.create(self.src, self.root / 'new.rar', progress, running)
            self.assertEqual(rar.read_manifest(self.path), b'{"test":1}')
            rar.unpack(self.path, self.dest, 2, progress, running)
        self.assertEqual((self.dest / 'gpm-bundle.json').read_bytes(), b'{"test":1}')
        self.assertEqual((self.dest / '000001.zip').read_bytes(), b'0123456789')
        self.assertEqual((self.dest / '000002.zip').read_bytes(), b'0123456789a')

    def test_reject_incomplete_or_changed_metadata(self):
        for data in (b'', SAMPLE[:-1], SAMPLE + b'x', SAMPLE.replace(b'000001.zip', b'000009.zip'),
                     SAMPLE.replace(b'"test":1', b'"test":2')):
            with self.subTest(size=len(data)):
                self.path.write_bytes(data)
                with self.assertRaises(ValueError):
                    rar.read_manifest(self.path)

    def test_no_partial_files_after_crc_error_or_cancel(self):
        self.path.write_bytes(SAMPLE.replace(b'0123456789a', b'0123456789b'))
        with self.assertRaisesRegex(ValueError, 'CRC'):
            rar.unpack(self.path, self.dest, 2, progress, running)
        self.assertEqual(list(self.dest.iterdir()), [])
        self.path.write_bytes(SAMPLE)
        with self.assertRaises(archive_engine.Cancelled):
            rar.unpack(self.path, self.dest, 2, progress, lambda: (self.dest / '000001.zip').exists())
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_count_and_destination(self):
        self.path.write_bytes(SAMPLE)
        for count in (True, -1, 0, 1, 3, 1000000):
            with self.assertRaises(ValueError):
                rar.unpack(self.path, self.dest, count, progress, running)
        existing = self.dest / '000001.zip'
        existing.write_bytes(b'original')
        with self.assertRaises(ValueError):
            rar.unpack(self.path, self.dest, 2, progress, running)
        self.assertEqual(existing.read_bytes(), b'original')

    @unittest.skipUnless(rar.can_create(), 'WinRAR required to create a RAR')
    def test_create_100_real_zips_and_unpack(self):
        profile = self.root / 'Example'
        profile.mkdir()
        (profile / 'hello.txt').write_text('Xin chào', encoding='utf-8')
        manifest = json.dumps({'count': 100}).encode('utf-8')
        (self.src / 'gpm-bundle.json').write_bytes(manifest)
        for i in range(1, 101):
            archive_engine.pack(profile, self.src, {'name': f'{i:06d}'}, progress, running)
        events = []
        rar.create(self.src, self.path, lambda n, total: events.append((n, total)), running)
        self.assertEqual(events[0][0], 0)
        self.assertEqual(events[-1][0], events[-1][1])
        self.assertEqual(rar.read_manifest(self.path), manifest)
        unrar = rar._rar_exe().with_name('UnRAR.exe')
        if unrar.is_file():
            subprocess.run([unrar, 't', '-cfg-', '-inul', self.path], check=True, timeout=30,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        rar.unpack(self.path, self.dest, 100, progress, running)
        self.assertEqual(len(list(self.dest.iterdir())), 101)
        for f in self.src.iterdir():
            self.assertEqual(f.read_bytes(), (self.dest / f.name).read_bytes())

    @unittest.skipUnless(rar.can_create(), 'WinRAR required to create a RAR')
    def test_cancel_create_or_existing_output(self):
        (self.src / 'gpm-bundle.json').write_bytes(b'{}')
        (self.src / '000001.zip').write_bytes(b'zip')
        stop = False

        def cancel_before_publish(done, total):
            nonlocal stop
            stop = done == total

        with self.assertRaises(archive_engine.Cancelled):
            rar.create(self.src, self.path, cancel_before_publish, lambda: stop)
        self.assertFalse(self.path.exists())
        self.path.write_bytes(b'original')
        with self.assertRaises(FileExistsError):
            rar.create(self.src, self.path, progress, running)
        self.assertEqual(self.path.read_bytes(), b'original')


if __name__ == '__main__':
    unittest.main()
