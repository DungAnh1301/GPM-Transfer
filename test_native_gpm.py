"""Exercise the native handoff without selecting, reading or transferring any user data."""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import QSettings
from PySide6.QtGui import QFontDatabase

import main
import native_gpm


class BridgeTests(unittest.TestCase):
    def test_self_test_never_requests_an_action(self):
        with patch('native_gpm.subprocess.run') as run:
            for code in (0, 10, 17):
                run.return_value.returncode = code
                self.assertEqual(native_gpm.bridge_self_test(), code == 17)
                self.assertEqual(run.call_args.args[0], [str(native_gpm.bridge_path())])
            run.side_effect = FileNotFoundError()
            self.assertFalse(native_gpm.bridge_self_test())

    def test_single_action_and_no_file_or_profile_parameters(self):
        for action in ('export', 'import'):
            with self.subTest(action=action), patch('native_gpm.subprocess.run') as run:
                run.return_value.returncode = 0
                text, error = native_gpm.request_dialog(action)
                self.assertFalse(error)
                self.assertIn('GPM', text)
                self.assertNotIn('Hoàn tất', text)
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0], [str(native_gpm.bridge_path()), action])
                self.assertGreater(run.call_args.kwargs['timeout'], 0)
                self.assertFalse(run.call_args.kwargs.get('shell'))

    def test_error_conditions_never_retry(self):
        with patch('native_gpm.subprocess.run') as run:
            for code in (10, 11, 12, 13, 14, 15, 16, 17, 255):
                with self.subTest(code=code):
                    run.reset_mock()
                    run.return_value.returncode = code
                    text, error = native_gpm.request_dialog('export')
                    self.assertEqual(error, code != 14)
                    self.assertTrue(text)
                    run.assert_called_once()
            for exc in (FileNotFoundError(), subprocess.TimeoutExpired('GpmBridge', 10)):
                run.reset_mock()
                run.side_effect = exc
                self.assertTrue(native_gpm.request_dialog('import')[1])
                run.assert_called_once()

    def test_invalid_actions_are_never_passed_to_the_helper(self):
        with patch('native_gpm.subprocess.run') as run:
            for value in ('', 'open', 'export extra', '--help', 'import.zip', None):
                with self.assertRaises(ValueError):
                    native_gpm.request_dialog(value)
            run.assert_not_called()


class NativeUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = main.create_app()
        for file in ('segoeui.ttf', 'seguisb.ttf', 'segoeuib.ttf'):
            QFontDatabase.addApplicationFont(str(Path(os.environ['WINDIR']) / 'Fonts' / file))

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.settings = QSettings(str(Path(tmp) / 'settings.ini'), QSettings.IniFormat)
        self.settings.setValue('autoUpdates', False)
        self.legacy = [self.enterContext(patch(name, side_effect=AssertionError(name))) for name in
                       ('main.discover', 'transfer.source_status', 'main.profile_bundle.pack',
                        'main.profile_bundle.preview_file', 'main.archive.extract', 'transfer.Restore')]
        self.request = self.enterContext(patch('native_gpm.request_dialog', return_value=('Thử nghiệm', False)))
        self.window = main.MainWindow(start=True, prefs=self.settings)
        self.addCleanup(self.window.close)
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        for forbidden in self.legacy:
            forbidden.assert_not_called()

    def wait(self):
        deadline = time.monotonic() + 5
        while self.window.worker and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertIsNone(self.window.worker)
        self.app.processEvents()

    def test_native_is_default_with_no_folder_or_api_dependency(self):
        w = self.window
        self.assertTrue(w.tabnative.isChecked())
        self.assertEqual(w.action(), 'native')
        w.connect_gpm()
        w.run_selected()
        for size in ((970, 650), (740, 430)):
            w.resize(*size)
            self.app.processEvents()
            for control in (w.native.export_btn, w.native.import_btn):
                self.assertTrue(control.isVisible() and control.isEnabled())
            for control in (w.path, w.go, w.pick, w.reload, w.format_box, w.package_bar):
                self.assertFalse(control.isVisible())
            if images := os.environ.get('GPM_TEST_IMAGES'):
                folder = Path(images)
                folder.mkdir(parents=True, exist_ok=True)
                self.assertTrue(w.grab().save(str(folder / f'native-{size[0]}x{size[1]}.png')))
        self.request.assert_not_called()

    def test_each_button_dispatches_only_once_and_returns_to_native(self):
        w = self.window
        for action, button in [('import', w.native.import_btn), ('export', w.native.export_btn)]:
            self.request.reset_mock()
            button.click()
            self.assertFalse(w.native.export_btn.isEnabled())
            self.assertFalse(w.native.import_btn.isEnabled())
            w.request_native(action)
            self.wait()
            self.request.assert_called_once_with(action)
            self.assertEqual(w.native.feedback.text(), 'Thử nghiệm')
            self.assertEqual(w.action(), 'native')
            self.assertTrue(w.native.export_btn.isEnabled() and w.native.import_btn.isEnabled())
            self.assertIsNone(w.last_package)
        w.tabunpack.click()
        self.assertEqual(w.action(), 'unpack')
        self.assertTrue(w.go.isVisible())
        w.tabnative.click()
        self.assertFalse(w.go.isVisible())

    def test_failed_handoff_and_native_drop_do_not_fall_back_to_old_format(self):
        w = self.window
        event = Mock()
        w.dragEnterEvent(event)
        w.dropEvent(event)
        self.assertEqual(event.ignore.call_count, 2)
        event.mimeData.assert_not_called()
        self.request.assert_not_called()
        self.request.return_value = ('Hãy kiểm tra GPM', True)
        w.native.import_btn.click()
        self.wait()
        self.request.assert_called_once_with('import')
        self.assertEqual(w.action(), 'native')
        self.assertEqual(w.native.feedback.text(), 'Hãy kiểm tra GPM')
        self.assertFalse(w.unpack.entries)


if __name__ == '__main__':
    unittest.main()
