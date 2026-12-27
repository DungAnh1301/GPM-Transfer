"""Exercise the update controls without network, local GPM or registry access."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QDialog

import main
import updater


class OfflineWindow(main.MainWindow):
    def connect_gpm(self):
        pass

    def confirm(self, *args):
        raise AssertionError('An automatic check must not prompt')


class UpdateStartupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = main.create_app()

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.prefs = QSettings(str(Path(folder) / 'prefs.ini'), QSettings.IniFormat)
        self.enterContext(patch.object(sys, 'frozen', True, create=True))
        self.install = self.enterContext(patch.object(updater, 'install'))
        self.fetch = self.enterContext(patch.object(updater, 'check_and_download', return_value=None))
        # Keep the worker under test control, including the moment it finishes.
        self.threads = self.enterContext(patch.object(main, 'Thread'))

    def open_window(self, start=True):
        window = OfflineWindow(start=start, prefs=self.prefs)
        self.addCleanup(window.close)
        self.app.processEvents()
        return window

    def toggle_auto(self, window):
        def accept(dialog):
            dialog.auto_update.toggle()
            return QDialog.Accepted

        with patch.object(main.Settings, 'exec', accept):
            window.configure()

    def finish(self, window):
        self.threads.call_args.kwargs['target']()
        window.poll_updates()
        self.assertFalse(window.update_timer.isActive())

    def test_once_per_launch_then_manual_only(self):
        window = self.open_window()
        self.assertFalse(window.update_manual)
        window.update_btn.click()  # No duplicate while the first check runs.
        self.finish(window)
        window.switch(1)
        window.switch(0)
        self.app.processEvents()
        self.fetch.assert_called_once()
        self.threads.assert_called_once()
        self.assertFalse(any(t.isActive() and not t.isSingleShot() for t in window.findChildren(QTimer)))
        window.update_btn.click()
        self.assertTrue(window.update_manual)
        self.finish(window)
        self.assertEqual(self.fetch.call_count, 2)

    def test_enabling_applies_on_next_launch(self):
        self.prefs.setValue('autoUpdates', False)
        window = self.open_window()
        self.toggle_auto(window)
        self.assertTrue(self.prefs.value('autoUpdates', False, bool))
        self.threads.assert_not_called()
        window.close()
        self.finish(self.open_window())
        self.fetch.assert_called_once()

    def test_startup_download_is_applied_on_close(self):
        release = updater.Release('9.0.0', 1, 'a' * 64)
        self.fetch.return_value = release
        window = self.open_window()
        self.finish(window)
        self.assertEqual(window.pending_update, release)
        self.install.assert_not_called()
        window.close()
        self.install.assert_called_once_with(release, False)

    def test_disable_during_check_allows_manual_and_ignores_late_result(self):
        window = self.open_window()
        cancelled = self.threads.call_args.kwargs['target']
        self.toggle_auto(window)
        self.assertFalse(self.prefs.value('autoUpdates', True, bool))
        window.update_btn.click()
        self.assertTrue(window.update_manual)
        self.fetch.return_value = updater.Release('9.0.0', 1, 'a' * 64)
        cancelled()
        self.fetch.return_value = None
        self.finish(window)
        self.assertIsNone(window.pending_update)
        window.close()
        self.install.assert_not_called()

    def test_source_and_packaged_self_test_never_check_automatically(self):
        self.open_window(start=False)
        with patch.object(sys, 'frozen', False):
            self.open_window()
        self.threads.assert_not_called()


if __name__ == '__main__':
    unittest.main()
