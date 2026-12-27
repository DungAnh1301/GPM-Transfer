"""Offline tests for GPM API discovery. No test touches a working GPM profile."""

import json
import os
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import gpm_api as gpm


def profile(folder):
    return gpm.Profile('1', 'US-166-1', str(folder), 'Chrome', '142', 'Nhóm')


def page(*ids, number=1, total=None, pages=1):
    return {
        'success': True,
        'pagination': {'page': number, 'total': len(ids) if total is None else total,
                       'total_page': pages},
        'data': [{'id': str(i), 'name': f'Profile {i}', 'profile_path': f'id_{i}',
                  'browser_type': 'Chrome', 'browser_version': '142', 'group_id': 9,
                  'raw_proxy': 'unused', 'note': 'ignored'} for i in ids],
    }


class GpmTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'id_1').mkdir()

    def test_port_data(self):
        with patch.object(gpm, '_install_dirs', return_value=[self.root]):
            for content, expected in [('16548', [16548, 19995]), ('70000', [19995]),
                                      ('0', [19995]), ('http://fake', [19995]),
                                      ('localhost:5555', [19995]), ('1234\n', [1234, 19995])]:
                with self.subTest(content=content):
                    (self.root / 'api_port.dat').write_text(content, encoding='utf-8-sig')
                    self.assertEqual(list(gpm._ports()), expected)

    @patch.object(gpm, '_get')
    def test_discovery(self, get):
        get.side_effect = [gpm.GpmError('Unavailable'), page(1, number=1, total=2, pages=2),
                           {'data': [{'id': 9, 'name': 'Nhóm 9'}]},
                           page(2, number=2, total=2, pages=2)]
        messages = []
        with patch.object(gpm, '_ports', return_value=[111, 111, 222]), \
                patch.object(gpm, '_candidates', return_value=[self.root]):
            result = gpm.discover(progress=messages.append)
        self.assertEqual(result.port, 222)
        self.assertEqual(result.root, self.root)
        self.assertEqual(len(result.profiles), 2)
        self.assertIn('page=2&', get.call_args.args[1])
        self.assertTrue(any('2/2' in msg for msg in messages))
        self.assertEqual(asdict(result.profiles[0]), {
            'id': '1', 'name': 'Profile 1', 'folder': 'id_1', 'browser': 'Chrome',
            'version': '142', 'group': 'Nhóm 9'})

    @patch.object(gpm, '_get')
    def test_manual_port_and_root(self, get):
        get.side_effect = [page(1), gpm.GpmError('No group endpoint')]
        result = gpm.discover(13600, self.root)
        self.assertEqual(result.root, self.root)
        self.assertEqual(result.port, 13600)
        self.assertEqual(result.profiles[0].group, '9')

    @patch.object(gpm, '_get')
    def test_invalid_settings(self, get):
        for port in [-1, 0, True, 65536, '443']:
            with self.subTest(port=port), self.assertRaises(gpm.GpmError):
                gpm.discover(port)
        with self.assertRaises(gpm.GpmError):
            gpm.discover(13600, self.root / 'missing')
        get.assert_not_called()

    @patch.object(gpm, '_get')
    def test_incomplete_or_duplicate_page(self, get):
        for final in [page(1, number=2, total=2, pages=2),
                      page(number=2, total=2, pages=2), page(2, number=2, total=3, pages=3)]:
            get.side_effect = [page(1, total=2, pages=2), {'data': []}, final]
            with self.assertRaises(gpm.GpmError):
                gpm.discover(111, self.root)

    @patch('gpm_api.http.client.HTTPConnection')
    def test_connection_is_local_and_does_not_follow_redirects(self, http):
        response = http.return_value.getresponse.return_value.__enter__.return_value
        response.status = 302
        with self.assertRaises(gpm.GpmError):
            gpm.discover(6754, self.root)
        http.assert_called_once_with('127.0.0.1', 6754, timeout=5)
        self.assertEqual(http.return_value.request.call_count, 1)
        self.assertEqual(http.return_value.request.call_args.args[0], 'GET')
        response.read.assert_not_called()

    @patch('gpm_api.http.client.HTTPConnection')
    def test_invalid_response(self, http):
        response = http.return_value.getresponse.return_value.__enter__.return_value
        response.status = 200
        for content in [b'null', b'not JSON', b'{"success":true,"data":{}}',
                        json.dumps({'success': False, 'data': []}).encode()]:
            response.read.return_value = content
            with self.assertRaises(gpm.GpmError):
                gpm.discover(3456, self.root)

    def test_folder_safety(self):
        good = self.root / 'id_1'
        (self.root / 'regular_file').touch()
        for name in ['id_1', good]:
            self.assertEqual(gpm.folder_for(profile(name), self.root), good)
        self.assertIsNone(gpm.folder_for(profile(good), None))
        for name in ['', '.', '..', 'id_1/../id_1', 'missing', self.root, 'regular_file',
                     self.root.parent, '//host/share/id_1', 'id_1:ads', 'C:id_1',
                     's3://bucket/path', 'CON', 'id_1.', 'id_1 ']:
            with self.subTest(name=name):
                self.assertIsNone(gpm.folder_for(profile(name), self.root))

    def test_reparse_point(self):
        link = self.root / 'link'
        try:
            link.symlink_to(self.root / 'id_1', target_is_directory=True)
        except OSError:
            if os.name != 'nt':
                raise
            import _winapi
            _winapi.CreateJunction(str(self.root / 'id_1'), str(link))
        (self.root / 'id_1' / 'nested').mkdir()
        self.assertIsNone(gpm.folder_for(profile('link'), self.root))
        self.assertIsNone(gpm.folder_for(profile('link/nested'), self.root))

    def test_duplicate_storage_requires_selection(self):
        other = self.root / 'copy'
        (other / 'id_1').mkdir(parents=True)
        with patch.object(gpm, '_candidates', return_value=[self.root, other]), \
                patch.object(gpm, '_fixed_drives', return_value=[]):
            self.assertIsNone(gpm._find_root([profile('id_1')]))
            (self.root / 'profile_data.db').touch()
            self.assertEqual(gpm._find_root([profile('id_1')]), self.root)
            self.assertEqual(gpm._find_root([]), self.root)
            self.assertIsNone(gpm._find_root([profile('missing')]))

    def test_custom_name_for_absolute_path(self):
        with patch.object(gpm, '_fixed_drives', return_value=[]), \
                patch.object(Path, 'home', return_value=self.root):
            self.assertEqual(gpm._find_root([profile(self.root / 'id_1')]), self.root)

    def test_custom_storage_with_bounded_depth(self):
        with patch.object(gpm, '_fixed_drives', return_value=[self.root]), \
                patch.object(Path, 'home', return_value=self.root / 'home'):
            for path, folder, expected in [
                    (self.root / 'Khác', 'source_1', True),
                    (self.root / 'Workspace' / 'Bản lưu', 'source_2', True),
                    (self.root / 'foo' / 'bar' / 'baz', 'source_3', False)]:
                (path / folder).mkdir(parents=True)
                (path / 'profile_data.db').touch()
                self.assertEqual(gpm._find_root([profile(folder)]), path if expected else None)

    def test_primary_match_does_not_run_fallback_scan(self):
        with patch.object(gpm, '_candidates', return_value=[self.root]), \
                patch.object(gpm, '_child_dirs', side_effect=AssertionError('Unneeded scan')):
            self.assertEqual(gpm._find_root([profile('id_1')]), self.root)


if __name__ == '__main__':
    unittest.main()
