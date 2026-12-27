"""Exercise both tabs and the real worker threads entirely on temporary files."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM']='offscreen'
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from gpm_api import Discovery, Profile
from main import MainWindow, create_app


def example(root,n=30):
    rows=[]
    for i in range(n):
        name=f'US-{174-i//3}-{3-i%3}'
        row=Profile(str(i+1),name,f'Folder{i:03}-01012026','Chrome','142.0.7444.163','Nhóm A' if i%2==0 else 'Nhóm B')
        folder=root/row.folder
        (folder/'Default').mkdir(parents=True)
        (folder/'Default'/'example.txt').write_text(name+'  Thử nghiệm',encoding='utf-8')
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
        self.enterContext(patch('transfer.busy_folders',return_value=set()))
        self.win=MainWindow(False,self.settings)
        self.addCleanup(self.win.close)
        self.win.show()
        self.win.connect_gpm()
        self.wait_idle()

    def wait_idle(self):
        until=time.monotonic()+20
        QTest.qWait(20)
        while self.win.worker and time.monotonic()<until:
            QTest.qWait(25)
        self.assertIsNone(self.win.worker,'timeout')
        QTest.qWait(40)

    def screenshot(self, name):
        if os.environ.get('GPM_TEST_IMAGES'):
            path=Path(os.environ['GPM_TEST_IMAGES'])
            path.mkdir(exist_ok=True)
            self.win.grab().save(str(path/(name+'.png')))

    def test_ui(self):
        w=self.win
        self.assertEqual(len(w.pack.entries),30)
        table=w.pack
        rect=table.visualItemRect(table.item(0,1))
        QTest.mouseClick(table.viewport(),Qt.LeftButton,pos=rect.center())
        self.assertEqual(len(table.selected()),1)
        QTest.qWait(80)
        self.screenshot('source')
        w.search.setText('US-173-')
        QTest.qWait(210)
        table.head_click(0)
        self.assertEqual(len(table.selected()),4)
        w.search.clear()
        QTest.qWait(210)
        self.assertTrue(w.go.isEnabled())
        w.go.click()
        self.wait_idle()
        zips=sorted((self.base/'ZIP').glob('*.zip'))
        self.assertEqual(len(zips),4,w.report)
        self.assertEqual(len(w.pack.selected()),0)
        w.tabunpack.click()
        QTest.qWait(80)
        self.screenshot('empty')
        w.add_files(zips)
        self.wait_idle()
        self.assertEqual(len(w.unpack.selected()),4)
        w.mode.setCurrentIndex(1)
        self.assertTrue(w.path.isReadOnly())
        self.assertEqual(Path(w.path.text()),self.state.root)
        w.mode.setCurrentIndex(0)
        self.assertEqual(Path(w.path.text()),self.base/'Outputs')
        self.screenshot('destination')
        w.go.click()
        self.wait_idle()
        for p in zips:
            file=self.base/'Outputs'/p.stem/'Default'/'example.txt'
            self.assertEqual(file.read_text(encoding='utf-8'),p.stem+'  Thử nghiệm')
        self.assertTrue(w.details.isEnabled())
        self.assertEqual(len(w.unpack.selected()),0)
        w.clear_queue()
        self.assertTrue(all(p.is_file() for p in zips))
        self.assertEqual(w.unpack.rowCount(),0)

    def test_offline(self):
        w=self.win
        w.disconnected('GPM không phản hồi.')
        self.assertEqual(len(w.pack.entries),0)
        w.tabunpack.click()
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

