"""Exercise the actual HTTP client and recovery journal against a synthetic GPM server."""
import json
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import gpm_api
import native_gpm


class GpmHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, **extra):
        body = json.dumps(dict(success=True, data=data, **extra)).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == '/api/v3/groups':
            self.reply([{'id': 1, 'name': 'All'}, {'id': 2, 'name': 'Công việc'},
                        {'id': 3, 'name': 'Cá nhân'}, {'id': 4, 'name': 'Xuất ZIP'}])
            return
        if url.path != '/api/v3/profiles':
            self.send_error(404)
            return
        params = parse_qs(url.query)
        group = int(params.get('group_id', ['1'])[0])
        page = int(params.get('page', ['1'])[0])
        # Simulate GPM's All filter and a server with a smaller page size than requested.
        size = min(2, int(params.get('per_page', ['50'])[0]))
        rows = [dict(id=pid, name=f'Profile {index}', profile_path=f'folder-{index}',
                     browser_type='Chrome', browser_version='142', group_id=gid)
                for index, (pid, gid) in enumerate(self.server.members.items())
                if group == 1 or group == gid]
        if group == 4 and rows and self.server.wrong_last_id:
            rows[-1]['id'] = self.server.wrong_last_id
        self.reply(rows[(page - 1) * size:page * size],
                   pagination=dict(page=page, page_size=size, total=len(rows),
                                   total_page=(len(rows) + size - 1) // size))

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        pid = self.path.removeprefix('/api/v3/profiles/update/')
        self.server.posts.append((pid, body))
        if (pid not in self.server.members or set(body) != {'group_id'}
                or type(body['group_id']) is not int or not self.server.journal.is_file()):
            self.send_error(400)
            return
        self.server.members[pid] = body['group_id']
        if self.server.drop_reply:
            # A write may have succeeded even though the client got no HTTP response.
            self.server.drop_reply = False
            self.close_connection = True
            return
        self.reply({})


class GroupRoundTripTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.journal = Path(temp) / 'pending.json'
        self.enterContext(patch.object(gpm_api, '_ports', side_effect=AssertionError('No auto-discovery')))
        self.server = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 0), GpmHandler))
        self.server.journal = self.journal
        self.server.posts = []
        self.server.drop_reply = False
        self.server.wrong_last_id = None
        self.original = {str(UUID(int=i)): gid for i, gid in enumerate((1, 2, 3, 2, 1), 1)}
        self.server.members = self.original.copy()
        thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.state = gpm_api.discover_profiles(self.server.server_port)
        self.selected = self.state.profiles[:3]

    def prepare(self):
        return native_gpm.prepare_export(self.state, self.selected, '4', self.journal)

    def test_move_and_restore_exact_ids_across_pages(self):
        self.assertEqual(self.state.groups['4'], 'Xuất ZIP')
        self.assertEqual(len(self.state.profiles), 5)
        prepared = self.prepare()
        ids = {p.id for p in self.selected}
        self.assertEqual({p.id for p in prepared.profiles if p.group_id == '4'}, ids)
        self.assertEqual(self.server.members, self.original | dict.fromkeys(ids, 4))
        self.assertCountEqual(self.server.posts, [(pid, {'group_id': 4}) for pid in ids])
        self.assertTrue(self.journal.is_file())

        self.server.posts.clear()
        restored = native_gpm.restore_export(prepared, self.journal)
        self.assertEqual(self.server.members, self.original)
        self.assertEqual(restored.profiles, self.state.profiles)
        self.assertCountEqual(self.server.posts, [(pid, {'group_id': self.original[pid]}) for pid in ids])
        self.assertFalse(self.journal.exists())

    def test_group_filled_since_listing_rejected_before_writes(self):
        self.server.members[self.state.profiles[-1].id] = 4
        with self.assertRaises(RuntimeError):
            self.prepare()
        self.assertEqual(self.server.posts, [])
        self.assertFalse(self.journal.exists())

    def test_stale_selection_rejected_before_writes(self):
        del self.server.members[self.selected[-1].id]
        with self.assertRaises(RuntimeError):
            self.prepare()
        self.assertEqual(self.server.posts, [])
        self.assertFalse(self.journal.exists())

    def test_group_filter_with_right_count_but_wrong_id_on_last_page(self):
        self.server.wrong_last_id = self.state.profiles[-1].id
        with self.assertRaises(RuntimeError):
            self.prepare()
        self.assertTrue(self.journal.is_file())
        self.assertNotIn(self.server.wrong_last_id, {pid for pid, _ in self.server.posts})

    def test_lost_response_requires_explicit_recovery_and_no_retry(self):
        self.server.drop_reply = True
        with self.assertRaises(RuntimeError):
            self.prepare()
        self.assertTrue(self.journal.is_file())
        self.assertEqual(len(self.server.posts), 1)
        pid, body = self.server.posts[0]
        self.assertIn(pid, {p.id for p in self.selected})
        self.assertEqual(body, {'group_id': 4})
        self.assertEqual(self.server.members, self.original | {pid: 4})

        # Resume with a fresh API snapshot, as after restarting the application.
        fresh = gpm_api.discover_profiles(self.server.server_port)
        native_gpm.restore_export(fresh, self.journal)
        self.assertEqual(self.server.members, self.original)
        self.assertEqual(self.server.posts[1:], [(pid, {'group_id': self.original[pid]})])
        self.assertFalse(self.journal.exists())


if __name__ == '__main__':
    unittest.main()
