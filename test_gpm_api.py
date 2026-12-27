"""Offline checks of discovery and group updates. No test contacts a running GPM."""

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


class ProfileListingTests(unittest.TestCase):
    def setUp(self):
        self.get = self.enterContext(patch.object(gpm, '_get'))
        self.ports = self.enterContext(patch.object(gpm, '_ports', return_value=[111, 111, 222]))
        for name in ('_find_root', '_directory', '_has_marker', 'folder_for', '_fixed_drives'):
            self.enterContext(patch.object(gpm, name, side_effect=AssertionError(name)))

    def test_lists_pages_and_groups_without_storage(self):
        self.get.side_effect = [gpm.GpmError('Unavailable'), page(1, total=2, pages=2),
                                {'data': [{'id': 9, 'name': 'Nhóm 9'}, {'id': 10, 'name': 'Trống'}]},
                                page(2, number=2, total=2, pages=2)]
        messages = []
        result = gpm.discover_profiles(report=messages.append)
        self.assertEqual(result.port, 222)
        self.assertIsNone(result.root)
        self.assertEqual(result.groups, {'9': 'Nhóm 9', '10': 'Trống'})
        self.assertEqual([(p.id, p.group, p.group_id) for p in result.profiles],
                         [('1', 'Nhóm 9', '9'), ('2', 'Nhóm 9', '9')])
        self.assertEqual([c.args[0] for c in self.get.call_args_list], [111, 222, 222, 222])
        self.assertEqual(sum(c.args[1] == 'groups' for c in self.get.call_args_list), 1)
        self.assertIn('2/2', messages[-1])

    def test_duplicate_group_ids_are_ambiguous(self):
        self.get.side_effect = [page(1), {'data': [{'id': 9, 'name': 'A'}, {'id': '9', 'name': 'B'}]}]
        state = gpm.discover_profiles(12345)
        self.assertEqual(state.groups, {})
        self.assertEqual(state.profiles[0].group_id, '9')

    def test_explicit_port_and_empty_list(self):
        self.get.side_effect = [page(), gpm.GpmError('Groups unavailable')]
        self.assertEqual(gpm.discover_profiles(13600), gpm.Discovery(13600, None, []))
        self.ports.assert_not_called()

    def test_invalid_port_or_unavailable_api(self):
        for port in (True, 0, 65536, '1234'):
            with self.subTest(port=port), self.assertRaises(gpm.GpmError):
                gpm.discover_profiles(port)
        self.get.assert_not_called()
        self.ports.assert_not_called()
        self.get.side_effect = gpm.GpmError('Unavailable')
        with self.assertRaisesRegex(gpm.GpmError, '111, 222'):
            gpm.discover_profiles()


class GroupSyncTests(unittest.TestCase):
    def setUp(self):
        self.http = self.enterContext(patch('gpm_api.http.client.HTTPConnection'))
        self.connection = self.http.return_value
        self.response = self.connection.getresponse.return_value.__enter__.return_value
        self.response.status = 200

    def test_group_filter_follows_every_page_without_reading_storage_or_groups(self):
        first = page('a', 'b', total=3, pages=2)
        last = page('c', total=3, pages=2, number=2)
        last['data'][0]['group_id'] = '9'
        self.response.read.side_effect = [json.dumps(p).encode() for p in (first, last, page(pages=0))]
        self.assertEqual(gpm.group_members(12345, '9'), {'a', 'b', 'c'})
        self.assertEqual(gpm.group_members(12345, '10'), set())
        calls = self.connection.request.call_args_list
        self.assertEqual([c.args for c in calls], [
            ('GET', f'/api/v3/profiles?group_id={gid}&page={number}&per_page=200&sort=0')
            for gid, number in [(9, 1), (9, 2), (10, 1)]])
        self.assertEqual(self.connection.close.call_count, 3)

    def test_group_filter_rejects_unreliable_membership(self):
        missing_group, wrong_group = page(2), page(2, number=2, total=2, pages=2)
        del missing_group['data'][0]['group_id']
        wrong_group['data'][0]['group_id'] = 1
        first = page(1, total=2, pages=2)
        for replies in ([missing_group], [first, wrong_group], [page('../bad')],
                        [first, page(1, number=2, total=2, pages=2)],
                        [first, page(2, number=2, total=2, pages=3)],
                        [page(1, total=2)], [page(1, total=0)], [page(total=False)],
                        [page(1, pages=2)], [dict(page(), pagination={})]):
            with self.subTest(replies=replies), self.assertRaises(gpm.GpmError):
                self.response.read.side_effect = [json.dumps(p).encode() for p in replies]
                gpm.group_members(12345, '9')

    def test_only_send_group_id_and_allow_restore_to_all(self):
        pid = '00000000-0000-4000-8000-000000000001'
        self.response.read.return_value = b'{"success": true, "data": {}}'
        for gid in ('9', '1'):
            self.http.reset_mock()
            self.assertIsNone(gpm.set_group(12345, pid, gid))
            self.http.assert_called_once_with('127.0.0.1', 12345, timeout=5)
            self.connection.request.assert_called_once()
            method, path, body, headers = self.connection.request.call_args.args
            self.assertEqual((method, path), ('POST', f'/api/v3/profiles/update/{pid}'))
            self.assertEqual(json.loads(body), {'group_id': int(gid)})
            self.assertEqual(headers['Content-Type'], 'application/json')
            self.response.read.assert_called_once_with(gpm._MAX_RESPONSE + 1)
            self.connection.close.assert_called_once_with()

    def test_invalid_inputs_never_reach_the_api(self):
        for port in (None, False, -1, 0, 65536, '12345'):
            with self.subTest(port=port), self.assertRaises(gpm.GpmError):
                gpm.group_members(port, '9')
            with self.subTest(port=port), self.assertRaises(gpm.GpmError):
                gpm.set_group(port, 'abc', '9')
        with self.assertRaises(gpm.GpmError):
            gpm.group_members(12345, '1')
        for gid in (None, True, 3, '', ' 9', '0', '09', '-1', '5&x', '9\n', '０', '2' * 100):
            with self.subTest(gid=gid), self.assertRaises(gpm.GpmError):
                gpm.group_members(12345, gid)
            with self.subTest(gid=gid), self.assertRaises(gpm.GpmError):
                gpm.set_group(12345, 'abc', gid)
        for pid in (None, True, 3, '', ' ', 'a\n', 'a?b', 'a/b', '%2f', '..', 'x' * 129):
            with self.subTest(pid=pid), self.assertRaises(gpm.GpmError):
                gpm.set_group(12345, pid, '9')
        self.http.assert_not_called()

    def test_bad_or_uncertain_update_never_retries_or_echoes_server_text(self):
        for status, result in ((302, b'{}'), (500, b'{}'), (200, b'null'), (200, b'bad json'),
                               (200, b'{"success": 1}'), (200, b'{"success": false, "message": "private"}'),
                               (200, b'x' * (gpm._MAX_RESPONSE + 1)), (200, TimeoutError('private'))):
            self.http.reset_mock()
            self.response.status = status
            self.response.read.side_effect = [result]
            with self.subTest(status=status), self.assertRaises(gpm.GpmError) as caught:
                gpm.set_group(12345, 'profile_01', '9')
            self.assertNotIn('private', str(caught.exception))
            self.connection.request.assert_called_once()
            self.connection.close.assert_called_once_with()
            if status != 200:
                self.response.read.assert_not_called()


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
        self.assertEqual(result.groups, {'9': 'Nhóm 9'})
        self.assertIn('page=2&', get.call_args.args[1])
        self.assertTrue(any('2/2' in msg for msg in messages))
        self.assertEqual(asdict(result.profiles[0]), {
            'id': '1', 'name': 'Profile 1', 'folder': 'id_1', 'browser': 'Chrome',
            'version': '142', 'group': 'Nhóm 9', 'group_id': '9'})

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
