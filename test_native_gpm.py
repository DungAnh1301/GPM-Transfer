"""Offline group coordination and import counting, with no connection to an installed GPM."""
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import QSettings

from gpm_api import Discovery, GpmError, Profile
import main
import native_gpm as sync


def sample():
    groups = {'1': 'All', '2': 'Gốc', '3': 'Xuất ZIP', '4': 'Khác'}
    return Discovery(13579, None, [Profile(str(i), f'Thử {i}', f'dir{i}', 'Chrome', '141', groups[g], g)
                                   for i, g in enumerate(['1', '2', '2'], 1)], groups)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.journal = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'pending.json'
        self.state = sample()
        self.enterContext(patch('native_gpm.discover_profiles', side_effect=lambda port: self.state))
        self.enterContext(patch('native_gpm.group_members', side_effect=lambda port, group: {
            p.id for p in self.state.profiles if p.group_id == group}))
        self.move = self.enterContext(patch('native_gpm.set_group', side_effect=self.change))

    def change(self, port, pid, group):
        self.assertEqual(port, self.state.port)
        self.assertTrue(self.journal.exists())
        self.state = replace(self.state, profiles=[
            replace(p, group_id=group, group=self.state.groups[group]) if p.id == pid else p
            for p in self.state.profiles])

    def prepare(self, **kwargs):
        return sync.prepare_export(self.state, self.state.profiles[:2], '3', self.journal, **kwargs)

    def test_no_all_group_ambiguous_label_or_used_destination(self):
        state = replace(self.state, profiles=[], groups={'1': 'Other', '2': 'ALL', '3': ' A',
                                                       '4': 'a', '5': 'B', '6': 'Tất cả', 'bad': 'xyz'})
        self.assertEqual(sync.empty_groups(state), {'5': 'B'})
        self.assertEqual(sync.empty_groups(self.state), {'3': 'Xuất ZIP', '4': 'Khác'})
        for gid in ('1', '2', 'other'):
            with self.assertRaises(GpmError):
                sync.prepare_export(self.state, self.state.profiles, gid, self.journal)
        self.move.assert_not_called()

    def test_corrupt_journal_blocks_writes(self):
        self.journal.write_text('broken', encoding='utf-8')
        with self.assertRaises(GpmError):
            self.prepare()
        self.assertEqual(self.journal.read_text(), 'broken')
        self.move.assert_not_called()

    def test_partial_cancel_recover_and_reject_second_batch_or_wrong_port(self):
        with self.assertRaises(GpmError):
            self.prepare(cancelled=lambda: self.move.called)
        plan = sync.read_plan(self.journal)
        self.assertEqual(plan.origins, {'1': '1', '2': '2'})
        with self.assertRaises(GpmError):
            self.prepare()
        with self.assertRaises(GpmError):
            sync.restore_export(replace(self.state, port=23456), self.journal)
        with self.assertRaises(GpmError):
            sync.restore_export(self.state, self.journal, expected=replace(plan, label='Khác'))
        self.move.assert_called_once()
        sync.restore_export(self.state, self.journal)
        self.assertEqual(self.state, sample())
        self.assertFalse(self.journal.exists())

    def test_failed_original_group_or_external_change_is_not_overwritten(self):
        self.prepare()
        self.change(self.state.port, '2', '4')
        self.change(self.state.port, '3', '3')
        self.move.reset_mock()
        with self.assertRaisesRegex(GpmError, '1/2'):
            sync.restore_export(self.state, self.journal)
        self.assertEqual([p.group_id for p in self.state.profiles], ['1', '4', '3'])
        self.move.assert_called_once_with(self.state.port, '1', '1')
        self.assertTrue(self.journal.exists())
        self.change(self.state.port, '2', '2')
        sync.restore_export(self.state, self.journal)
        self.assertFalse(self.journal.exists())

    def test_concurrent_operation_is_blocked(self):
        with sync._exclusive(self.journal), self.assertRaises(GpmError):
            self.prepare()
        self.move.assert_not_called()

    def test_ignore_update_stops_after_first_id(self):
        self.move.side_effect = None
        with self.assertRaises(GpmError):
            self.prepare()
        self.move.assert_called_once()
        sync.restore_export(self.state, self.journal)
        self.move.assert_called_once()
        self.assertFalse(self.journal.exists())

    def test_large_batch_rechecks_before_writing_later_groups(self):
        first = self.state.profiles[0]
        self.state = replace(self.state, profiles=[replace(first, id=str(n)) for n in range(1, 65)])
        def concurrent_move(port, pid, group):
            self.change(port, pid, group)
            if pid == '50':
                self.change(port, '52', '4')
        self.move.side_effect = concurrent_move
        with self.assertRaisesRegex(GpmError, 'đã thay đổi'):
            sync.prepare_export(self.state, self.state.profiles, '3', self.journal)
        self.assertEqual(self.move.call_count, 50)
        self.move.side_effect = self.change
        with self.assertRaisesRegex(GpmError, '52 → nhóm 1'):
            sync.restore_export(self.state, self.journal)
        self.assertEqual(self.state.profiles[51].group_id, '4')
        self.assertFalse(any(p.group_id == '3' for p in self.state.profiles))


class TransferWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = main.create_app()

    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.prefs = QSettings(str(tmp / 'settings.ini'), QSettings.IniFormat)
        self.prefs.setValue('autoUpdates', False)
        self.state = sample()
        self.discover = self.enterContext(patch('main.discover_profiles', return_value=self.state))
        self.group = self.enterContext(patch('main.group_members', return_value={'1', '2'}))
        self.confirm = Mock(return_value=True)
        self.warn = Mock()
        self.enterContext(patch('gpm_api.http.client.HTTPConnection', side_effect=AssertionError('No real GPM')))
        self.win = self.open_window()

    def open_window(self):
        window = main.MainWindow(True, self.prefs)
        window.confirm = self.confirm
        window.warn = self.warn
        self.addCleanup(window.close)
        window.show()
        self.wait(window)
        return window

    def wait(self, window):
        limit = time.monotonic() + 8
        while window.worker and time.monotonic() < limit:
            self.app.processEvents()
            time.sleep(.005)
        self.app.processEvents()
        self.assertIsNone(window.worker)

    def test_selection_is_confirmed_and_can_be_restored_after_restart(self):
        w = self.win
        p = w.native
        self.assertEqual(w.action(), 'native')
        self.assertFalse(p.export_btn.isEnabled())
        self.assertTrue(p.import_btn.isEnabled())
        p.target.setCurrentIndex(p.target.findData('3'))
        p.table.toggle(0)
        p.table.toggle(1)
        p.search.setText('Thử 1')
        self.confirm.return_value = False
        with patch('main.native_gpm.prepare_export') as move:
            p.export_btn.click()
            move.assert_not_called()
        self.assertIn('1 profile đã chọn đang ẩn', self.confirm.call_args.args[1])
        self.confirm.return_value = True
        prepared = replace(self.state, profiles=[replace(x, group_id='3', group='Xuất ZIP')
                            for x in self.state.profiles[:2]] + self.state.profiles[2:])
        def move_profiles(state, selected, gid, journal, *_):
            self.assertEqual(selected, self.state.profiles[:2])
            self.assertEqual(gid, '3')
            sync._save(journal, sync.ExportPlan(state.port, gid, state.groups[gid], {'1':'1','2':'2'}))
            return prepared
        with patch('main.native_gpm.prepare_export', side_effect=move_profiles):
            p.export_btn.click()
            self.wait(w)
        self.assertTrue(p.restore_btn.isVisible())
        self.assertIn('Export profiles', p._message)
        self.assertEqual(p.group.currentData(), 'Xuất ZIP')
        self.assertTrue(p.table.blocked)
        w.close()
        self.discover.return_value = prepared
        other = self.open_window()
        self.assertTrue(other.native.restore_btn.isVisible())
        self.assertIn('Đã khớp', other.native._message)
        def restore(state, journal, *_, expected):
            self.assertEqual(expected.origins, {'1':'1','2':'2'})
            journal.unlink()
            return self.state
        with patch('main.native_gpm.restore_export', side_effect=restore):
            other.native.restore_btn.click()
            self.wait(other)
        self.assertFalse(other.native.restore_btn.isVisible())
        self.assertTrue(other.native.import_btn.isVisible())
        self.assertIn('đúng nhóm gốc', other.native._message)
        self.warn.assert_not_called()

    def test_watch_uses_fresh_baseline_and_new_ids_not_net_change(self):
        w = self.win
        panel = w.native
        new = [replace(self.state.profiles[0], id=str(i)) for i in range(10, 14)]
        baseline = self.state.profiles + new[:1]
        self.discover.return_value = replace(self.state, profiles=baseline)
        with patch('main.QInputDialog.getInt', return_value=(2, True)):
            panel.import_btn.click()
            self.wait(w)
        self.assertTrue(w.import_timer.isActive())
        self.assertFalse(panel.export_btn.isVisible())
        self.assertEqual(panel.table.rowCount(), 0)
        self.discover.return_value = replace(self.state, profiles=baseline + new[1:2])
        w.import_timer.timeout.emit()
        self.wait(w)
        self.assertIn('thiếu 1', panel._message)
        self.assertEqual([row.key for row in panel.table.entries], ['11'])
        self.discover.side_effect = GpmError('Offline')
        panel.check_btn.click()
        self.wait(w)
        self.assertIn('Offline', panel._message)
        self.discover.side_effect = None
        self.discover.return_value = replace(self.state, profiles=baseline + new[1:3])
        w.reload.click()
        self.wait(w)
        self.assertIn('Đủ số ID', panel._message)
        self.discover.return_value = replace(self.state, profiles=baseline + new[1:])
        panel.check_btn.click()
        self.wait(w)
        self.assertIn('Dư 1', panel._message)
        self.discover.return_value = replace(self.state, profiles=baseline[1:] + new[1:3])
        panel.check_btn.click()
        self.wait(w)
        self.assertIn('1 ID cũ', panel._message)
        panel.finish_btn.click()
        self.assertFalse(w.import_timer.isActive())
        self.assertIsNone(w.import_watch)
        self.assertEqual(panel.table.rowCount(), len(baseline) + 1)
        self.assertIn('2/2', panel._message)
        self.warn.assert_not_called()

    def test_old_archives_are_never_used_to_open_a_native_zip(self):
        event = Mock()
        self.win.dragEnterEvent(event)
        self.win.dropEvent(event)
        self.assertEqual(event.ignore.call_count, 2)
        event.mimeData.assert_not_called()
        self.assertFalse(self.win.unpack.entries)

    def test_recovery_rejects_newer_journal_from_a_second_window(self):
        w = self.win
        old = sync.ExportPlan(self.state.port, '3', 'Xuất ZIP', {'1':'1'})
        sync._save(w.group_journal, old)
        w.native_loaded(self.state)
        w.group_journal.unlink()
        sync._save(w.group_journal, replace(old, origins={'2': '2'}))
        with patch('native_gpm.restore_export') as restore:
            w.native.restore_btn.click()
            self.wait(w)
        restore.assert_not_called()
        self.confirm.assert_not_called()
        self.assertIn('Tải lại', w.native._message)

    def test_finish_while_disconnected_does_not_reuse_stale_data(self):
        w = self.win
        with patch('main.QInputDialog.getInt', return_value=(1, True)):
            w.native.import_btn.click()
            self.wait(w)
        w.tabpack.click()
        self.assertEqual(w.action(), 'native')
        self.discover.side_effect = GpmError('Offline')
        w.native.check_btn.click()
        self.wait(w)
        w.native.finish_btn.click()
        self.assertIsNone(w.native_state)
        self.assertIn('Mất kết nối', w.native._message)
        self.assertFalse(w.native.import_btn.isEnabled())
