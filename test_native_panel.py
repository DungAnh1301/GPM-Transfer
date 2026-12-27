"""Exercise the profile selector with synthetic metadata only."""
import os
from pathlib import Path
import unittest

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication, QMainWindow

from gpm_api import Profile
from native_panel import NativePanel
from theme import STYLE


class NativePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle('Fusion')
        cls.app.setStyleSheet(STYLE)
        if 'WINDIR' in os.environ:
            for file in ('segoeui.ttf', 'seguisb.ttf', 'segoeuib.ttf'):
                QFontDatabase.addApplicationFont(str(Path(os.environ['WINDIR']) / 'Fonts' / file))

    def setUp(self):
        self.window = QMainWindow()
        self.addCleanup(self.window.close)
        self.panel = NativePanel()
        self.panel.set_targets({'4': 'Xuất ZIP'}, True)
        self.window.setCentralWidget(self.panel)
        self.profiles = [
            Profile('1', 'Hà Nội', 'demo_01', 'Chrome', '132.0', 'Công việc'),
            Profile('2', 'Đà Nẵng', 'demo_02', 'Firefox', '128.2', 'Cá nhân'),
            Profile('3', 'Hồ Chí Minh', '', '', '', ''),
        ]

    def test_selection_across_filters_and_empty_results(self):
        p = self.panel
        self.assertFalse(p.export_btn.isEnabled())
        self.assertTrue(p.import_btn.isEnabled())
        p.populate(self.profiles)
        p.search.setText(' HÀ ')
        p.select_btn.click()
        self.assertEqual(p.selected_profiles(), self.profiles[:1])
        p.search.setText('DEMO_02')
        p.table.head_click(0)
        self.assertEqual(p.selected_profiles(), self.profiles[:2])
        self.assertEqual(p.count.text(), 'Đã chọn 2 / 3')
        p.table.head_click(0)
        self.assertEqual(p.selected_profiles(), self.profiles[:1])
        p.group.setCurrentText('Chưa có nhóm')
        self.assertIs(p.stack.currentWidget(), p.empty)
        self.assertFalse(p.select_btn.isEnabled())
        self.assertTrue(p.export_btn.isEnabled())
        p.search.clear()
        self.assertIs(p.stack.currentWidget(), p.table)
        p.select_btn.click()
        self.assertEqual(p.selected_profiles(), self.profiles[::2])
        p.clear_btn.click()
        self.assertEqual(p.selected_profiles(), [])
        self.assertFalse(p.export_btn.isEnabled())

    def test_reload_and_busy(self):
        p = self.panel
        p.populate(self.profiles)
        p.group.setCurrentText('Cá nhân')
        p.search.setText('demo')
        p.select_btn.click()
        p.set_busy(True)
        p.table.toggle(1)
        p.table.head_click(0)
        self.assertEqual(p.selected_profiles(), self.profiles[1:2])
        for control in (p.search, p.group, p.select_btn, p.clear_btn, p.export_btn, p.import_btn):
            self.assertFalse(control.isEnabled())
        p.populate(self.profiles)
        self.assertFalse(p.import_btn.isEnabled())
        p.set_busy(False)
        self.assertEqual(p.selected_profiles(), [])
        self.assertFalse(p.export_btn.isEnabled())
        self.assertTrue(p.import_btn.isEnabled())
        self.assertEqual(p.search.text(), '')
        self.assertEqual(p.group.currentIndex(), 0)
        p.select_btn.click()
        self.assertEqual(p.selected_profiles(), self.profiles)
        p.populate([])
        self.assertEqual(p.selected_profiles(), [])
        self.assertFalse(p.export_btn.isEnabled())
        self.assertTrue(p.import_btn.isEnabled())

    def test_layout(self):
        p = self.panel
        p.populate(self.profiles + [Profile(str(i), f'Profile {i}', f'demo_{i:02}', 'Chrome', '133',
                                            'Nhóm ' + 'dài ' * 50) for i in range(4, 31)])
        p.table.toggle(0)
        p.table.toggle(2)
        p.set_message('Chọn nơi lưu tệp ZIP trong GPM-Login.')
        self.window.show()
        for width, height in ((700, 240), (930, 480)):
            self.window.resize(width, height)
            self.app.processEvents()
            self.assertEqual((p.width(), p.height()), (width, height))
            self.assertGreaterEqual(p.table.viewport().height(), 74)
            self.assertEqual(p.table.horizontalScrollBar().maximum(), 0)
            self.assertEqual(p.feedback.text(), 'Chọn nơi lưu tệp ZIP trong GPM-Login.')
            if images := os.environ.get('GPM_TEST_IMAGES'):
                folder = Path(images)
                folder.mkdir(parents=True, exist_ok=True)
                self.assertTrue(self.window.grab().save(str(folder / f'selector-{width}x{height}.png')))
