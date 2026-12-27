"""Simulate a synchronized folder on one disk. No live cloud, GPM or settings."""
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

import archive_engine as archive
import cloud_sync as cloud
from gpm_api import Discovery, Profile
import profile_bundle as bundles
import rar_bundle


def ignore(done, total):
    pass


def running():
    return False


class SimulatedFolder(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='Đồng bộ thử ')))
        self.shared = self.base / 'Thư mục chung'
        self.shared.mkdir()
        self.out = self.base / 'Kết quả'
        self.out.mkdir()


class MailboxTests(SimulatedFolder):
    def setUp(self):
        super().setUp()
        self.a, self.b, self.c = [cloud.Mailbox(self.shared, alias, X25519PrivateKey.generate())
                                  for alias in ('Máy A', 'Máy B', 'Máy C')]
        for box in (self.a, self.b, self.c):
            self.addCleanup(box.leave)
            box.announce()
        self.peer = self.a.scan()[0][0]
        self.source = self.base / 'Dữ liệu mẫu.rar'
        self.source.write_bytes(b'sample data' * 128)

    def send(self):
        self.a.send(self.source, self.peer, ignore, running)
        return self.b.scan()[1][0]

    def test_heartbeat_expiration_and_disconnect(self):
        self.assertEqual([p.alias for p in self.a.scan()[0]], ['Máy B', 'Máy C'])
        self.assertEqual(self.peer.fingerprint, self.b.fingerprint)
        with patch.object(cloud.time, 'time', return_value=self.peer.seen + cloud._TTL + 5):
            self.assertEqual(self.a.scan()[0], [])
            with self.assertRaises(ValueError):
                self.a.send(self.source, self.peer, ignore, running)
            self.b.announce()
            self.assertEqual([p.key for p in self.a.scan()[0]], [self.b.key])
            self.b.leave()
            self.assertFalse(self.b.presence.exists())
            self.assertEqual(self.a.scan()[0], [])
            with self.assertRaises(archive.Cancelled):
                self.b.announce()

    def test_three_machines_multiple_chunks_and_existing_destination(self):
        source = b'example.' * (cloud._CHUNK // 4) + b'tail'
        self.source.write_bytes(source)
        sent, received = [], []
        self.a.send(self.source, self.peer, lambda n, size: sent.append((n, size)), running)
        self.assertEqual([n for n, _ in sent], [cloud._CHUNK, 2 * cloud._CHUNK, len(source)])
        self.assertFalse(any(self.shared.rglob(self.source.name)))
        self.assertEqual(self.a.scan()[1], [])
        self.assertEqual(self.c.scan()[1], [])
        parcel, = self.b.scan()[1]
        self.assertEqual((parcel.sender, parcel.fingerprint), (self.a.alias, self.a.fingerprint))
        self.assertEqual((parcel.name, parcel.size), (self.source.name, len(source)))
        with self.assertRaises((OSError, ValueError)):
            self.c.receive(parcel, self.out, ignore, running)
        self.assertEqual(list(self.out.iterdir()), [])
        existing = self.out / self.source.name
        existing.write_bytes(b'keep this file')
        self.a.leave()  # The recipient can retrieve a synchronized parcel later.
        saved = self.b.receive(parcel, self.out, lambda n, size: received.append((n, size)), running)
        self.assertEqual(saved.name, 'Dữ liệu mẫu (2).rar')
        self.assertEqual(existing.read_bytes(), b'keep this file')
        self.assertEqual(saved.read_bytes(), source)
        self.assertEqual(sent, received)
        self.assertEqual(self.source.read_bytes(), source)

    def test_cancel_both_directions_and_cleanup(self):
        with patch.object(cloud, '_CHUNK', 256):
            events = []
            report = lambda n, size: events.append(n)
            with self.assertRaises(archive.Cancelled):
                self.a.send(self.source, self.peer, report, lambda: bool(events))
            self.assertEqual(events, [256])
            self.assertFalse(any(p.suffix != '.json' for p in self.a.room.iterdir()))
            parcel = self.send()
            events.clear()
            with self.assertRaises(archive.Cancelled):
                self.b.receive(parcel, self.out, report, lambda: bool(events))
            self.assertEqual(events, [256])
            self.assertEqual(list(self.out.iterdir()), [])
            self.assertEqual(self.b.scan()[1], [parcel])
            saved = self.b.receive(parcel, self.out, ignore, running)
            self.assertEqual(saved.read_bytes(), self.source.read_bytes())

    def test_incomplete_and_damaged_file_never_published(self):
        parcel = self.send()
        data, = self.b.room.glob('*.gpmdata')
        original = data.read_bytes()
        data.write_bytes(original[:-1])  # Sync client has not finished the data file yet.
        self.assertEqual(self.b.scan()[1], [])
        with self.assertRaises(ValueError):
            self.b.receive(parcel, self.out, ignore, running)
        data.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        with self.assertRaises(ValueError):
            self.b.receive(parcel, self.out, ignore, running)
        self.assertEqual(list(self.out.iterdir()), [])
        data.write_bytes(original)
        self.assertEqual(self.b.scan()[1], [parcel])
        self.assertEqual(self.b.receive(parcel, self.out, ignore, running).read_bytes(), self.source.read_bytes())

    def test_stale_selection(self):
        self.b.alias = 'Đã đổi tên'
        self.b.announce()
        with self.assertRaises(ValueError):
            self.a.send(self.source, self.peer, ignore, running)
        self.assertEqual(self.b.scan()[1], [])
        self.peer = next(p for p in self.a.scan()[0] if p.key == self.b.key)
        parcel = self.send()
        with self.assertRaises(ValueError):
            self.b.receive(replace(parcel, name='Khác.zip'), self.out, ignore, running)
        self.assertEqual(list(self.out.iterdir()), [])


@unittest.skipUnless(os.name == 'nt', 'Local device key storage uses Windows DPAPI')
class ControllerTests(SimulatedFolder):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.gpm = self.base / 'GPM'
        self.gpm.mkdir()

    def controller(self, alias, *, start=False):
        local = self.base / alias
        local.mkdir(exist_ok=True)
        prefs = QSettings(str(local / 'settings.ini'), QSettings.IniFormat)
        obj = cloud.CloudController(None, prefs, start=start, key_path=local / 'device.dpapi')
        self.addCleanup(obj.shutdown)
        obj.gpm_root = self.gpm
        if not start:
            obj.configure(self.shared, alias)
        self.wait(obj)
        return obj

    def wait(self, controller):
        deadline = time.monotonic() + 5
        while controller._scanning and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertFalse(controller._scanning, 'Timed out waiting for cloud folder')
        self.assertEqual(controller.error, '')

    def test_configure_persistence_and_disconnect(self):
        a = self.controller('Máy A')
        b = self.controller('Máy B')
        self.assertEqual([p.fingerprint for p in b.peers], [a.fingerprint])
        self.assertNotEqual(a.fingerprint, b.fingerprint)
        self.assertTrue(a.key_path.is_file())
        self.assertFalse(any(self.shared.rglob('*.dpapi')))
        a.prefs.sync()
        a.shutdown()
        b.refresh()
        self.wait(b)
        self.assertEqual(b.peers, [])
        again = self.controller('Máy A', start=True)
        self.assertTrue(again.enabled)
        self.assertEqual(again.fingerprint, a.fingerprint)
        self.assertEqual([p.fingerprint for p in again.peers], [b.fingerprint])
        again.disconnect_folder()
        again.prefs.sync()
        self.assertFalse(self.controller('Máy A', start=True).enabled)
        b.refresh()
        self.wait(b)
        self.assertEqual(b.peers, [])

    def test_reserved_folders_and_profile_bundle(self):
        a, b = self.controller('Máy A'), self.controller('Máy B')
        a.refresh()
        self.wait(a)
        peer, = a.peers
        for unsafe in (self.gpm, self.base, a.key_path.parent):
            with self.assertRaises(ValueError):
                a.configure(unsafe, a.alias)
        for folder in (self.gpm, self.shared):
            with self.assertRaises(ValueError):
                a.send(folder / 'demo.zip', peer, ignore, running)
        profiles = [Profile(str(i), f'Thử {i}', f'folder{i}', 'Chrome', '123', 'Nhóm A') for i in range(3)]
        for item in profiles:
            folder = self.gpm / item.folder
            folder.mkdir()
            (folder / 'Bookmarks').write_text(item.name, encoding='utf-8')
        state = Discovery(12345, self.gpm, profiles)
        with patch('transfer.busy_folders', return_value=set()):
            kind = 'rar' if rar_bundle.can_create() else 'zip'
            package = bundles.pack(profiles, state, self.base / 'Gửi', kind, ignore, running)
        a.send(package, peer, ignore, running)
        b.refresh()
        self.wait(b)
        parcel, = b.inbox
        for folder in (self.gpm / 'Không ghi', self.shared / 'Không ghi'):
            with self.assertRaises(ValueError):
                b.receive(parcel, folder, ignore, running)
            self.assertFalse(folder.exists())
        received = b.receive(parcel, self.out, ignore, running)
        self.assertEqual(received.read_bytes(), package.read_bytes())
        metadata = bundles.inspect_file(received)
        self.assertEqual([m['name'] for m in metadata], [p.name for p in profiles])
        with bundles.open_profiles(received, metadata, self.base / 'Tạm', ignore, running) as files:
            for (path, _), expected in zip(files, profiles, strict=True):
                folder = archive.extract(path, self.base / 'Giải nén', ignore, running)
                self.assertEqual((folder / 'Bookmarks').read_text(encoding='utf-8'), expected.name)

    def test_late_gpm_detection_disconnects_an_overlapping_folder(self):
        a = self.controller('Máy A')
        self.assertTrue(a.enabled)
        saved = a._box.presence
        a.set_gpm_root(self.shared / 'GPM')
        self.assertFalse(a.enabled)
        self.assertFalse(a.prefs.value('cloudEnabled', True, bool))
        self.assertFalse(saved.exists())
        self.assertIn('tách biệt', a.error)
        with self.assertRaises(ValueError):
            a.configure(self.shared, a.alias)

    def test_legacy_profile_with_extra_private_files_never_sent(self):
        a, b = self.controller('Máy A'), self.controller('Máy B')
        a.refresh()
        self.wait(a)
        (self.gpm / 'Local State').write_bytes(b'synthetic fixture')
        old = archive.pack(self.gpm, self.out, dict(name='Legacy'), ignore, running)
        with self.assertRaisesRegex(ValueError, 'nén lại'):
            a.send(old, a.peers[0], ignore, running)
        self.assertTrue(old.is_file())
        self.assertEqual(b._box.scan()[1], [])
        self.assertFalse(any(self.shared.rglob('*.gpmdata')))


if __name__ == '__main__':
    unittest.main()
