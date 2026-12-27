"""Synthetic profile bundles only. Never connect to GPM or inspect real processes."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import archive_engine as archive
from gpm_api import Discovery, Profile
import profile_bundle as bundle
import rar_bundle
import transfer


def running():
    return False


def ignore(n, total):
    pass


class ProfileBundleTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='Gói thử ')))
        self.root = self.base / 'GPM'
        self.dest = self.base / 'Kết quả'
        self.stage = self.base / 'Tạm'
        self.dest.mkdir()
        self.stage.mkdir()
        self.state = Discovery(12345, self.root, [])
        self.enterContext(patch.object(transfer, 'busy_folders', return_value=set()))

    def make(self, count):
        rows = []
        for i in range(count):
            name = ('Giống nhau', 'Giống nhau', '000001', '000002', 'gpm-bundle.json')[i % 5]
            profile = Profile(str(i), name, f'dir{i}', 'Chrome', '123', 'Nhóm A')
            folder = self.root / profile.folder
            folder.mkdir(parents=True)
            (folder / 'Bookmarks').write_bytes(str(i).encode())
            rows.append(profile)
        self.state.profiles.extend(rows)
        return rows

    def round_trip(self, count, kind):
        rows = self.make(count)
        events = []
        report = lambda n, total: events.append(n / total)
        path = bundle.pack(rows, self.state, self.dest, kind, report, running)
        self.assertEqual(list(self.dest.iterdir()), [path])
        self.assertTrue(path.name.startswith(f'GPM-{count}-profiles-'))
        self.assertEqual(path.suffix, '.' + kind)
        self.assertEqual(events, sorted(events))
        self.assertEqual((events[0], events[-1]), (0, 1))
        events.clear()
        if kind == 'zip':
            with zipfile.ZipFile(path) as outer:
                self.assertEqual(len(outer.infolist()), count + 1)
                self.assertTrue(all(m.compress_type == zipfile.ZIP_STORED for m in outer.infolist()))
        else:
            with path.open('rb') as f:
                self.assertEqual(f.read(8), b'Rar!\x1a\x07\x01\x00')
        with patch.object(rar_bundle, '_rar_exe', return_value=None):
            metadata = bundle.inspect_file(path)
            self.assertEqual([m['name'] for m in metadata], [p.name for p in rows])
            with bundle.open_profiles(path, metadata, self.stage, report, running) as files:
                self.assertEqual(len(files), count)
                for i, (inner, meta) in enumerate(files):
                    self.assertEqual(inner.name, f'{i + 1:06d}.zip')
                    self.assertEqual(archive.inspect_zip(inner), meta)
                    with zipfile.ZipFile(inner) as profile:
                        self.assertEqual(profile.read('data/Bookmarks'), str(i).encode())
        self.assertEqual(events, sorted(events))
        self.assertEqual((events[0], events[-1]), (0, 1))
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_30_zip64_profiles_in_order(self):
        # Exercise Zip64 headers without creating multi-gigabyte test data.
        with patch.object(zipfile, 'ZIP64_LIMIT', 250):
            self.round_trip(30, 'zip')

    def test_disappearing_data_prevents_partial_zip_or_rar(self):
        rows = self.make(3)
        self.assertTrue(all(st == 'Sẵn sàng' for _, st in transfer.source_status(self.state).values()))
        (self.root / rows[-1].folder / 'Bookmarks').unlink()
        for kind in ('zip', 'rar'):
            with self.subTest(kind=kind), patch.object(rar_bundle, 'create') as create:
                with self.assertRaisesRegex(ValueError, rows[-1].name):
                    bundle.pack(rows, self.state, self.dest, kind, ignore, running)
                create.assert_not_called()
                self.assertEqual(list(self.dest.iterdir()), [])

    def test_legacy_preview_counts_only_importable_bytes_and_preserves_manifest(self):
        row = self.make(1)[0]
        folder = self.root / row.folder
        (folder / 'example.txt').write_bytes(b'ignored')
        for expected in (1, 0):
            path = archive.pack(folder, self.dest, {'name': row.name}, ignore, running)
            meta, sizes = bundle.preview_file(path, running)
            self.assertEqual(meta, [archive.inspect_zip(path)])
            self.assertEqual(sizes, [expected])
            self.assertGreater(meta[0]['bytes'], expected)
            (folder / 'Bookmarks').write_bytes(b'')

    @unittest.skipUnless(rar_bundle.can_create(), 'Creating RAR requires WinRAR')
    def test_100_rar_profiles_without_winrar_on_destination(self):
        self.round_trip(100, 'rar')

    def test_single_legacy_zip_needs_no_staging_directory(self):
        row = self.make(1)[0]
        path = transfer.archive_profile(row, self.state, self.dest, ignore, running)
        metadata = [archive.inspect_zip(path)]
        self.assertEqual(bundle.inspect_file(path), metadata)
        staging = self.base / 'unused'
        with bundle.open_profiles(path, metadata, staging, ignore, running) as files:
            self.assertEqual(files, [(path, metadata[0])])
            out = archive.extract(files[0][0], self.stage, ignore, running)
            self.assertEqual((out / 'Bookmarks').read_bytes(), b'0')
        self.assertFalse(staging.exists())

    def test_name_collision_and_failure_publish_nothing_partial(self):
        rows = self.make(2)
        with patch.object(bundle.time, 'strftime', return_value='20260101-000000'):
            first = bundle.pack(rows, self.state, self.dest, 'zip', ignore, running)
            original = first.read_bytes()
            second = bundle.pack(rows, self.state, self.dest, 'zip', ignore, running)
            self.assertEqual(second.name, first.stem + ' (2).zip')
            self.assertEqual(first.read_bytes(), original)
        with self.assertRaises(ValueError):
            bundle.pack(rows, self.state, self.root / 'nested', 'zip', ignore, running)
        self.assertFalse((self.root / 'nested').exists())
        with patch.object(rar_bundle, 'create', side_effect=OSError('disk full')), self.assertRaises(OSError):
            bundle.pack(rows, self.state, self.dest, 'rar', ignore, running)
        self.assertEqual(set(self.dest.iterdir()), {first, second})

    def test_cancel_pack_and_unpack_clean_staging(self):
        rows = self.make(3)
        flag = False

        def report(n, total):
            nonlocal flag
            flag = n > total / 3

        with self.assertRaises(archive.Cancelled):
            bundle.pack(rows, self.state, self.dest, 'zip', report, lambda: flag)
        self.assertEqual(list(self.dest.iterdir()), [])
        flag = False
        path = bundle.pack(rows, self.state, self.dest, 'zip', ignore, running)
        with self.assertRaises(archive.Cancelled):
            with bundle.open_profiles(path, bundle.inspect_file(path), self.stage, report, lambda: flag):
                self.fail('cancelled import')
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_invalid_index_manifest_or_late_payload_never_yields(self):
        path = bundle.pack(self.make(2), self.state, self.dest, 'zip', ignore, running)
        expected = bundle.inspect_file(path)
        with zipfile.ZipFile(path) as zf:
            original = {name: zf.read(name) for name in zf.namelist()}
        for cause in ('extra', 'renamed', 'schema', 'size', 'sha256', 'metadata', 'crc', 'expected'):
            data = original.copy()
            metadata = list(expected)
            manifest = json.loads(data['gpm-bundle.json'])
            last = manifest['profiles'][-1]
            if cause == 'extra':
                data['../outside'] = b'no'
            elif cause == 'renamed':
                data['../outside'] = data.pop('000002.zip')
            elif cause == 'schema':
                manifest['schema'] = True
            elif cause == 'size':
                last['size'] += 1
            elif cause == 'sha256':
                last['sha256'] = '0' * 64
            elif cause == 'metadata':
                last['group'] = 'khác'
                metadata[-1] = dict(metadata[-1], group='khác')
            elif cause == 'crc':
                # The outer hash and manifest match, but the inner CRC is wrong.
                inner = io.BytesIO()
                with zipfile.ZipFile(inner, 'w') as profile:
                    profile.writestr('gpm-transfer.json', json.dumps(dict(metadata[-1], format='gpm-transfer', schema=1)))
                    profile.writestr('data/Bookmarks', b'x')
                bad = inner.getvalue().replace(b'Bookmarksx', b'Bookmarksy')
                data['000002.zip'] = bad
                last.update(size=len(bad), sha256=hashlib.sha256(bad).hexdigest())
            else:
                metadata = metadata[:1]
            data['gpm-bundle.json'] = json.dumps(manifest).encode()
            with zipfile.ZipFile(path, 'w') as zf:
                for name, raw in data.items():
                    zf.writestr(name, raw)
            with self.subTest(cause=cause), self.assertRaises((ValueError, zipfile.BadZipFile)):
                with bundle.open_profiles(path, metadata, self.stage, ignore, running):
                    self.fail('invalid archive passed validation')
            self.assertEqual(list(self.stage.iterdir()), [])
            self.assertFalse((self.base / 'outside').exists())


if __name__ == '__main__':
    unittest.main()
