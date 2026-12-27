"""Local GPM transfers with optional software updates from GitHub Releases."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from threading import Event, Thread
from queue import SimpleQueue

from PySide6.QtCore import Qt, QThread, Signal, QSettings, QTimer, QUrl, QStandardPaths, QMimeData
from PySide6.QtGui import QDesktopServices, QShortcut, QKeySequence
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QFrame, QButtonGroup,
    QStackedWidget, QLineEdit, QProgressBar, QFileDialog, QMessageBox, QDialog, QInputDialog)

import archive_engine as archive
import native_gpm
import transfer
import updater
import profile_bundle
import rar_bundle
from app_version import VERSION
from gpm_api import GpmError, discover, discover_profiles, group_members
from native_panel import NativePanel
from theme import icon, STYLE, ACCENT, DropDown
from widgets import Grid, Entry, Settings, Notes, label, hbox, vbox, btn, pick_dir, pretty_bytes


NATIVE = 2  # Preserve legacy page numbers used by the saved out0/out1 settings.


def select_in_explorer(path):
    """Select an existing file using the Windows shell, without opening the archive."""
    if os.name != 'nt':
        return False
    import ctypes
    shell = ctypes.WinDLL('shell32')
    create = shell.ILCreateFromPathW
    create.argtypes = [ctypes.c_wchar_p]
    create.restype = ctypes.c_void_p
    pidl = create(str(path))
    if not pidl:
        return False
    try:
        select = shell.SHOpenFolderAndSelectItems
        select.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        select.restype = ctypes.c_long
        return select(pidl, 0, None, 0) == 0
    finally:
        ctypes.windll.ole32.CoTaskMemFree(ctypes.c_void_p(pidl))


class Worker(QThread):
    message = Signal(str)
    result = Signal(object)
    failure = Signal(str)
    stage = Signal(str,str,str)
    progress = Signal(int,str)

    def __init__(self, job, parent):
        super().__init__(parent)
        self.job = job
        self.stop = Event()

    def run(self):
        try:
            self.result.emit(self.job(self))
        except Exception as exc:
            self.failure.emit(str(exc) or type(exc).__name__)


def read_gpm(worker,port,root):
    state = discover(port, root, worker.message.emit)
    worker.message.emit('Đang kiểm tra thư mục, dấu trang và từ điển…')
    return state, transfer.source_status(state, worker.stop.is_set)


def load_files(worker, files):
    rows = []
    for i, path in enumerate(files):
        if worker.stop.is_set():
            break
        worker.message.emit(f'Đang kiểm tra gói {i+1}/{len(files)}  ·  {path.name}')
        try:
            profiles, sizes = profile_bundle.preview_file(path, worker.stop.is_set)
            for index, info in enumerate(profiles):
                browser = (info['browser'] + ' ' + info['version'].split('.')[0]).strip()
                ready = sizes[index] > 0
                status = 'Sẵn sàng' if ready else ('Chỉ có thông tin' if not info['files'] else transfer.NO_FILES)
                detail = str(path)
                if not ready:
                    detail += '\nKhông có dấu trang hoặc từ điển để nhập. Hãy kiểm tra lại máy gửi.'
                values = [info['name'], browser, pretty_bytes(sizes[index]), path.name, status]
                rows.append(Entry(f'{path}|{index}', values, (path, profiles, index), detail, ready, ready, 'zip'))
        except archive.Cancelled:
            break
        except Exception as exc:
            rows.append(Entry(str(path), [path.stem, '—', '—', path.name, 'Gói không hợp lệ'],
                              (path, None, 0), str(exc), False, False, 'zip'))
    return rows


def batch(worker, entries, action, state, output, kind='zip'):
    """Validate each package once, even when the user selects a subset of its profiles."""
    total = len(entries)
    done = failed = 0
    report = []
    cancelled = worker.stop.is_set
    last_tick = -1.0

    def progress(label, start, span):
        def tick(n, size):
            nonlocal last_tick
            now = time.monotonic()
            if now - last_tick < .12 and n != size:
                return
            last_tick = now
            part = min(1, n / max(size, 1))
            amount = min(1000, int(1000 * (start + span * part) / total))
            worker.progress.emit(amount, f'{label}  ·  {amount / 10:.0f}%')
        return tick

    def mark(items, status, detail=''):
        for entry in items:
            worker.stage.emit(entry.key, status, detail)

    if action == 'pack':
        mark(entries, 'Đang nén')
        try:
            location = profile_bundle.pack([e.data for e in entries], state, output, kind,
                progress(f'Đang nén {total} profile vào một {kind.upper()}', 0, total), cancelled)
        except archive.Cancelled:
            mark(entries, 'Đã dừng')
            return 0, 0, total, ['Đã dừng. Chưa tạo gói.'], None
        except Exception as exc:
            mark(entries, 'Lỗi', str(exc))
            raise
        mark(entries, 'Đã nén', str(location))
        return total, 0, total, [f'Đã nén {total} profile vào một tệp\n{location}'], location

    restore = transfer.Restore(state) if action == 'gpm' else None
    if not restore and state and state.root and output.resolve().is_relative_to(state.root.resolve()):
        raise ValueError('Để đưa profile vào GPM, chọn “Tạo profile mới trong GPM”.')
    groups = {}
    for entry in entries:
        groups.setdefault(entry.data[0], []).append(entry)
    for path, selected in groups.items():
        if cancelled():
            break
        mark(selected, 'Đang kiểm tra')
        count = len(selected)
        base = done + failed
        processed = 0
        try:
            with profile_bundle.open_profiles(path, selected[0].data[1], output,
                    progress(f'Đang kiểm tra {path.name}', base, count * .35), cancelled) as profiles:
                for n, entry in enumerate(selected):
                    archive._check(cancelled)
                    source, info = profiles[entry.data[2]]
                    label = 'Đang khôi phục' if restore else 'Đang giải nén'
                    mark([entry], label)
                    tick = progress(f'{label} {base+n+1}/{total}  ·  {info["name"]}',
                                    base + count * .35 + n * .65, .65)
                    if restore:
                        location = restore.restore(source, info, tick, cancelled)
                        status = 'Đã tạo mới'
                    else:
                        location = archive.extract(source, output, tick, cancelled,
                                                   include=transfer.portable_entry, save_info=True)
                        status = 'Đã giải nén'
                    mark([entry], status, str(location))
                    report.append(f'{status}  ·  {info["name"]}\n{location}')
                    processed += 1
                    done += 1
        except archive.Cancelled:
            mark(selected[processed:], 'Đã dừng')
            break
        except Exception as exc:
            detail = str(exc) or type(exc).__name__
            remaining = selected[processed:]
            mark(remaining, 'Lỗi', detail)
            failed += len(remaining)
            report.append(f'{path.name}  ·  Đã xử lý {processed}/{count} profile\n{detail}')
            if restore:
                break  # An uncertain API result must not be retried automatically.
    return done, failed, total, report, None


class MainWindow(QMainWindow):
    def __init__(self, start=True, prefs=None):
        super().__init__()
        self.setWindowTitle('GPM Transfer')
        self.setWindowIcon(icon('box'))
        # Qt reports the work area in logical pixels, excluding the taskbar.
        area = self.screen().availableGeometry()
        compact = area.height() < 500
        self.setMinimumSize(740,360 if compact else 430)
        self.resize(min(970,area.width()-24),min(650,area.height()-44))
        self.setAcceptDrops(True)
        self.state = None
        self.native_state = None
        self.worker = None
        self.report = []
        self.last_package = None
        self.mode_chosen = False
        self.prefs = prefs if prefs is not None else QSettings('GPM Transfer','Desktop')
        data_dir = (Path(self.prefs.fileName()).parent if self.prefs.format() == QSettings.IniFormat
                    else Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)))
        self.group_journal = data_dir / 'pending-groups.json'
        self.displayed_plan = None
        self.import_watch = None
        self.import_offline = False
        self.import_timer = QTimer(self, interval=6000)
        self.import_timer.timeout.connect(self.check_import)
        self.port = self.prefs.value('port','',str) or ''
        self.root = self.prefs.value('root','',str) or ''
        self.initializing=True
        wrap=QWidget()
        self.setCentralWidget(wrap)
        col = vbox(wrap,0,5 if compact else 9)
        col.setContentsMargins(18,8 if compact else 14,18,7)
        brand=label()
        brand.setPixmap(icon('box').pixmap(35,35))
        self.indicator=label('Chưa kết nối API','offline')
        self.reload=btn('Tải lại',self.connect_gpm,'reload')
        self.reload.setToolTip('Kết nối lại và tải danh sách profile (F5)')
        self.settings=btn('Thiết lập',self.configure,'settings')
        help_btn=btn('',self.help,'help')
        help_btn.setAccessibleName('Hướng dẫn chuyển profile')
        help_btn.setToolTip('Hướng dẫn chuyển profile  (F1)')
        help_btn.setFixedWidth(36)
        col.addLayout(hbox(brand,label('GPM Transfer','title'),self.indicator,1,self.reload,self.settings,help_btn,gap=9))
        self.tabs = QButtonGroup(self)
        self.tabnative=btn('Chuyển bằng GPM',lambda:self.switch(NATIVE),'box','tab')
        self.tabpack=btn('Nén dấu trang',lambda:self.switch(0),'pack','tab')
        self.tabunpack=btn('Mở gói cũ',lambda:self.switch(1),'unpack','tab')
        for n,b in enumerate((self.tabpack,self.tabunpack,self.tabnative)):
            self.tabs.addButton(b,n)
            b.setCheckable(True)
        self.tabnative.setChecked(True)
        self.storage=label('','dim')
        self.storage.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.storage.setMaximumWidth(240)
        self.storage.setMinimumWidth(0)
        self.format_box = DropDown()
        self.format_box.addItem('Gộp 1 tệp RAR', 'rar')
        self.format_box.addItem('Gộp 1 tệp ZIP', 'zip')
        self.format_box.setAccessibleName('Định dạng nén')
        self.format_box.setFixedWidth(150)
        if not rar_bundle.can_create():
            self.format_box.model().item(0).setEnabled(False)
            self.format_box.setCurrentIndex(1)
            self.format_box.setToolTip('Cài WinRAR trên máy gửi nếu muốn tạo RAR.')
        self.format_box.currentIndexChanged.connect(self.update_ui)
        tabs_frame=QFrame()
        tabs_frame.setObjectName('tabs')
        tabs_row=hbox(self.tabnative,self.tabpack,self.tabunpack,gap=2)
        tabs_row.setContentsMargins(3,3,3,3)
        tabs_frame.setLayout(tabs_row)
        self.tab_row = hbox(tabs_frame, 1, self.storage, self.format_box, gap=8)
        col.addLayout(self.tab_row)
        self.pages=QStackedWidget()
        col.addWidget(self.pages,1)
        self.pack=Grid()
        self.unpack=Grid(True)
        self.search=QLineEdit()
        self.search.setPlaceholderText('Tìm tên hoặc thư mục…')
        self.search.setToolTip('Tìm theo tên profile hoặc thư mục (Ctrl+F)')
        self.search.setAccessibleName('Tìm profile')
        self.search.addAction(icon('search','#9cb0c9'),QLineEdit.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.group=DropDown()
        self.group.addItem('Tất cả nhóm','')
        self.group.setFixedWidth(164)
        self.group.setAccessibleName('Lọc theo nhóm')
        self.group.currentTextChanged.connect(self.group.setToolTip)
        self.querytimer=QTimer(self,interval=130,singleShot=True)
        self.querytimer.timeout.connect(self.filter)
        self.search.textChanged.connect(lambda:self.querytimer.start())
        self.group.currentIndexChanged.connect(self.filter)
        self.show_count=label('','dim')
        self.add_btn=btn('Thêm tệp',self.add_dialog,'add')
        self.remove_btn=btn('Gỡ mục đã chọn',self.remove)
        self.remove_btn.setToolTip('Chỉ gỡ các profile đã tích khỏi danh sách, giữ nguyên gói nén trên đĩa')
        self.clear_files=btn('Gỡ tất cả',self.clear_queue,'','light')
        self.clear_files.setToolTip('Giữ nguyên các tệp RAR và ZIP trên đĩa')
        self.mode=DropDown()
        self.mode.addItem('Giải nén ra thư mục','unpack')
        self.mode.addItem('Tạo profile mới trong GPM','gpm')
        self.mode.setMinimumWidth(224)
        self.mode.setAccessibleName('Cách giải nén')
        self.mode.activated.connect(self.choose_mode)
        self.mode.currentIndexChanged.connect(self.update_ui)
        self.controls=[self.tabnative,self.tabpack,self.tabunpack,self.search,self.group,self.reload,self.settings,
                       self.add_btn,self.remove_btn,self.clear_files,self.mode,self.format_box]
        self.empty_titles=[]
        self.empty_texts=[]
        self.stacks=[]
        for n,table in enumerate((self.pack,self.unpack)):
            panel=QWidget()
            self.pages.addWidget(panel)
            page=vbox(panel,0,9)
            select=btn('Chọn tất cả',lambda checked=False,t=table: t.choose_all(True,True),'','light')
            select.setToolTip('Chọn tất cả kết quả đang hiển thị (Ctrl+A trong bảng)')
            clear=btn('Bỏ chọn',lambda checked=False,t=table: t.choose_all(False),'','light')
            clear.setToolTip('Bỏ chọn mọi mục, kể cả các mục đang bị ẩn bởi bộ lọc')
            self.controls.extend([select,clear])
            if not n:
                bar=hbox((self.search,1),self.group,self.show_count,select,clear,gap=8)
            else:
                bar=hbox(self.add_btn,self.remove_btn,self.clear_files,1,select,clear,self.mode,gap=6)
            page.addLayout(bar)
            panel_box=QFrame()
            panel_box.setObjectName('panel')
            inset=vbox(panel_box,1,0)
            stack=QStackedWidget()
            stack.addWidget(table)
            page.addWidget(panel_box,1)
            inset.addWidget(stack,1)
            empty=QWidget()
            filler=vbox(empty,8,6)
            filler.addStretch(1)
            if not compact:
                mark=label('','mark')
                mark.setPixmap(icon('zip' if n else 'pack',ACCENT).pixmap(35,35))
                mark.setFixedSize(46,46)
                mark.setAlignment(Qt.AlignCenter)
                filler.addWidget(mark,0,Qt.AlignCenter)
            title=label('Thêm gói RAR hoặc ZIP' if n else 'Đang tìm GPM-Login…','droptitle')
            desc=label('Kéo thả tệp do GPM Transfer tạo vào đây để chọn profile cần nhập.' if n else 'Ứng dụng đang tìm cổng API và thư mục lưu profile.','dim',True)
            for w in (title,desc):
                w.setAlignment(Qt.AlignCenter)
                filler.addWidget(w)
            if n:
                plus=btn('Chọn tệp nén',self.add_dialog,'add','primary')
                self.controls.append(plus)
                filler.addSpacing(3)
                filler.addLayout(hbox(1,plus,1))
            filler.addStretch(1)
            self.empty_titles.append(title)
            self.empty_texts.append(desc)
            stack.addWidget(empty)
            stack.setCurrentIndex(1)
            self.stacks.append(stack)
            table.changed.connect(self.update_ui)
        self.native = NativePanel()
        self.native.export_btn.clicked.connect(self.prepare_native)
        self.native.restore_btn.clicked.connect(self.restore_native)
        self.native.import_btn.clicked.connect(self.begin_import)
        self.native.check_btn.clicked.connect(self.check_import)
        self.native.finish_btn.clicked.connect(self.finish_import)
        self.native.cancel_btn.clicked.connect(self.stop)
        self.pages.addWidget(self.native)
        self.pages.setCurrentIndex(NATIVE)
        self.place=label('Nơi lưu','strong')
        self.path=QLineEdit()
        self.place.setBuddy(self.path)
        self.path.setAccessibleName('Thư mục đích')
        self.path.setClearButtonEnabled(True)
        self.pick=btn('Chọn thư mục',lambda:pick_dir(self,self.path),'folder')
        self.open_btn=btn('',self.open_output,'open')
        self.open_btn.setToolTip('Mở thư mục kết quả')
        self.open_btn.setAccessibleName('Mở thư mục kết quả')
        self.open_btn.setFixedWidth(36)
        self.count=label('Đã chọn 0','count')
        self.go=btn('Nén đã chọn',self.run_selected,'pack','primary')
        self.go.setMinimumWidth(157)
        self.stop_btn=btn('Dừng',self.stop,'','danger')
        self.stop_btn.hide()
        col.addLayout(hbox(self.place,(self.path,1),self.pick,self.open_btn,self.count,self.go,self.stop_btn,gap=8))
        self.hint=label('','dim',True)
        col.addWidget(self.hint)
        self.package_bar = QFrame()
        self.package_bar.setObjectName('result')
        self.package_name = label('', 'strong')
        self.package_name.setMinimumWidth(80)
        self.reveal_btn = btn('Hiện tệp đã nén', self.reveal_package, 'folder')
        self.reveal_btn.setToolTip('Mở thư mục và chọn sẵn tệp vừa nén')
        self.copy_btn = btn('Sao chép tệp', self.copy_package, 'copy', 'primary')
        self.copy_btn.setToolTip('Sao chép tệp để dán bằng Ctrl+V vào thư mục hoặc ứng dụng khác')
        bar = hbox((self.package_name,1),self.reveal_btn,self.copy_btn,gap=8)
        bar.setContentsMargins(12,5,6,5)
        self.package_bar.setLayout(bar)
        col.addWidget(self.package_bar)
        self.progress=QProgressBar()
        self.progress.setRange(0,1000)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        col.addWidget(self.progress)
        self.message=label('Sẵn sàng','info')
        self.message.setMinimumWidth(150)
        self.details=btn('Xem kết quả',self.show_report,'','light')
        self.details.setFixedHeight(26)
        self.details.setStyleSheet('min-height:24px')
        self.details.setEnabled(False)
        self.auto_updates = self.prefs.value('autoUpdates', True, bool)
        self.pending_update = None
        self.update_cancel = Event()
        self.update_events = SimpleQueue()
        self.update_timer = QTimer(self, interval=150)
        self.update_timer.timeout.connect(self.poll_updates)
        self.update_btn = btn('', self.update_clicked, '', 'light')
        self.update_btn.setFixedHeight(26)
        self.update_btn.setStyleSheet('min-height:24px')
        self.update_idle()
        self.footer = hbox((self.message,1), self.details, gap=5)
        col.addLayout(self.footer)
        docs=Path(QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation) or Path.home())
        self.paths=[self.prefs.value('out'+str(n),str(docs/'GPM Transfer'/sub),str) for n,sub in enumerate(('Packages','Profiles'))]
        self.path.setText(self.paths[0])
        self.path.textEdited.connect(self.update_ui)
        self.path.textChanged.connect(self.path_changed)
        self.path.setCursorPosition(0)
        self.initializing=False
        self.update_ui()
        QShortcut(QKeySequence('F5'),self,activated=self.connect_gpm)
        QShortcut(QKeySequence('F1'),self,activated=self.help)
        QShortcut(QKeySequence('Ctrl+F'),self,activated=self.focus_search)
        if start:
            self.check_updates()
            self.connect_gpm()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'pages'):
            self.update_storage()

    def update_storage(self):
        show = self.pages.currentIndex() == 1 or (self.pages.currentIndex() == 0 and self.width() >= 930)
        self.storage.setVisible(show)
        root = self.state.root if self.state else None
        self.storage.setToolTip(str(root) if root else '')
        if not root:
            self.storage.setText('Chưa xác định được thư mục GPM' if self.state else '')
            return
        prefix = 'Thư mục GPM    '
        metrics = self.storage.fontMetrics()
        width = self.storage.maximumWidth() - metrics.horizontalAdvance(prefix) - 6
        self.storage.setText(prefix + metrics.elidedText(str(root), Qt.ElideMiddle, max(1, width)))

    def current_package(self):
        path = self.last_package
        if self.worker or not path or self.action() != 'pack':
            return None
        if not path.is_file() or path.is_symlink():
            self.last_package = None
            self.update_ui()
            self.say('Không tìm thấy tệp vừa nén. Kiểm tra lại nơi lưu.')
            return None
        return path

    def reveal_package(self):
        path = self.current_package()
        if not path:
            return
        try:
            if select_in_explorer(path):
                return
        except (AttributeError, OSError):
            pass
        if QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent))):
            self.say(f'Tìm tệp {path.name} trong thư mục vừa mở.')
        else:
            self.say('Không mở được thư mục. Bấm Xem kết quả để xem đường dẫn.')

    def copy_package(self):
        path = self.current_package()
        if not path:
            return
        urls = [QUrl.fromLocalFile(str(path))]
        data = QMimeData()
        data.setUrls(urls)
        clipboard = QApplication.clipboard()
        clipboard.setMimeData(data)
        saved = clipboard.mimeData()
        if saved is not None and saved.urls() == urls:
            self.say('Đã sao chép tệp. Nhấn Ctrl+V ở nơi bạn muốn dán.')
        else:
            self.say('Chưa sao chép được. Bấm Hiện tệp đã nén để chọn tệp.')

    def choose_mode(self, *_):
        self.mode_chosen = True

    def update_idle(self):
        self.update_btn.setText(f'v{VERSION}  ·  Cập nhật')
        self.update_btn.setToolTip('Kiểm tra phiên bản mới trên GitHub')
        self.update_btn.setEnabled(True)

    def update_clicked(self):
        if not self.pending_update:
            self.check_updates(manual=True)
        elif not getattr(sys, 'frozen', False):
            QDesktopServices.openUrl(QUrl(updater.RELEASES + '/latest'))
        elif self.worker:
            self.say('Hãy chờ thao tác hiện tại hoàn tất trước khi cập nhật.')
        elif self.confirm(f'Cài GPM Transfer v{self.pending_update.version}?',
                          'Ứng dụng sẽ đóng và mở lại. Các lựa chọn trong danh sách sẽ được đặt lại.',
                          'Cài và mở lại'):
            self.apply_update(restart=True)

    def check_updates(self, manual=False):
        if self.update_timer.isActive() or self.pending_update:
            return
        if not manual and (not self.auto_updates or not getattr(sys, 'frozen', False)):
            return
        self.update_btn.setText('Đang kiểm tra…')
        self.update_btn.setEnabled(False)
        self.update_manual = manual
        self.update_cancel = Event()
        events, cancel = self.update_events, self.update_cancel

        # No Qt objects in this thread. A slow network must never hold up exit
        # or occupy the worker that processes local archives.
        def check():
            try:
                release = updater.check_and_download(events.put, cancel.is_set)
                events.put(('done', release))
            except updater.UpdateError as exc:
                events.put(('error', str(exc)))
            except Exception:
                events.put(('error', 'Chưa kiểm tra được bản cập nhật. Vui lòng thử lại.'))

        self.update_timer.start()
        Thread(target=check, daemon=True, name='release-check').start()

    def poll_updates(self):
        while not self.update_events.empty():
            event = self.update_events.get_nowait()
            if isinstance(event, int):
                self.update_btn.setText(f'Đang tải {event}%')
                continue
            self.update_timer.stop()
            self.update_idle()
            state, value = event
            if self.update_cancel.is_set():
                return
            if state == 'error':
                self.update_btn.setToolTip(value)
                if self.update_manual:
                    self.warn(value)
            elif value is None:
                self.update_btn.setToolTip('Bạn đang dùng phiên bản mới nhất.')
                if self.update_manual:
                    self.update_btn.setText(f'v{VERSION}  ·  Mới nhất')
            else:
                self.pending_update = value
                frozen = getattr(sys, 'frozen', False)
                self.update_btn.setText(('Cài' if frozen else 'Tải') + f' v{value.version}')
                self.update_btn.setToolTip('Bấm để cài và mở lại ứng dụng.' if frozen else 'Xem trên GitHub')
                if self.update_manual and frozen and not self.worker and not QApplication.activeModalWidget():
                    self.update_clicked()

    def apply_update(self, restart):
        if self.worker or not self.pending_update:
            return
        try:
            updater.install(self.pending_update, restart)
        except (updater.UpdateError, OSError) as exc:
            self.pending_update = None
            self.update_idle()
            self.warn(f'Không thể cài bản mới. {exc}')
            return
        self.pending_update = None
        if restart:
            self.close()

    @property
    def table(self):
        if self.pages.currentIndex() == NATIVE:
            return self.native.table
        return self.unpack if self.pages.currentIndex() == 1 else self.pack

    def action(self):
        if self.pages.currentIndex() == NATIVE:
            return 'native'
        return self.mode.currentData() if self.pages.currentIndex() else 'pack'

    def prepare_native(self):
        state = self.native_state
        if self.worker or not state or self.import_watch or self.action() != 'native':
            return
        selected = self.native.selected_profiles()
        target = self.native.target.currentData()
        label = native_gpm.empty_groups(state).get(target)
        if not selected or not label:
            return
        hidden = sum(self.table.isRowHidden(self.table.bykey[p.id]) for p in selected)
        detail = (f'Có {hidden} profile đã chọn đang ẩn do bộ lọc.\n\n' if hidden else '')
        detail += ('Tool sẽ lưu nhóm gốc rồi chuyển các profile đã chọn sang nhóm tạm trong GPM. '
                   'Đừng đổi nhóm trong lúc đồng bộ. Chờ kiểm tra xong trước khi xuất ZIP. '
                   'Khi xuất xong hoặc hủy, bấm “Trả về nhóm gốc”.')
        if not self.confirm(f'Chuyển {len(selected)} profile vào nhóm “{label}” trong GPM?',
                            detail, 'Đồng bộ để nén'):
            return

        def prepared(result):
            self.state = None  # Another tab may have cached the old groups.
            self.native_loaded(result, verified=True)

        self._group_job(lambda w: native_gpm.prepare_export(
            state, selected, target, self.group_journal, w.message.emit, w.stop.is_set), prepared)

    def restore_native(self):
        state = self.native_state
        if self.worker or not state or self.action() != 'native':
            return
        try:
            plan = native_gpm.read_plan(self.group_journal)
        except GpmError as exc:
            self.warn(str(exc))
            return
        if not plan or plan.port != state.port or plan != self.displayed_plan:
            self.say('Lô hoặc cổng GPM đã thay đổi. Bấm Tải lại để kiểm tra trước khi trả nhóm.')
            return
        if not self.confirm(f'Trả về nhóm gốc cho lô {len(plan.origins)} profile?',
                f'Chỉ tiếp tục khi GPM đã xuất xong ZIP hoặc bạn đã hủy xuất. '
                f'Tool chỉ chuyển lại các profile của lô này còn trong nhóm “{plan.label}”.',
                'Trả về nhóm gốc'):
            return

        def restored(result):
            self.state = None
            self.native_loaded(result)
            self.say(f'Đã xác nhận {len(plan.origins)} profile ở đúng nhóm gốc trong GPM.')

        self._group_job(lambda w: native_gpm.restore_export(
            state, self.group_journal, w.message.emit, w.stop.is_set, expected=plan), restored)

    def _group_job(self, task, handler):
        def failed(error):
            self.state = None
            if self.group_journal.exists():
                try:
                    self.displayed_plan = native_gpm.read_plan(self.group_journal)
                except GpmError:
                    self.displayed_plan = None
                if self.displayed_plan:
                    self.native.set_mode('pending', f'Chưa hoàn tất · Nhóm “{self.displayed_plan.label}”')
                    error += '\nBấm “Trả về nhóm gốc” để đối chiếu và khôi phục.'
                error += f'\nTệp khôi phục nhóm lưu tại {self.group_journal}'
            self.native.set_message(error, True)
            self.warn(error)

        self.native.cancel_btn.setEnabled(True)
        self.native.cancel_btn.show()
        self.job(task, handler, failed, can_cancel=False)

    def begin_import(self):
        state = self.native_state
        if self.worker or not state or self.import_watch or self.action() != 'native':
            return
        expected, ok = QInputDialog.getInt(self, 'Theo dõi nhập ZIP',
            'Số profile trong ZIP\nChờ tool ghi nhận danh sách trước khi nhập trong GPM.\n'
            'Tránh tạo profile khác trong lúc theo dõi.', 1, 1, 1000000)
        if not ok:
            return

        def started(fresh):
            self.import_watch = native_gpm.ImportWatch.begin(fresh, expected)
            self._show_import(fresh)
            self.import_timer.start()

        self.say('Đang ghi nhận danh sách trước khi nhập. Vui lòng chờ…')
        self.job(lambda w: discover_profiles(state.port), started, self.native_disconnected, can_cancel=False)

    def check_import(self):
        watch = self.import_watch
        if self.worker or not watch or self.action() != 'native' or QApplication.activeModalWidget():
            return

        def failed(error):
            self.import_offline = True
            self.connection_badge(None)
            self.native.set_message('Chưa đọc được GPM, sẽ tự kiểm tra lại. ' + error, True)

        self.job(lambda w: discover_profiles(watch.port), self._show_import, failed, can_cancel=False)

    def _show_import(self, state):
        self.import_offline = False
        added, removed = self.import_watch.compare(state)
        expected = self.import_watch.expected
        self.native_state = state
        self.connection_badge(state)
        if [e.data for e in self.native.table.entries] != added:
            self.native.populate(added)
        n = len(added)
        self.native.set_mode('watch', f'{n} / {expected} profile mới trong GPM')
        if removed:
            self.native.set_message(f'Có {removed} ID cũ biến mất. Kiểm tra đúng kho GPM trước khi đối chiếu.', True)
        elif n > expected:
            self.native.set_message(f'Dư {n - expected} ID mới. Kiểm tra các profile khác được tạo cùng lúc.', True)
        elif n == expected:
            self.say('Đủ số ID mới dự kiến. Đối chiếu tên với lô đã gửi rồi bấm “Kết thúc”.')
        elif n:
            self.say(f'Còn thiếu {expected - n} ID mới. Đang theo dõi GPM…')
        else:
            self.native.empty.setText('Đã ghi nhận danh sách ban đầu. Đang chờ profile mới…')
            self.say('Trong GPM, chọn Import → From ZIP file → nhóm đích → Local → Import rồi chọn ZIP.')

    def finish_import(self):
        if self.worker or not self.import_watch:
            return
        watch = self.import_watch
        self.import_timer.stop()
        self.import_watch = None
        self.state = None
        added, removed = watch.compare(self.native_state)
        note = f'Đã dừng theo dõi. Lần kiểm tra cuối ghi nhận {len(added)}/{watch.expected} ID mới.'
        if self.import_offline:
            self.native_disconnected(note + ' Mất kết nối GPM. Bấm Tải lại.')
            return
        self.native_loaded(self.native_state)
        if removed:
            note += f' Có {removed} ID cũ biến mất.'
        self.native.set_message(note, bool(removed or len(added) != watch.expected))

    def focus_search(self):
        if not self.worker:
            if self.pages.currentIndex() == 1:
                self.switch(NATIVE)
            search = self.native.search if self.action() == 'native' else self.search
            search.setFocus()
            search.selectAll()

    def switch(self, n, *, load=True):
        if self.worker:
            return
        if self.import_watch and n != NATIVE:
            self.tabnative.setChecked(True)
            self.say('Bấm “Kết thúc” để dừng theo dõi nhập ZIP trước khi chuyển thẻ.')
            return
        self.pages.setCurrentIndex(n)
        self.tabs.button(n).setChecked(True)
        state = self.native_state if n == NATIVE else self.state
        self.connection_badge(state)
        self.update_ui()
        if n in (0, NATIVE) and load and state is None:
            self.connect_gpm()

    def path_changed(self):
        if not self.initializing and self.action() in ('pack','unpack') and not self.path.isReadOnly():
            self.paths[self.pages.currentIndex()]=self.path.text().strip()
            self.go.setEnabled(not self.worker and bool(self.table.selected()) and bool(self.path.text().strip()))

    def update_ui(self,*args):
        if self.initializing:
            return
        n=self.pages.currentIndex()
        a=self.action()
        native = n == NATIVE
        # Use the free space beside the tabs on the native page, leaving one feedback line.
        update_row = self.tab_row if native else self.footer
        if update_row.indexOf(self.update_btn) < 0:
            update_row.addWidget(self.update_btn)
        for item in (self.place, self.path, self.open_btn,
                     self.count, self.details, self.message, self.progress):
            item.setVisible(not native)
        self.update_storage()
        if native:
            for item in (self.pick, self.go, self.stop_btn, self.hint, self.package_bar, self.format_box):
                item.hide()
            return
        self.go.setVisible(self.stop_btn.isHidden())
        to_gpm=a=='gpm'
        linked=bool(self.state and self.state.root)
        busy=self.worker is not None
        grid=self.table
        shown=sum(not grid.isRowHidden(i) for i in range(grid.rowCount()))
        selected=grid.selected()
        self.count.setText(f'Đã chọn {len(selected):,}'.replace(',','.'))
        self.count.setToolTip('Gồm cả profile đã chọn trước khi lọc')
        self.stacks[n].setCurrentIndex(0 if shown else 1)
        if n==0:
            self.show_count.setText(f'{shown:,} / {grid.rowCount():,} profile'.replace(',','.'))
            if grid.entries and not shown:
                self.empty_titles[0].setText('Không có kết quả')
                self.empty_texts[0].setText('Thử tên khác hoặc chọn Tất cả nhóm.')
        self.format_box.setVisible(n == 0)
        show_package = n == 0 and self.last_package is not None and not busy and not selected
        self.package_bar.setVisible(show_package)
        self.hint.setVisible(not show_package)
        self.go.setText({'pack':'  Nén đã chọn','unpack':'  Giải nén','gpm':'  Tạo trong GPM'}[a])
        self.go.setIcon(icon('pack' if not n else 'unpack','#0d2d27'))
        self.place.setText({'pack':'Nơi lưu','unpack':'Giải nén vào','gpm':'Dữ liệu GPM'}[a])
        self.path.blockSignals(True)
        self.path.setReadOnly(to_gpm)
        self.path.setClearButtonEnabled(not to_gpm)
        text=(str(self.state.root) if linked else 'Chưa tìm thấy thư mục GPM') if to_gpm else self.paths[n]
        if self.path.text()!=text:
            self.path.setText(text)
            self.path.setCursorPosition(0)
        self.path.setToolTip(text)
        self.path.blockSignals(False)
        self.pick.setVisible(not to_gpm)
        self.path.setEnabled(not busy)
        self.pick.setEnabled(not busy)
        self.open_btn.setEnabled((linked or not to_gpm) and not busy)
        self.go.setEnabled(not busy and bool(selected) and (linked if to_gpm else bool(text)))
        self.remove_btn.setEnabled(not busy and bool(self.unpack.selected()))
        self.clear_files.setEnabled(not busy and bool(self.unpack.entries))
        self.hint.setText({
            'pack':'Chỉ nén dấu trang, từ điển và thông tin cơ bản. Để xuất ZIP trong GPM-Login, chọn “Chuyển bằng GPM”.',
            'unpack':'Với ZIP do GPM xuất, chọn “Chuyển bằng GPM” rồi “Theo dõi nhập ZIP” trước khi nhập trong GPM-Login.',
            'gpm':('GPM sẽ cấp thư mục cho từng profile mới. Tên trùng được thêm số. Hãy đặt lại proxy và đăng nhập.'
                   if linked else 'Hãy mở GPM-Login rồi bấm Tải lại. Nếu cần, chọn thư mục lưu profile trong Thiết lập.')
        }[a])
        if n == 1 and any(not e.enabled and e.data[1] is not None for e in grid.entries):
            self.hint.setText('Mục 0 B không có dữ liệu để nhập. Để xuất ZIP trong GPM-Login, chọn “Chuyển bằng GPM”.')

    def filter(self,*args):
        self.pack.filter_rows(self.search.text(),self.group.currentData() or '')

    def configure(self):
        if self.import_watch:
            self.say('Hãy kết thúc theo dõi nhập ZIP trước khi đổi thiết lập.')
            return
        dialog=Settings(self,self.port,self.root,self.state or self.native_state)
        if dialog.exec()==QDialog.Accepted:
            enabled = dialog.auto_update.isChecked()
            if enabled != self.auto_updates:
                self.auto_updates = enabled
                self.prefs.setValue('autoUpdates', enabled)
                if not enabled:
                    self.update_cancel.set()
                    self.update_timer.stop()
                    # A cancelled download may still post events to its old queue.
                    self.update_events = SimpleQueue()
                    self.pending_update = None
                    self.update_idle()
            if not dialog.rediscover and (self.port, self.root) == (dialog.port.text().strip(), dialog.root.text().strip()):
                return
            self.port=dialog.port.text().strip()
            self.root=dialog.root.text().strip()
            self.prefs.setValue('port',self.port)
            self.prefs.setValue('root',self.root)
            self.state = self.native_state = None
            self.pack.populate([])
            self.native.populate([])
            self.native.set_message('')
            self.group.clear()
            self.group.addItem('Tất cả nhóm', '')
            self.connect_gpm()

    def help(self):
        text=Path(__file__).with_name('HUONG_DAN.txt').read_text(encoding='utf-8-sig')
        Notes(self,'Hướng dẫn chuyển profile',text).exec()

    def show_report(self):
        Notes(self,'Kết quả gần nhất','\n\n'.join(self.report)).exec()

    def say(self, text):
        if self.action() == 'native':
            self.native.set_message(text)
            return
        self.message.setToolTip(text)
        self.message.setText(self.message.fontMetrics().elidedText(text,Qt.ElideMiddle,max(150,self.width()-340)))

    def job(self, task, handler, error=None, can_cancel=True):
        if self.worker:
            return
        w=Worker(task,self)
        self.worker=w
        self.handler=handler
        self.on_error=error
        for item in self.controls:
            item.setEnabled(False)
        self.native.set_busy(True)
        self.pack.blocked=self.unpack.blocked=True
        self.stop_btn.setVisible(can_cancel)
        self.stop_btn.setEnabled(True)
        self.go.setVisible(not can_cancel)
        self.progress.setRange(0,0)
        self.update_ui()
        self.waiting=None
        self.problem=None
        w.message.connect(self.say)
        w.result.connect(self.receive)
        w.failure.connect(self.fault)
        w.stage.connect(self.table.status)
        w.progress.connect(self.set_progress)
        w.finished.connect(self.job_done)
        w.start()

    def receive(self,result):
        self.waiting=result

    def fault(self,error):
        self.problem=error

    def set_progress(self,amount,text):
        self.progress.setRange(0,1000)
        self.progress.setValue(amount)
        self.say(text)

    def job_done(self):
        w=self.worker
        self.worker=None
        w.deleteLater()
        self.pack.blocked=self.unpack.blocked=False
        self.progress.setRange(0,1000)
        self.progress.setValue(0)
        self.go.setVisible(self.action() != 'native')
        self.stop_btn.hide()
        for item in self.controls:
            item.setEnabled(True)
        self.native.set_busy(False)
        if self.problem:
            if self.on_error:
                self.on_error(self.problem)
            else:
                self.say(self.problem)
                self.report=[self.problem]
                self.details.setEnabled(True)
                self.warn(self.problem)
        else:
            self.handler(self.waiting)
        self.handler=self.on_error=self.waiting=None
        self.update_ui()

    def stop(self):
        if self.worker:
            self.worker.stop.set()
            self.stop_btn.setEnabled(False)
            self.native.cancel_btn.setEnabled(False)
            self.say('Đang dừng an toàn…')

    def connect_gpm(self):
        if self.worker:
            return
        if self.action() == 'native' and self.import_watch:
            self.check_import()
            return
        self.set_badge(False, 'Đang kết nối…')
        if self.action() == 'native':
            self.say('Đang tải danh sách profile từ GPM-Login…')

            def load(w):
                state = discover_profiles(int(self.port) if self.port else None, w.message.emit)
                plan = native_gpm.read_plan(self.group_journal)
                verified = False
                if plan and plan.matches(state):
                    try:
                        verified = group_members(state.port, plan.target) == plan.origins.keys()
                    except GpmError:
                        pass  # Returning to original groups remains possible.
                return state, verified

            self.job(load, lambda result: self.native_loaded(*result), self.native_disconnected, can_cancel=False)
            return
        self.say('Đang tìm API và thư mục GPM…')
        self.job(lambda w:read_gpm(w,int(self.port) if self.port else None,Path(self.root) if self.root else None),
                 self.loaded,self.disconnected,False)

    def native_loaded(self, state, verified=False):
        self.native_state = state
        self.connection_badge(state)
        self.native.populate(state.profiles)
        targets = native_gpm.empty_groups(state)
        self.native.set_targets(targets, True)
        try:
            plan = native_gpm.read_plan(self.group_journal)
        except GpmError as exc:
            self.native_disconnected(str(exc))
            return
        self.displayed_plan = plan
        if plan:
            self.native.set_mode('pending', f'Nhóm tạm “{plan.label}”  ·  {len(plan.origins)} profile')
            if plan.port != state.port:
                self.native.restore_btn.setEnabled(False)
                self.native.set_message(f'Bản khôi phục ở cổng {plan.port}. Kiểm tra cổng trong Thiết lập.', True)
            elif verified and plan.matches(state):
                self.native.group.setCurrentText(plan.label)
                self.say(f'Đã khớp từng ID. Trong GPM, tải lại, lọc nhóm tạm và chọn đúng {len(plan.origins)} profile → Export profiles.')
            else:
                self.native.set_message('Chưa xác nhận đúng nhóm tạm. Hãy trả về nhóm gốc trước khi đồng bộ lại.', True)
            return
        self.native.set_mode('idle')
        if not state.profiles:
            self.say('Bấm “Theo dõi nhập ZIP” trước khi nhập tệp trong GPM-Login.')
        elif not targets:
            self.say('Để nén, tạo một nhóm trống riêng trong GPM rồi nhấn F5. Không dùng nhóm All.')
        else:
            self.say('Chọn profile và nhóm tạm để nén. Trên máy nhận, bấm “Theo dõi nhập ZIP” trước khi nhập.')

    def native_disconnected(self, error):
        self.native_state = None
        self.displayed_plan = None
        self.connection_badge(None)
        self.native.populate([])
        self.native.set_targets({}, False)
        self.native.set_mode('idle')
        self.native.set_message(error, True)

    def connection_badge(self, state):
        self.set_badge(bool(state), f'●  Đã kết nối   ·   {state.port}' if state else 'Chưa kết nối GPM')

    def set_badge(self,ok,caption):
        self.indicator.setText(caption)
        self.indicator.setObjectName('link' if ok else 'offline')
        self.indicator.style().unpolish(self.indicator)
        self.indicator.style().polish(self.indicator)

    def disconnected(self, error):
        self.state=None
        if not self.mode_chosen:
            self.mode.setCurrentIndex(0)
        self.connection_badge(None)
        self.storage.setText('')
        self.empty_titles[0].setText('Chưa kết nối được GPM-Login')
        self.empty_texts[0].setText(error+'\nBạn vẫn có thể giải nén ra thư mục khi ngoại tuyến.')
        self.pack.populate([])
        self.group.clear()
        self.group.addItem('Tất cả nhóm','')
        self.say(error)

    def loaded(self,result):
        self.state,statuses=result
        s=self.state
        if not s.root or not self.mode_chosen:
            self.mode.setCurrentIndex(0)
        self.connection_badge(s)
        previous={e.key for e in self.pack.selected()}
        current=self.group.currentData()
        self.group.blockSignals(True)
        self.group.clear()
        self.group.addItem('Tất cả nhóm','')
        groups=sorted({p.group or 'Chưa có nhóm' for p in s.profiles},key=str.casefold)
        for g in groups:
            self.group.addItem(g,g)
        self.group.setCurrentIndex(max(0,self.group.findData(current)))
        self.group.blockSignals(False)
        entries=[]
        for p in s.profiles:
            location,st=statuses[p.id]
            ready=st=='Sẵn sàng'
            detail = str(location) if location else 'Không có thư mục trên máy này. Kiểm tra Thiết lập.'
            if st == transfer.NO_FILES:
                detail += '\nĐã tìm thấy thư mục nhưng không có dấu trang hoặc từ điển có dữ liệu.'
            elif st == transfer.UNREADABLE:
                detail += '\nKhông thể kiểm tra tệp. Kiểm tra quyền đọc và các liên kết trong thư mục.'
            pic='chrome' if p.browser.casefold() in ('chrome','chromium') else 'browser'
            version=(p.browser+' '+p.version.split('.')[0]).strip() or '—'
            entries.append(Entry(p.id,[p.name,version,p.group or 'Chưa có nhóm',
                Path(p.folder).name if p.folder else '—',st],p,
                detail,
                ready,ready and p.id in previous,pic))
        self.pack.populate(entries)
        self.filter()
        self.empty_titles[0].setText('Chưa có profile trong GPM' if not entries else 'Không có kết quả')
        if not entries:
            self.empty_texts[0].setText('Để nhập ZIP của GPM-Login, mở mục “Chuyển bằng GPM”.')
        found=sum(bool(v[0]) for v in statuses.values())
        if s.root:
            ready_count = sum(e.enabled for e in entries)
            self.say(f'Tìm thấy {found:,}/{len(entries):,} thư mục  ·  {ready_count:,} profile có thể nén.'.replace(',','.'))
        else:
            self.say('Chưa dò được thư mục. Bấm Thiết lập và chọn thư mục chứa profile_data.db.')

    def add_dialog(self):
        paths,_=QFileDialog.getOpenFileNames(self,'Thêm gói profile',self.paths[0],'Gói GPM Transfer (*.rar *.zip)')
        self.add_files([Path(p) for p in paths])

    def add_files(self,paths):
        if not paths or self.worker:
            return
        self.switch(1)
        existing={e.data[0] for e in self.unpack.entries if e.enabled}
        files=list(dict.fromkeys(p for p in paths if p not in existing))
        if not files:
            self.say('Các tệp này đã có trong danh sách.')
            return
        self.unpack.populate([e for e in self.unpack.entries if e.data[0] not in files])
        self.job(lambda w:load_files(w,files),self.files_ready)

    def files_ready(self,entries):
        self.unpack.populate(self.unpack.entries+entries)
        errors=[f'{e.values[0]}  ·  {e.values[-1]}\n{e.detail}' for e in entries if not e.enabled]
        empty = sum(not e.enabled and e.data[1] is not None for e in entries)
        message = f'{len(entries)-len(errors)} profile có thể nhập'
        if empty:
            message += f'  ·  {empty} mục không có dữ liệu phù hợp'
        if len(errors) > empty:
            message += f'  ·  {len(errors)-empty} tệp lỗi'
        self.say(message)
        if errors:
            self.report=errors
            self.details.setEnabled(True)

    def remove(self):
        self.unpack.populate([e for e in self.unpack.entries if not e.selected])
        self.say('Đã bỏ các mục đã chọn khỏi danh sách. Tệp nén trên đĩa vẫn còn.')

    def clear_queue(self):
        self.unpack.populate([])
        self.say('Đã xóa danh sách. Tệp nén trên đĩa vẫn còn.')

    def dragEnterEvent(self, event):
        if self.action() == 'native':
            self.native.set_message('Nhập ZIP trong GPM-Login bằng Import → From ZIP file. Với gói của GPM Transfer, chọn “Mở gói cũ”.')
            event.ignore()
            return
        if not self.worker and any(u.isLocalFile() and u.toLocalFile().lower().endswith(('.zip','.rar')) for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self,event):
        if self.action() == 'native':
            event.ignore()
            return
        if not self.worker:
            paths=[Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile() and u.toLocalFile().lower().endswith(('.zip','.rar'))]
            self.add_files(paths)
            event.acceptProposedAction()

    def open_output(self):
        folder=Path(self.path.text().strip())
        if not folder.is_dir():
            self.say('Thư mục sẽ được tạo khi bạn bắt đầu thao tác.')
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def warn(self,text):
        dialog=QMessageBox(self)
        dialog.setTextFormat(Qt.PlainText)
        dialog.setWindowTitle('GPM Transfer')
        dialog.setText(text)
        dialog.setIcon(QMessageBox.Warning)
        dialog.exec()

    def confirm(self,question,details,action):
        box=QMessageBox(self)
        box.setWindowTitle('Xác nhận')
        box.setTextFormat(Qt.PlainText)
        box.setText(question)
        box.setInformativeText(details)
        yes=box.addButton(action,QMessageBox.AcceptRole)
        no=box.addButton('Hủy',QMessageBox.RejectRole)
        box.setDefaultButton(no)
        box.exec()
        return box.clickedButton()==yes

    def run_selected(self):
        if self.action() == 'native':
            return
        entries=self.table.selected()
        if not entries or self.worker:
            return
        a=self.action()
        output=Path(self.path.text().strip())
        if not output.is_absolute():
            self.warn('Hãy chọn đường dẫn đầy đủ đến thư mục đích.')
            return
        if a=='gpm':
            if not self.state or not self.state.root:
                self.warn('Chưa xác định được thư mục lưu profile của GPM.')
                return
            target=f'{self.state.root}'
            if not self.confirm(f'Tạo {len(entries)} profile mới trong GPM?',
                f'Thư mục đích  •  {target}\n\nChỉ nhập gói đáng tin cậy. Mỗi profile sẽ được đăng ký và lưu vào thư mục GPM cấp. Tên trùng sẽ được thêm số. Hãy giữ gói gốc.', 'Tạo profile'):
                return
        else:
            self.prefs.setValue('out'+str(self.pages.currentIndex()),str(output))
            hidden=sum(self.table.isRowHidden(self.table.bykey[e.key]) for e in entries)
            if (hidden or len(entries) >= 20) and not self.confirm(f'Xử lý {len(entries)} mục đã chọn?',
                         f'Có {hidden} mục nằm ngoài bộ lọc hiện tại.\nNơi lưu  •  {output}', 'Tiếp tục'):
                return
        self.report=[]
        self.details.setEnabled(False)
        if a == 'pack':
            self.last_package = None
        kind = self.format_box.currentData()
        self.job(lambda w:batch(w,entries,a,self.state,output,kind),self.finished_transfer)

    def finished_transfer(self,result):
        done,failed,total,self.report,package=result
        if package:
            self.last_package = package
            self.package_name.setText(package.name)
            self.package_name.setToolTip(str(package))
        self.progress.setValue(int(1000*(done+failed)/total))
        self.details.setEnabled(bool(self.report))
        remaining=total-done-failed
        note=f'Hoàn tất {done}/{total}' if not remaining else f'Đã dừng  ·  Hoàn tất {done}/{total}'
        if failed:
            note+=f'  ·  {failed} lỗi. Xem kết quả để biết chi tiết.'
        if package:
            note+='  ·  Tệp chưa mã hóa. Chỉ gửi qua kênh tin cậy.'
        if self.action()=='gpm' and done:
            note+='  ·  Bấm Tải lại để xem profile mới.'
        self.say(note)
        for row,entry in enumerate(self.table.entries):
            if entry.selected and entry.values[-1] in ('Đã tạo mới','Đã nén','Đã giải nén'):
                self.table.choose(row,False)
        self.table.refresh()

    def closeEvent(self,event):
        if self.worker:
            event.ignore()
            self.stop()
            self.say('Đang kết thúc thao tác. Bạn có thể đóng cửa sổ khi hoàn tất.')
            return
        self.update_cancel.set()
        self.import_timer.stop()
        self.update_timer.stop()
        self.prefs.sync()
        if self.auto_updates and self.pending_update and getattr(sys, 'frozen', False):
            self.apply_update(restart=False)
        super().closeEvent(event)


def create_app():
    app=QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName('GPM Transfer')
    app.setApplicationVersion(VERSION)
    app.setStyle('Fusion')
    app.setStyleSheet(STYLE)
    app.setWindowIcon(icon('box'))
    return app


def self_test():
    """Check the packaged GUI and bundled files without touching real profiles."""
    import tempfile
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    app = create_app()
    with tempfile.TemporaryDirectory() as sandbox:
        prefs = QSettings(str(Path(sandbox) / 'prefs.ini'), QSettings.IniFormat)
        window = MainWindow(start=False, prefs=prefs)
        window.show()
        app.processEvents()
        valid = window.action() == 'native' and window.native.export_btn.isVisible() and window.native.import_btn.isVisible()
        window.switch(1)
        app.processEvents()
        valid = valid and window.pages.currentIndex() == 1 and window.mode.isVisible()
        for filename in ('HUONG_DAN.txt', 'THIRD_PARTY_NOTICES.txt', 'UpdateHelper.exe'):
            if getattr(sys, 'frozen', False) and not Path(__file__).with_name(filename).is_file():
                return 2
        if not Path(updater.certifi.where()).is_file():
            return 3
        # Check the local archive and result controls without touching the clipboard.
        root = Path(sandbox)
        source = root / 'sample'
        source.mkdir()
        (source / 'Bookmarks').write_bytes(b'GPM Transfer self-test')
        package = archive.pack(source, root / 'out', {'name':'Example'}, lambda *_: None, lambda: False)
        window.switch(0, load=False)
        window.finished_transfer((1, 0, 1, ['Example'], package))
        app.processEvents()
        valid = valid and window.copy_btn.isVisible() and window.reveal_btn.isVisible()
        window.close()
        if profile_bundle.inspect_file(package)[0]['files'] != 1:
            return 4
        return 0 if valid else 1


if __name__=='__main__':
    if sys.argv[1:] == ['--self-test']:
        sys.exit(self_test())
    app=create_app()
    window=MainWindow()
    window.show()
    sys.exit(app.exec())

