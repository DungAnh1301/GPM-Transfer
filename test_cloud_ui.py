"""Use only a simulated sync client, an offscreen Qt window and temporary paths."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QFileDialog, QDialog

from archive_engine import Cancelled
from cloud_ui import CloudDialog
from theme import STYLE


class FakeController(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.enabled = False
        self.folder = None
        self.alias = 'Máy chính'
        self.fingerprint = self.error = ''
        self.peers, self.inbox = [], []
        self.refresh = Mock()
        self.send, self.receive = Mock(return_value=None), Mock()

    def configure(self, folder, alias):
        self.enabled, self.folder, self.alias = True, folder, alias
        self.fingerprint = '0ABC 12DE 345F 6789'
        self.peers = [SimpleNamespace(alias='Máy nhận', key='abc', fingerprint='ABCD 1234 ABCD 1234', seen=1735640000)]
        self.inbox = [SimpleNamespace(name='Bản sao.rar', id='001', sender='Máy gửi',
                                      fingerprint='ABCD 1234 ABCD 1234', size=1500000, created=1735640000)]
        self.changed.emit()

    def disconnect_folder(self):
        self.enabled = False
        self.changed.emit()


class CloudDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle('Fusion')
        cls.app.setStyleSheet(STYLE)

    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.base / 'Bản sao.zip'
        self.controller = FakeController()
        self.dialog = CloudDialog(None, self.controller, self.source)
        self.dialog.resize(740, 480)
        self.dialog.show()
        self.addCleanup(self.close_dialog)
        self.app.processEvents()

    def wait(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(condition())

    def close_dialog(self):
        self.dialog.stop()
        self.wait(lambda: self.dialog.worker is None)
        self.dialog.close()

    def connect_folder(self):
        self.controller.configure(self.base / 'chung', 'Máy chính')

    def test_configure_and_disconnect(self):
        w = self.dialog
        w.toggle.click()
        self.assertFalse(self.controller.enabled)
        with patch.object(QFileDialog, 'getExistingDirectory', return_value=str(self.base / 'chung')):
            w.choose_folder.click()
        w.alias.setText('Máy kế toán')
        w.toggle.click()
        self.assertEqual(self.controller.alias, 'Máy kế toán')
        self.assertEqual(self.controller.folder, self.base / 'chung')
        self.assertIn(self.controller.fingerprint, w.fingerprint.text())
        w.refresh.click()
        self.controller.refresh.assert_called_once()
        w.toggle.click()
        self.assertFalse(self.controller.enabled)
        self.assertEqual(w.peers.rowCount(), 0)
        self.assertEqual(w.inbox.rowCount(), 0)
        self.assertTrue(w.choose_folder.isEnabled())

    def test_send_requires_explicit_selection_and_confirmed_identity(self):
        self.connect_folder()
        w, c = self.dialog, self.controller
        self.assertFalse(w.send.isEnabled())
        w.peers.selectRow(0)
        self.assertTrue(w.send.isEnabled())
        with patch.object(w, 'confirm', return_value=False):
            w.send.click()
        c.send.assert_not_called()

        def changed(*_):
            c.peers[0] = SimpleNamespace(alias='Máy nhận', key='def', fingerprint='CDEF 5678 CDEF 5678', seen=1735640030)
            c.changed.emit()
            return True

        with patch.object(w, 'confirm', changed):
            w.send.click()
        c.send.assert_not_called()
        self.assertFalse(w.send.isEnabled())
        w.peers.selectRow(0)
        c.changed.emit()
        with patch.object(w, 'confirm', return_value=True):
            w.send.click()
        self.wait(lambda: w.worker is None)
        self.assertEqual(c.send.call_args.args[:2], (self.source, c.peers[0]))
        self.assertFalse(w.send.isEnabled())
        self.assertIn('mã hóa', w.status.toolTip())

    def test_receive_stays_local_until_explicit_handoff(self):
        self.connect_folder()
        w, c = self.dialog, self.controller
        events = []
        w.received.connect(events.append)
        w.incoming.click()
        w.inbox.selectRow(0)
        self.assertFalse(w.receive.isEnabled())
        w.dest.setText(str(self.base))
        saved = self.base / 'Bản sao.rar'
        c.receive.return_value = saved
        w.receive.click()
        self.wait(lambda: w.worker is None)
        self.assertTrue(w.isVisible())
        self.assertEqual(events, [])
        self.assertEqual(c.receive.call_args.args[:2], (c.inbox[0], self.base))
        w.open_file.click()
        self.assertEqual(events, [str(saved)])
        self.assertEqual(w.result(), QDialog.Accepted)

    def test_cancellation_waits_for_worker_and_restores_controls(self):
        self.connect_folder()
        w, c = self.dialog, self.controller
        w.peers.selectRow(0)
        threads = []

        def slow(path, peer, tick, cancelled):
            threads.append(threading.get_ident())
            tick(5_000_000_000, 10_000_000_000)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if cancelled():
                    raise Cancelled()
                time.sleep(0.005)

        c.send.side_effect = slow
        with patch.object(w, 'confirm', return_value=True):
            w.send.click()
        self.wait(lambda: w.bar.value() == 500)
        self.assertNotEqual(threads[0], threading.get_ident())
        self.assertFalse(w.form.isEnabled())
        w.close()
        self.assertTrue(w.isVisible())
        self.wait(lambda: w.worker is None)
        self.assertIn('hủy', w.status.text())
        self.assertTrue(w.form.isEnabled())

    def test_error_does_not_offer_handoff(self):
        self.connect_folder()
        w = self.dialog
        w.incoming.click()
        w.inbox.selectRow(0)
        w.dest.setText(str(self.base))
        self.controller.receive.side_effect = ValueError('Gói chưa đủ dữ liệu.')
        w.receive.click()
        self.wait(lambda: w.worker is None)
        self.assertFalse(w.open_file.isVisible())
        self.assertIn('Gói chưa đủ', w.status.text())
        self.assertTrue(w.form.isEnabled())

    def test_sync_lost_and_recovered(self):
        self.connect_folder()
        w, c = self.dialog, self.controller
        w.peers.selectRow(0)
        c.error = 'Không có kết nối'
        c.changed.emit()
        self.assertFalse(w.send.isEnabled())
        self.assertEqual(w.status.text(), c.error)
        c.error = ''
        c.changed.emit()
        self.assertEqual(w.status.text(), '')
        self.assertTrue(w.send.isEnabled())


if __name__ == '__main__':
    unittest.main()
