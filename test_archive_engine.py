"""Only temporary, synthetic fixtures are used in these tests."""
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

import archive_engine as engine


META = dict(name='Ví dụ – 01', version='123', group='Nhóm A', browser='Demo')
MANIFEST = {'schema': 1, 'format': 'gpm-transfer', **META}


def continuing():
    return False


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = self.base / 'source'
        self.zips = self.base / 'archives'
        self.out = self.base / 'restored'
        self.src.mkdir()
        self.zips.mkdir()
        self.out.mkdir()
        self.example = self.src / 'Ví dụ 🌿.txt'
        self.example.write_bytes(b'content' * 400_000)
        (self.src / 'folder' / 'empty').mkdir(parents=True)
        (self.src / 'folder' / 'empty file').touch()
        self.progress = Mock()

    def pack(self, meta=META):
        return engine.pack(self.src, self.zips, meta, self.progress, continuing)

    def custom(self, *members, manifest=MANIFEST):
        path = self.base / 'test.zip'
        with zipfile.ZipFile(path, 'w') as zf:
            if manifest is not None:
                zf.writestr('gpm-transfer.json', json.dumps(manifest))
            for name in members:
                zf.writestr(name, b'fixture' if not str(name).endswith('/') else b'')
        return path

    def extract(self, path):
        return engine.extract(path, self.out, self.progress, continuing)

    def test_roundtrip_progress_and_collisions(self):
        path = self.pack()
        size = self.example.stat().st_size
        self.assertEqual(path.name, META['name'] + '.zip')
        self.assertEqual(engine.inspect_zip(path), META | dict(bytes=size, files=2))
        with zipfile.ZipFile(path) as zf:
            self.assertIsNone(zf.testzip())
            self.assertEqual(json.loads(zf.read('gpm-transfer.json')), MANIFEST)
        progress = [c.args for c in self.progress.call_args_list]
        self.assertEqual(progress, sorted(progress))
        self.assertEqual(progress[0], (0, size))
        self.assertEqual(progress[-1], (size, size))
        self.assertGreater(len(progress), 3)
        self.progress.reset_mock()
        folder = self.extract(path)
        self.assertEqual([c.args for c in self.progress.call_args_list], progress)
        self.assertEqual((folder / self.example.name).read_bytes(), self.example.read_bytes())
        self.assertTrue((folder / 'folder' / 'empty').is_dir())
        self.assertEqual((folder / 'folder' / 'empty file').read_bytes(), b'')
        self.example.write_bytes(b'changed')
        later = self.pack()
        self.assertEqual(later.name, META['name'] + ' (2).zip')
        newer = self.extract(later)
        self.assertEqual(newer.name, META['name'] + ' (2)')
        self.assertEqual((newer / self.example.name).read_bytes(), b'changed')
        self.assertEqual((folder / self.example.name).stat().st_size, size)
        self.assertEqual(engine.inspect_zip(path)['bytes'], size)

    def test_empty_folder(self):
        path = engine.pack(self.src / 'folder' / 'empty', self.zips, META, self.progress, continuing)
        self.assertEqual(engine.inspect_zip(path)['files'], 0)
        self.assertEqual(list(self.extract(path).iterdir()), [])

    def test_windows_stat_extension_does_not_look_like_a_modification(self):
        f = self.src / 'sample.cmd'
        f.write_bytes(b'fixture')
        self.assertEqual((self.extract(self.pack()) / f.name).read_bytes(), b'fixture')

    def test_invalid_output_names_sanitized(self):
        for name in ['CON', 'NUL.TXT', '../escape', 'x:y?<>', 'a' + chr(92) + 'dir', '...']:
            with self.subTest(name=name):
                path = self.pack(META | {'name': name})
                self.assertEqual(path.parent, self.zips)
                self.assertEqual(self.extract(path).parent, self.out)
                self.assertEqual(engine.inspect_zip(path)['name'], name)

    def test_cancel_pack_and_extract(self):
        flag = False

        def mark(done, total):
            nonlocal flag
            flag = done > 0

        with self.assertRaises(engine.Cancelled):
            engine.pack(self.src, self.zips, META, mark, lambda: flag)
        self.assertEqual(list(self.zips.iterdir()), [])
        flag = False
        path = self.pack()
        with self.assertRaises(engine.Cancelled):
            engine.extract(path, self.out, mark, lambda: flag)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertTrue(path.exists())

    def test_recursive_destination(self):
        with self.assertRaises(ValueError):
            engine.pack(self.src, self.src / 'archive', META, self.progress, continuing)
        self.assertFalse((self.src / 'archive').exists())

    def test_changed_source(self):
        def change(done, total):
            if not done:
                self.example.write_bytes(b'new content')

        with self.assertRaises(ValueError):
            engine.pack(self.src, self.zips, META, change, continuing)
        self.assertEqual(list(self.zips.iterdir()), [])

    @unittest.skipUnless(os.name == 'nt', 'Windows file sharing')
    def test_locked_source(self):
        with self.example.open('ab'), self.assertRaises(OSError):
            self.pack()
        self.assertEqual(list(self.zips.iterdir()), [])

    def test_reject_source_link(self):
        link = self.src / 'shortcut'
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(self.out), str(link))
        else:
            link.symlink_to(self.out, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.pack()
        self.assertEqual(list(self.zips.iterdir()), [])

    def test_unsafe_payload(self):
        for name in ['../escaped', 'data/../escaped', 'data/./abc', 'data/c:/escape',
                     'data/file:stream', 'data//file', 'data/AUX.txt', 'data/COM¹.txt',
                     'data/empty.', 'data/empty ', '/abs']:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.extract(self.custom(name))
        # zipfile on Windows normalizes backslashes on write. Simulate a foreign ZIP.
        path = self.custom('data/folder/file')
        path.write_bytes(path.read_bytes().replace(b'folder/file', b'folder' + bytes([92]) + b'file'))
        with self.assertRaises(ValueError):
            self.extract(path)
        for names in [('data/Text', 'data/text'), ('data/File', 'data/FILE/content')]:
            with self.subTest(names=names), self.assertRaises(ValueError):
                engine.inspect_zip(self.custom(*names))
        for attrs in [stat.S_IFLNK << 16, stat.S_IFIFO << 16, 0x400]:
            entry = zipfile.ZipInfo('data/entry')
            entry.external_attr = attrs
            with self.subTest(attrs=attrs), self.assertRaises(ValueError):
                engine.inspect_zip(self.custom(entry))
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertFalse((self.base / 'escaped').exists())

    def test_invalid_manifest(self):
        for manifest in [None, {}, 'bad', MANIFEST | {'schema': True}, MANIFEST | {'schema': 2},
                         MANIFEST | {'name': ' '}, MANIFEST | {'name': 'x' * 65536}]:
            with self.assertRaises(ValueError):
                engine.inspect_zip(self.custom('data/file', manifest=manifest))

    def test_low_space_and_crc_failure(self):
        path = self.custom('data/first', 'data/other')
        with patch.object(engine.shutil, 'disk_usage', return_value=Mock(free=3)), self.assertRaises(OSError):
            self.extract(path)
        self.assertEqual(list(self.out.iterdir()), [])
        path.write_bytes(path.read_bytes().replace(b'fixture', b'damaged'))
        with self.assertRaises(zipfile.BadZipFile):
            self.extract(path)
        self.assertEqual(list(self.out.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
