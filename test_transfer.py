"""End-to-end local transfer checks with synthetic profiles and a mocked GPM API."""

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

import archive_engine as archive
import transfer
from gpm_api import Discovery, Profile


def progress(done, total):
    pass


def keep_going():
    return False


class TransferTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.source = self.base / 'Source'
        self.root = self.base / 'Destination'
        self.out = self.base / 'Backups'
        self.old = self.root / 'old'
        self.profile = Profile('42', 'US-166-1', 'opaque-directory', 'Chrome', '142.0.0.0', 'Ví dụ')
        self.folder = self.source / self.profile.folder
        for location in [self.folder / 'Default', self.old, self.out]:
            location.mkdir(parents=True)
        self.marker = self.root / 'profile_data.db'
        self.marker.write_bytes(b'fake db')
        (self.old / 'existing.txt').write_bytes(b'keep')
        self.example = Path('Default') / 'Bookmarks'
        (self.folder / self.example).write_bytes(b'synthetic profile content')
        self.source_state = Discovery(12345, self.source, [self.profile])
        self.state = Discovery(23456, self.root,
                               [Profile('1', 'Unrelated', 'old', 'Chrome', '142', 'A')])
        # Never contact a local application or enumerate actual processes in this suite.
        self.discovery = self.enterContext(patch.object(transfer, 'discover', return_value=self.state))
        self.busy = self.enterContext(patch.object(transfer, 'busy_folders', return_value=set()))
        self.http = self.enterContext(patch('transfer.http.client.HTTPConnection'))
        self.conn = self.http.return_value
        self.response = self.conn.getresponse.return_value.__enter__.return_value
        self.response.status = 200
        self.respond()

    def tearDown(self):
        self.assertEqual(self.marker.read_bytes(), b'fake db')
        self.assertEqual((self.old / 'existing.txt').read_bytes(), b'keep')
        self.assertEqual(list(self.old.iterdir()), [self.old / 'existing.txt'])
        self.assertEqual((self.folder / self.example).read_bytes(), b'synthetic profile content')
        self.assertEqual(list(self.root.glob('.gpm-transfer-*')), [])

    def respond(self, ref='new', pid='2', on_create=None):
        def read(*_args):
            request = json.loads(self.conn.request.call_args.args[2])
            if on_create:
                on_create()
            row = dict(id=pid, name=request['profile_name'], profile_path=str(ref))
            return json.dumps(dict(success=True, data=row)).encode()
        self.response.read.side_effect = read

    def pack(self):
        path = transfer.archive_profile(self.profile, self.source_state, self.out, progress, keep_going)
        return path, archive.inspect_zip(path)

    def test_pack_and_restore_to_absent_target(self):
        path, info = self.pack()
        self.assertEqual(info['name'], self.profile.name)
        self.assertEqual(path.parent, self.out)
        restore = transfer.Restore(self.state)
        target = restore.restore(path, info, progress, keep_going)
        self.assertEqual(target, self.root / 'new')
        self.assertEqual((target / self.example).read_bytes(), b'synthetic profile content')
        self.assertTrue(path.is_file())
        self.discovery.assert_called_once_with(port=self.state.port, root=self.root)
        self.assertEqual(self.http.call_args.args[:2], ('127.0.0.1', self.state.port))
        request = self.conn.request.call_args.args
        self.assertEqual(request[:2], ('POST', '/api/v3/profiles/create'))
        options = json.loads(request[2])
        self.assertEqual(options['profile_name'], self.profile.name)
        self.assertEqual(options['browser_core'], 'chromium')
        self.assertEqual(options['browser_version'], self.profile.version)
        self.assertEqual(options['group_name'], self.profile.group)
        self.conn.close.assert_called_once_with()

    def test_portable_user_files_only_including_legacy_import(self):
        allowed = {self.example, Path('Custom Dictionary.txt'), Path('Profile 2/Bookmarks'),
                   Path('bookmarkbackups/bookmarks-2026.jsonlz4'), Path('persdict.dat')}
        private = {Path('Default/Network/Cookies'), Path('Login Data'), Path('Local State'),
                   Path('Default/Local Storage/data'), Path('Default/Sessions/session_1'),
                   Path('Profile 2/Preferences'), Path('bookmarkbackups/other.dat')}
        for name in (allowed | private) - {self.example}:
            path = self.folder / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b'fixture')
        packed, info = self.pack()
        with zipfile.ZipFile(packed) as zf:
            files = {Path(x.filename).relative_to('data') for x in zf.infolist()
                     if not x.is_dir() and x.filename.startswith('data/')}
        self.assertEqual(files, allowed)
        self.assertEqual(info['files'], len(allowed))
        legacy = archive.pack(self.folder, self.out, info, progress, keep_going)
        restored = transfer.Restore(self.state).restore(legacy, archive.inspect_zip(legacy), progress, keep_going)
        self.assertEqual({p.relative_to(restored) for p in restored.rglob('*') if p.is_file()}, allowed)

    def test_empty_directory_created_by_api(self):
        path, info = self.pack()
        created = self.root / 'fresh'
        self.respond(ref=created, on_create=created.mkdir)
        target = transfer.Restore(self.state).restore(path, info, progress, keep_going)
        self.assertEqual(target, created)
        self.assertTrue((created / self.example).is_file())

    def test_source_check_skips_empty_filtered_and_zero_byte_data(self):
        other = Profile('43', 'Empty', 'other', 'Chrome', '142', 'A')
        folder = self.source / other.folder / 'Default'
        folder.mkdir(parents=True)
        state = Discovery(12345, self.source, [other, self.profile])
        for filename in (None, 'example.txt', 'Bookmarks'):
            with self.subTest(filename=filename):
                if filename:
                    (folder / filename).write_bytes(b'' if filename == 'Bookmarks' else b'ignored')
                with patch.object(archive, '_open_read', side_effect=AssertionError('unexpected read')):
                    status = transfer.source_status(state)
                self.assertEqual(status[other.id], (folder.parent, transfer.NO_FILES))
                self.assertEqual(status[self.profile.id], (self.folder, 'Sẵn sàng'))
                with self.assertRaisesRegex(ValueError, 'Empty'):
                    transfer.archive_profile(other, state, self.out, progress, keep_going)
                self.assertEqual(list(self.out.iterdir()), [])

    def test_preflight_errors_are_separate_from_empty_and_can_cancel(self):
        with patch.object(archive, 'scan_source', side_effect=PermissionError):
            status = transfer.source_status(self.source_state)
        self.assertEqual(status[self.profile.id], (self.folder, transfer.UNREADABLE))
        with self.assertRaises(archive.Cancelled):
            transfer.source_status(self.source_state, lambda: True)

    def test_restore_never_registers_an_empty_or_filtered_legacy_profile(self):
        folder = self.base / 'legacy'
        folder.mkdir()
        restore = transfer.Restore(self.state)
        for filename in (None, 'example.txt', 'Bookmarks'):
            with self.subTest(filename=filename):
                if filename:
                    (folder / filename).write_bytes(b'' if filename == 'Bookmarks' else b'ignored')
                path = archive.pack(folder, self.out, {'name': 'Empty', 'browser': 'Chrome'}, progress, keep_going)
                with self.assertRaisesRegex(ValueError, 'Empty'):
                    restore.restore(path, archive.inspect_zip(path), progress, keep_going)
                with self.assertRaisesRegex(ValueError, 'Empty'):
                    archive.extract(path, self.base / 'extract', progress, keep_going,
                                    include=transfer.portable_entry, save_info=True)
                self.assertFalse((self.base / 'extract').exists())
                self.http.assert_not_called()
                self.assertEqual(set(self.root.iterdir()), {self.old, self.marker})

    def test_failed_move_recreates_empty_api_directory(self):
        path, info = self.pack()
        created = self.root / 'new'
        self.respond(on_create=created.mkdir)
        original = Path.rename

        def deny_final_move(source, dest):
            if dest == created:
                raise PermissionError('synthetic move failure')
            return original(source, dest)

        with patch.object(Path, 'rename', new=deny_final_move), self.assertRaises(RuntimeError):
            transfer.Restore(self.state).restore(path, info, progress, keep_going)
        self.assertEqual(list(created.iterdir()), [])
        self.assertTrue(path.is_file())

    def test_invalid_gpm_ids_rejected_even_on_success(self):
        for pid in [False, True, '', '  ', None, {}, [1]]:
            with self.subTest(pid=pid), self.assertRaises(RuntimeError):
                self.respond(pid=pid)
                transfer._create(12345, 'Synthetic', {'browser': 'Chrome'})

    def test_collisions_with_existing_and_just_created_names(self):
        path, info = self.pack()
        self.state.profiles.extend([
            Profile('8', 'us-166-1', 'reserved1', 'Chrome', '', ''),
            Profile('9', 'US-166-1 (2)', 'reserved2', 'Chrome', '', ''),
        ])
        restore = transfer.Restore(self.state)
        for i in [3, 4]:
            self.respond(ref=f'target{i}', pid=str(i))
            target = restore.restore(path, info, progress, keep_going)
            request = json.loads(self.conn.request.call_args.args[2])
            self.assertEqual(request['profile_name'], f'US-166-1 ({i})')
            self.assertTrue((target / self.example).is_file())

    def test_busy_or_missing_sources_and_recursive_backup(self):
        for active in [self.folder, self.folder / 'Default']:
            self.busy.return_value = {active}
            status = transfer.source_status(self.source_state)
            self.assertEqual(status[self.profile.id], (self.folder, 'Đang mở'))
            with self.assertRaises(ValueError):
                self.pack()
        self.busy.return_value = set()
        for output in [self.source, self.folder / 'nested']:
            with self.assertRaises(ValueError):
                transfer.archive_profile(self.profile, self.source_state, output, progress, keep_going)
        missing = Profile('0', 'Missing', 'missing', 'Chrome', '142', 'A')
        with self.assertRaises(ValueError):
            transfer.archive_profile(missing, self.source_state, self.out, progress, keep_going)
        self.assertEqual(list(self.out.iterdir()), [])
        self.http.assert_not_called()

    def test_preexisting_and_reserved_paths_are_never_replaced(self):
        path, info = self.pack()
        (self.root / 'unlisted').mkdir()
        self.state.profiles.append(Profile('10', 'Not local', 'reserved', 'Chrome', '', ''))
        restore = transfer.Restore(self.state)
        for i, (ref, pid) in enumerate([('old', '2'), ('unlisted', '3'), ('reserved', '4'),
                                        ('unused', '1'), ('../outside', '5'), ('.', '6'),
                                        ('profile_data.db', '7'), ('parent/nested', '8')]):
            with self.subTest(case=i):
                self.respond(ref=ref, pid=pid)
                with self.assertRaises((ValueError, RuntimeError)):
                    restore.restore(path, info, progress, keep_going)
        self.assertEqual(list((self.root / 'unlisted').iterdir()), [])
        self.assertFalse((self.base / 'outside').exists())
        self.assertEqual(set(self.root.iterdir()), {self.old, self.marker, self.root / 'unlisted'})

    def test_nonempty_directory_created_by_api(self):
        path, info = self.pack()
        target = self.root / 'fresh'

        def create_data():
            target.mkdir()
            (target / 'already.txt').write_bytes(b'keep this')

        self.respond('fresh', on_create=create_data)
        with self.assertRaises(RuntimeError):
            transfer.Restore(self.state).restore(path, info, progress, keep_going)
        self.assertEqual((target / 'already.txt').read_bytes(), b'keep this')
        self.assertEqual(list(target.iterdir()), [target / 'already.txt'])
        self.assertTrue(path.is_file())

    def test_busy_new_target_is_left_alone(self):
        path, info = self.pack()
        target = self.root / 'fresh'
        self.respond('fresh', on_create=target.mkdir)
        self.busy.return_value = {target}
        with self.assertRaises(RuntimeError):
            transfer.Restore(self.state).restore(path, info, progress, keep_going)
        self.assertEqual(list(target.iterdir()), [])

    def test_import_cancelled_before_api_call(self):
        path, info = self.pack()
        with self.assertRaises(archive.Cancelled):
            transfer.Restore(self.state).restore(path, info, progress, lambda: True)
        self.http.assert_not_called()
        self.assertTrue(path.is_file())
        self.assertEqual(set(self.root.iterdir()), {self.old, self.marker})

    def test_cancelled_after_extraction_does_not_create_profile(self):
        path, info = self.pack()
        original = archive.extract
        extracted = False

        def extract_then_cancel(*args, **kwargs):
            nonlocal extracted
            folder = original(*args, **kwargs)
            extracted = True
            return folder

        with patch.object(archive, 'extract', side_effect=extract_then_cancel), \
                self.assertRaises(archive.Cancelled):
            transfer.Restore(self.state).restore(path, info, progress, lambda: extracted)
        self.assertTrue(extracted)
        self.http.assert_not_called()
        self.assertEqual(set(self.root.iterdir()), {self.old, self.marker})

    def test_unsupported_browser_or_version_not_posted(self):
        for metadata in [{'browser': 'unknown'}, {'browser': 'Chrome', 'version': 'x.y.z'}]:
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                transfer._create(12345, 'Synthetic', metadata)
        self.http.assert_not_called()

    def test_create_api_connection_failure_never_retried(self):
        path, info = self.pack()
        self.conn.getresponse.side_effect = TimeoutError('synthetic timeout')
        with self.assertRaises(RuntimeError):
            transfer.Restore(self.state).restore(path, info, progress, keep_going)
        self.conn.request.assert_called_once()
        self.conn.close.assert_called_once_with()
        self.assertTrue(path.is_file())

    def test_changed_zip_info_rejected_before_create(self):
        path, info = self.pack()
        with self.assertRaises(ValueError):
            transfer.Restore(self.state).restore(path, dict(info, name='Changed'), progress, keep_going)
        self.http.assert_not_called()

    def test_malformed_or_ambiguous_create_response(self):
        path, info = self.pack()
        restore = transfer.Restore(self.state)
        self.response.read.side_effect = None
        for status, body in [(302, b'{}'), (500, b'{}'), (200, b'not-json'), (200, b'null'),
                             (200, b'{"success":false}'), (200, b'{"success":true,"data":[]}'),
                             (200, b'{"success":true,"data":{}}'),
                             (200, b'{"success":true,"data":{"id":"3","name":"other","profile_path":"new"}}')]:
            with self.subTest(status=status, body=body):
                self.response.status = status
                self.response.read.return_value = body
                with self.assertRaises((ValueError, RuntimeError)):
                    restore.restore(path, info, progress, keep_going)
                self.assertEqual(set(self.root.iterdir()), {self.old, self.marker})
        self.assertTrue(path.is_file())

    def test_wrong_root_is_rejected(self):
        with self.assertRaises(ValueError):
            transfer.Restore(Discovery(12345, self.out, []))
        self.discovery.return_value = self.source_state
        with self.assertRaises(ValueError):
            transfer.Restore(self.state)
        self.http.assert_not_called()


class ProcessCheck(unittest.TestCase):
    def test_browser_command_formats(self):
        base = Path.cwd()
        chrome = Mock(info={'name': 'chrome.exe'})
        chrome.cmdline.return_value = ['chrome', f'--user-data-dir="{base / "with spaces"}"']
        firefox = Mock(info={'name': 'firefox.exe'})
        firefox.cmdline.return_value = ['firefox', '-profile', str(base / 'ff')]
        unrelated = Mock(info={'name': 'other.exe'})
        unrelated.cmdline.return_value = ['other', '--profile', str(base / 'excluded')]
        with patch.object(transfer.psutil, 'process_iter', return_value=[chrome, firefox, unrelated]):
            self.assertEqual(transfer.busy_folders(), {base / 'with spaces', base / 'ff'})


if __name__ == '__main__':
    unittest.main()
