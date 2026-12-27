"""Exercise both tabs and the real worker threads entirely on temporary files."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM']='offscreen'
from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtTest import QTest
import archive_engine as archive
import profile_bundle
import rar_bundle
import transfer
from gpm_api import Discovery, Profile
from main import MainWindow, create_app


def example(root,n=30):
    rows=[]
    for i in range(n):
        name=f'US-{174-i//3}-{3-i%3}'
        row=Profile(str(i+1),name,f'Folder{i:03}-01012026','Chrome','142.0.7444.163','Nhóm A' if i%2==0 else 'Nhóm B')
        folder=root/row.folder
        (folder/'Default').mkdir(parents=True)
        (folder/'Default'/'Bookmarks').write_text(name+'  Thử nghiệm',encoding='utf-8')
        rows.append(row)
    return Discovery(13600,root,rows)


class UITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=create_app()
        from PySide6.QtGui import QFontDatabase
        for file in ('segoeui.ttf','segoeuisl.ttf','seguisb.ttf','segoeuib.ttf'):
            QFontDatabase.addApplicationFont(str(Path(os.environ['WINDIR'])/'Fonts'/file))

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name)
        self.state=example(self.base/'GPM')
        self.settings=QSettings(str(self.base/'prefs.ini'),QSettings.IniFormat)
        self.settings.setValue('out0',str(self.base/'ZIP'))
        self.settings.setValue('out1',str(self.base/'Outputs'))
        self.enterContext(patch('main.discover',return_value=self.state))
        self.enterContext(patch('main.discover_profiles',return_value=self.state))
        self.enterContext(patch('transfer.busy_folders',return_value=set()))
        self.restore = self.enterContext(patch('transfer.Restore'))
        self.win=MainWindow(False,self.settings)
        self.confirm = self.enterContext(patch.object(self.win, 'confirm', return_value=False))
        self.warn = self.enterContext(patch.object(self.win, 'warn'))
        self.addCleanup(self.win.close)
        self.win.show()
        self.win.tabpack.click()
        self.wait_idle()

    def wait_idle(self):
        until=time.monotonic()+20
        while self.win.worker and time.monotonic()<until:
            self.app.processEvents()
            time.sleep(0.005)  # Let the Python worker run between Qt event batches.
        self.assertIsNone(self.win.worker,'timeout')
        self.app.processEvents()
        self.warn.assert_not_called()

    def screenshot(self, name):
        if os.environ.get('GPM_TEST_IMAGES'):
            path=Path(os.environ['GPM_TEST_IMAGES'])
            path.mkdir(parents=True,exist_ok=True)
            initial = self.win.size()
            for suffix, size in (('', initial.toTuple()), ('-740x430', (740, 430)), ('-970x650', (970, 650))):
                self.win.resize(*size)
                self.win.update_ui()
                self.app.processEvents()
                self.assertTrue(self.win.grab().save(str(path / (name + suffix + '.png'))))
            self.win.resize(initial)
            self.win.update_ui()
            self.app.processEvents()

    def check_bundle(self, kind):
        w=self.win
        w.format_box.setCurrentIndex(w.format_box.findData(kind))
        self.assertEqual(w.format_box.currentData(), kind)
        self.assertEqual(len(w.pack.entries),30)
        table=w.pack
        rect=table.visualItemRect(table.item(0,1))
        QTest.mouseClick(table.viewport(),Qt.LeftButton,pos=rect.center())
        self.assertEqual(len(table.selected()),1)
        QTest.qWait(80)
        self.screenshot(kind+'-source')
        w.search.setText('US-173-')
        QTest.qWait(210)
        table.head_click(0)
        self.assertEqual(len(table.selected()),4)
        names = [entry.values[0] for entry in table.selected()]
        w.search.clear()
        QTest.qWait(210)
        self.assertTrue(w.go.isEnabled())
        w.go.click()
        self.wait_idle()
        packages = list((self.base/'ZIP').iterdir())
        self.assertEqual(len(packages), 1, w.report)
        package = packages[0]
        self.assertEqual(package.suffix, '.'+kind)
        self.assertEqual(w.last_package, package)
        self.assertEqual(w.progress.value(), 1000)
        self.assertEqual(len(w.pack.selected()),0)
        self.assertTrue(w.package_bar.isVisible())
        self.assertEqual(w.package_name.text(), package.name)
        self.screenshot(kind+'-ready')
        with patch('main.select_in_explorer', return_value=True) as reveal:
            w.reveal_btn.click()
            reveal.assert_called_once_with(package)
        with patch('main.QApplication.clipboard') as clipboard:
            cb = clipboard.return_value
            cb.mimeData.side_effect = lambda: cb.setMimeData.call_args.args[0]
            w.copy_btn.click()
            cb.setMimeData.assert_called_once()
            self.assertEqual(cb.mimeData().urls(), [QUrl.fromLocalFile(str(package))])
            self.assertIn('Ctrl+V', w.message.text())
        w.tabunpack.click()
        self.assertFalse(w.package_bar.isVisible())
        self.assertEqual(w.action(), 'unpack')
        w.mode.setCurrentIndex(w.mode.findData('gpm'))
        w.mode.activated.emit(w.mode.currentIndex())
        self.assertEqual(w.action(), 'gpm')
        self.screenshot(kind+'-empty')
        w.add_files([package, package])
        self.wait_idle()
        self.assertEqual([entry.values[0] for entry in w.unpack.selected()], names)
        self.assertEqual(len({entry.key for entry in w.unpack.entries}), 4)
        self.assertEqual({entry.data[0] for entry in w.unpack.entries}, {package})
        self.assertTrue(w.path.isReadOnly())
        self.assertEqual(Path(w.path.text()),self.state.root)
        self.screenshot(kind+'-gpm')
        w.go.click()
        self.confirm.assert_called_once()
        self.restore.assert_not_called()
        for index in (0, 2):
            w.unpack.toggle(index)
        w.mode.setCurrentIndex(w.mode.findData('unpack'))
        w.mode.activated.emit(w.mode.currentIndex())
        self.assertEqual(Path(w.path.text()),self.base/'Outputs')
        self.screenshot(kind+'-destination')
        w.add_files([package])
        self.assertEqual(w.unpack.rowCount(), 4)
        w.go.click()
        self.wait_idle()
        self.assertEqual({p.name for p in (self.base/'Outputs').iterdir()}, set(names[1::2]), w.report)
        for name in names[1::2]:
            file=self.base/'Outputs'/name/'Default'/'Bookmarks'
            self.assertEqual(file.read_text(encoding='utf-8'),name+'  Thử nghiệm')
        self.assertEqual([row.values[-1] for row in w.unpack.entries], ['Sẵn sàng', 'Đã giải nén'] * 2)
        self.assertTrue(w.details.isEnabled())
        self.assertEqual(len(w.unpack.selected()),0)
        w.connect_gpm()
        self.wait_idle()
        self.assertEqual(w.action(), 'unpack')  # A manual choice survives a refresh.
        w.clear_queue()
        self.assertTrue(package.is_file())
        self.assertEqual(w.unpack.rowCount(),0)
        self.restore.assert_not_called()

    def test_zip_bundle(self):
        self.check_bundle('zip')

    def test_reload_drops_empty_profiles_from_selection_and_select_all(self):
        w = self.win
        unsupported, zero = self.state.profiles[:2]
        w.pack.toggle(0)
        w.pack.toggle(1)
        self.assertEqual(len(w.pack.selected()), 2)
        folder = self.state.root / unsupported.folder / 'Default'
        (folder / 'Bookmarks').rename(folder / 'example.txt')
        (self.state.root / zero.folder / 'Default' / 'Bookmarks').write_bytes(b'')
        w.reload.click()
        self.wait_idle()
        self.assertEqual(w.pack.rowCount(), len(self.state.profiles))
        self.assertEqual(w.pack.selected(), [])
        self.assertFalse(w.go.isEnabled())
        for profile in (unsupported, zero):
            row = w.pack.bykey[profile.id]
            self.assertFalse(w.pack.entries[row].enabled)
            w.pack.toggle(row)
            self.assertFalse(w.go.isEnabled())
        w.pack.head_click(0)
        self.assertEqual({e.key for e in w.pack.selected()}, {p.id for p in self.state.profiles[2:]})
        self.screenshot('skip-empty-sources')

    def test_empty_legacy_zip_stays_visible_but_cannot_be_imported(self):
        w = self.win
        empty = self.base / 'Empty'
        empty.mkdir()
        old = archive.pack(empty, self.base / 'Legacy', {'name': 'Trống', 'browser': 'Chrome'},
                           lambda *_: None, lambda: False)
        self.assertEqual(archive.inspect_zip(old)['files'], 0)
        w.add_files([old])
        self.wait_idle()
        self.assertEqual(w.action(), 'unpack')
        w.mode.setCurrentIndex(w.mode.findData('gpm'))
        self.assertEqual(w.action(), 'gpm')
        self.assertEqual(w.unpack.rowCount(), 1)
        self.assertTrue(w.unpack.isVisible())
        self.assertFalse(w.unpack.isRowHidden(0))
        self.assertFalse(w.unpack.entries[0].enabled)
        w.unpack.toggle(0)
        w.unpack.head_click(0)
        self.assertEqual(w.unpack.selected(), [])
        self.assertFalse(w.go.isEnabled())
        self.screenshot('empty-legacy-zip')
        w.go.click()
        self.confirm.assert_not_called()
        self.restore.assert_not_called()
        self.assertTrue(old.is_file())

    def test_mixed_legacy_bundle_only_extracts_nonempty_profile(self):
        w = self.win
        empty, valid = self.state.profiles[:2]
        folder = self.base / 'Empty'
        folder.mkdir()
        original = transfer.archive_profile

        def legacy_pack(profile, state, output, progress, cancelled, active=None):
            if profile == empty:
                return archive.pack(folder, output, {'name': profile.name, 'browser': profile.browser},
                                    progress, cancelled)
            return original(profile, state, output, progress, cancelled, active)

        # Reproduce the old writer for the empty child only. The reader and UI are real.
        with patch.object(transfer, 'archive_profile', legacy_pack):
            path = profile_bundle.pack([empty, valid], self.state, self.base / 'Legacy', 'zip',
                                       lambda *_: None, lambda: False)
        w.add_files([path])
        self.wait_idle()
        self.assertEqual([e.values[0] for e in w.unpack.entries], [empty.name, valid.name])
        self.assertEqual([e.enabled for e in w.unpack.entries], [False, True])
        self.assertEqual([e.values[0] for e in w.unpack.selected()], [valid.name])
        w.add_files([path])
        self.wait_idle()
        self.assertEqual([(e.values[0], e.enabled) for e in w.unpack.entries],
                         [(empty.name, False), (valid.name, True)])
        w.unpack.choose_all(False)
        w.unpack.head_click(0)
        self.assertEqual([e.values[0] for e in w.unpack.selected()], [valid.name])
        w.mode.setCurrentIndex(w.mode.findData('unpack'))
        self.assertTrue(w.go.isEnabled())
        self.screenshot('mixed-legacy-bundle')
        w.go.click()
        self.wait_idle()
        output = self.base / 'Outputs'
        self.assertEqual([p.name for p in output.iterdir()], [valid.name], w.report)
        self.assertEqual((output / valid.name / 'Default' / 'Bookmarks').read_text(encoding='utf-8'),
                         valid.name + '  Thử nghiệm')
        self.assertTrue(path.is_file())
        self.restore.assert_not_called()

    def test_result_actions_handle_moved_files_and_explorer_failure(self):
        w = self.win
        self.assertFalse(w.package_bar.isVisible())
        folder = self.base/'Gói có dấu, khoảng trắng & ký tự #'
        folder.mkdir()
        package = folder/'Mẫu (2).zip'
        package.write_bytes(b'example')
        w.finished_transfer((1, 0, 1, ['OK'], package))
        self.assertTrue(w.package_bar.isVisible())
        with patch('main.select_in_explorer', side_effect=OSError), \
                patch('main.QDesktopServices.openUrl', return_value=True) as open_folder:
            w.reveal_btn.click()
            open_folder.assert_called_once_with(QUrl.fromLocalFile(str(folder)))
        w.pack.toggle(0)
        self.assertFalse(w.package_bar.isVisible())
        w.pack.toggle(0)
        self.assertTrue(w.package_bar.isVisible())
        package.unlink()
        with patch('main.QApplication.clipboard') as clipboard:
            w.copy_btn.click()
            clipboard.assert_not_called()
        self.assertIn('Không tìm thấy tệp', w.message.text())
        self.assertFalse(w.package_bar.isVisible())
        self.assertIsNone(w.last_package)

    def test_previous_sync_settings_are_inert(self):
        shared = self.base / 'unused'
        shared.mkdir()
        self.settings.setValue('cloudEnabled', True)
        self.settings.setValue('cloudFolder', str(shared))
        self.settings.setValue('autoUpdates', False)
        other = MainWindow(True, self.settings)
        self.addCleanup(other.close)
        other.show()
        self.app.processEvents()
        deadline = time.monotonic() + 5
        while other.worker and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertIsNone(other.worker)
        self.assertFalse(hasattr(other, 'cloud'))
        self.assertFalse(hasattr(other, 'cloud_btn'))
        self.assertEqual(list(shared.iterdir()), [])

    @unittest.skipUnless(rar_bundle.can_create(), 'Creating RAR requires WinRAR')
    def test_rar_bundle(self):
        self.assertEqual(self.win.format_box.currentData(), 'rar')
        self.check_bundle('rar')

    def test_confirmed_gpm_import_only_passes_selected_profile_to_restore(self):
        w = self.win
        w.format_box.setCurrentIndex(w.format_box.findData('zip'))
        w.pack.toggle(0)
        w.pack.toggle(1)
        w.go.click()
        self.wait_idle()
        w.add_files([w.last_package])
        self.wait_idle()
        w.unpack.toggle(0)
        self.assertEqual(w.action(), 'unpack')
        w.mode.setCurrentIndex(w.mode.findData('gpm'))
        self.assertEqual(w.action(), 'gpm')
        self.confirm.return_value = True
        restore = self.restore.return_value.restore
        restore.return_value = self.state.root / 'new-folder'
        w.go.click()
        self.wait_idle()
        self.confirm.assert_called_once()
        self.restore.assert_called_once_with(self.state)
        restore.assert_called_once()
        self.assertEqual(restore.call_args.args[1]['name'], self.state.profiles[1].name)
        self.assertEqual([e.values[-1] for e in w.unpack.entries], ['Sẵn sàng', 'Đã tạo mới'])
        self.assertEqual({p.name for p in self.state.root.iterdir()}, {p.folder for p in self.state.profiles})

    def test_legacy_zip_offline(self):
        w = self.win
        profile = self.state.profiles[0]
        old = transfer.archive_profile(profile, self.state, self.base/'Legacy', lambda *_: None, lambda: False)
        w.disconnected('GPM không phản hồi.')
        w.add_files([old])
        self.wait_idle()
        self.assertEqual(w.action(), 'unpack')
        self.assertFalse(w.path.isReadOnly())
        self.assertEqual([e.values[0] for e in w.unpack.selected()], [profile.name])
        w.go.click()
        self.wait_idle()
        output = self.base/'Outputs'/profile.name/'Default'/'Bookmarks'
        self.assertEqual(output.read_text(encoding='utf-8'), profile.name+'  Thử nghiệm')
        self.assertTrue(old.is_file())
        self.restore.assert_not_called()

    def test_offline(self):
        w=self.win
        w.disconnected('GPM không phản hồi.')
        self.assertEqual(len(w.pack.entries),0)
        w.tabunpack.click()
        self.assertEqual(w.action(), 'unpack')
        bad=self.base/'bad.zip'
        bad.write_bytes(b'not a zip')
        w.add_files([bad])
        self.wait_idle()
        self.assertEqual(len(w.unpack.entries),1)
        self.assertFalse(w.go.isEnabled())
        self.assertTrue(bad.exists())
        self.assertTrue(w.details.isEnabled())


if __name__=='__main__':
    unittest.main()

