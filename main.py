"""Local GPM transfers with optional software updates from GitHub Releases."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from threading import Event, Thread
from queue import SimpleQueue

from PySide6.QtCore import Qt, QThread, Signal, QSettings, QTimer, QUrl, QStandardPaths
from PySide6.QtGui import QDesktopServices, QShortcut, QKeySequence
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QFrame, QButtonGroup,
    QStackedWidget, QLineEdit, QProgressBar, QFileDialog, QMessageBox, QDialog)

import archive_engine as archive
import transfer
import updater
from app_version import VERSION
from gpm_api import discover
from theme import icon, STYLE, ACCENT, DropDown
from widgets import Grid, Entry, Settings, Notes, label, hbox, vbox, btn, pick_dir, pretty_bytes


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
    worker.message.emit('Đang đối chiếu các thư mục trên máy…')
    return state, transfer.source_status(state)


def load_files(worker, files):
    rows = []
    for i,f in enumerate(files):
        if worker.stop.is_set():
            break
        worker.message.emit(f'Đang kiểm tra ZIP {i+1}/{len(files)}  ·  {f.name}')
        try:
            info = archive.inspect_zip(f)
            browser = (info['browser']+' '+info['version'].split('.')[0]).strip()
            row = Entry(str(f),[info['name'],browser,pretty_bytes(info['bytes']),f.name,'Sẵn sàng'],
                        (f,info),str(f),True,True,'zip')
        except Exception as exc:
            row = Entry(str(f),[f.stem,'—','—',f.name,'ZIP không hợp lệ'],(f,None),str(exc),False,False,'zip')
        rows.append(row)
    return rows


def batch(worker, entries, action, state, output):
    worker.message.emit('Đang chuẩn bị…')
    if action=='gpm':
        restore = transfer.Restore(state)
    else:
        if state and state.root and output.resolve().is_relative_to(state.root.resolve()):
            raise ValueError('Hãy chọn nơi lưu bên ngoài thư mục dữ liệu GPM.')
        output.mkdir(parents=True,exist_ok=True)
    total=len(entries)
    done=failed=0
    report=[]
    active=set()
    last_check=-100.0
    for i,e in enumerate(entries):
        if worker.stop.is_set():
            break
        name=e.values[0]
        key=e.key
        stage={'pack':'Đang nén','unpack':'Đang giải nén','gpm':'Đang khôi phục'}[action]
        worker.stage.emit(key,stage,'')
        last=-1.0
        def tick(n,size):
            nonlocal last
            now=time.monotonic()
            if now-last<0.12 and n!=size:
                return
            last=now
            part=min(1.0,n/size) if size else 0
            suffix=f'  ·  {pretty_bytes(n)} / {pretty_bytes(size)}' if size else ''
            worker.progress.emit(int(1000*(i+part)/total),f'{stage} {i+1}/{total}  ·  {name}{suffix}')
        tick(0,0)
        try:
            if action=='pack':
                if time.monotonic()-last_check>1.5:
                    active=transfer.busy_folders()
                    last_check=time.monotonic()
                location=transfer.archive_profile(e.data,state,output,tick,worker.stop.is_set,active)
                outcome='Đã nén'
            elif action=='gpm':
                path,info=e.data
                location=restore.restore(path,info,tick,worker.stop.is_set)
                outcome='Đã tạo mới'
            else:
                path,info=e.data
                if archive.inspect_zip(path)!=info:
                    raise ValueError('ZIP đã thay đổi. Hãy chọn lại tệp.')
                location=archive.extract(path,output,tick,worker.stop.is_set)
                outcome='Đã giải nén'
            done+=1
            worker.stage.emit(key,outcome,str(location))
            report.append(f'{outcome}  ·  {name}\n{location}')
        except archive.Cancelled:
            worker.stage.emit(key,'Đã dừng','')
            break
        except Exception as exc:
            failed+=1
            error=str(exc) or type(exc).__name__
            worker.stage.emit(key,'Lỗi',error)
            report.append(f'Lỗi  ·  {name}\n{error}')
            if action=='gpm' and isinstance(exc,RuntimeError):
                # Avoid creating more unpopulated profiles after an incompatible API response.
                break
    return done,failed,total,report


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
        self.worker = None
        self.report = []
        self.last_folder=None
        self.prefs = prefs if prefs is not None else QSettings('GPM Transfer','Desktop')
        self.port = self.prefs.value('port','',str) or ''
        self.root = self.prefs.value('root','',str) or ''
        self.initializing=True
        wrap=QWidget()
        self.setCentralWidget(wrap)
        col = vbox(wrap,0,5 if compact else 9)
        col.setContentsMargins(18,8 if compact else 14,18,7)
        brand=label()
        brand.setPixmap(icon('box').pixmap(35,35))
        self.indicator=label('Đang dò GPM…','offline')
        self.reload=btn('Tải lại',self.connect_gpm,'reload')
        self.reload.setToolTip('Kết nối lại và tải danh sách profile (F5)')
        self.settings=btn('Thiết lập',self.configure,'settings')
        help_btn=btn('',self.help,'help')
        help_btn.setAccessibleName('Hướng dẫn chuyển profile')
        help_btn.setToolTip('Hướng dẫn chuyển profile  (F1)')
        help_btn.setFixedWidth(36)
        col.addLayout(hbox(brand,label('GPM Transfer','title'),self.indicator,1,self.reload,self.settings,help_btn,gap=9))
        self.tabs = QButtonGroup(self)
        self.tabpack=btn('Nén profile',lambda:self.switch(0),'pack','tab')
        self.tabunpack=btn('Giải nén',lambda:self.switch(1),'unpack','tab')
        for n,b in enumerate((self.tabpack,self.tabunpack)):
            self.tabs.addButton(b,n)
            b.setCheckable(True)
        self.tabpack.setChecked(True)
        self.storage=label('','dim')
        self.storage.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.storage.setMaximumWidth(445)
        tabs_frame=QFrame()
        tabs_frame.setObjectName('tabs')
        tabs_row=hbox(self.tabpack,self.tabunpack,gap=2)
        tabs_row.setContentsMargins(3,3,3,3)
        tabs_frame.setLayout(tabs_row)
        col.addLayout(hbox(tabs_frame,1,self.storage))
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
        self.add_btn=btn('Thêm ZIP',self.add_dialog,'add')
        self.remove_btn=btn('Gỡ tệp đã chọn',self.remove)
        self.remove_btn.setToolTip('Chỉ gỡ các tệp đã tích khỏi danh sách, giữ nguyên tệp trên đĩa')
        self.clear_files=btn('Gỡ tất cả',self.clear_queue,'','light')
        self.clear_files.setToolTip('Giữ nguyên các tệp ZIP trên đĩa')
        self.mode=DropDown()
        self.mode.addItem('Giải nén ra thư mục','unpack')
        self.mode.addItem('Tạo profile mới trong GPM','gpm')
        self.mode.setMinimumWidth(224)
        self.mode.setAccessibleName('Cách giải nén')
        self.mode.currentIndexChanged.connect(self.update_ui)
        self.controls=[self.tabpack,self.tabunpack,self.search,self.group,self.reload,self.settings,
                       self.add_btn,self.remove_btn,self.clear_files,self.mode]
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
            title=label('Thêm tệp ZIP để giải nén' if n else 'Đang tìm GPM-Login…','droptitle')
            desc=label('Kéo thả tệp ZIP do GPM Transfer tạo vào đây hoặc chọn tệp trên máy.' if n else 'Ứng dụng đang tìm cổng API và thư mục lưu profile.','dim',True)
            for w in (title,desc):
                w.setAlignment(Qt.AlignCenter)
                filler.addWidget(w)
            if n:
                plus=btn('Chọn tệp ZIP',self.add_dialog,'add','primary')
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
        self.place=label('Nơi lưu ZIP','strong')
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
        col.addLayout(hbox((self.message,1),self.details,self.update_btn,gap=5))
        docs=Path(QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation) or Path.home())
        self.paths=[self.prefs.value('out'+str(n),str(docs/'GPM Transfer'/sub),str) for n,sub in enumerate(('ZIP','Profiles'))]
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
            QTimer.singleShot(0,self.connect_gpm)
            self.check_timer = QTimer(self, interval=6 * 60 * 60 * 1000)
            self.check_timer.timeout.connect(self.check_updates)
            self.check_timer.start()
            QTimer.singleShot(1500, self.check_updates)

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
        return self.unpack if self.pages.currentIndex() else self.pack

    def action(self):
        return self.mode.currentData() if self.pages.currentIndex() else 'pack'

    def focus_search(self):
        if not self.worker:
            self.switch(0)
            self.search.setFocus()
            self.search.selectAll()

    def switch(self, n):
        if self.worker:
            return
        self.pages.setCurrentIndex(n)
        self.tabs.button(n).setChecked(True)
        self.update_ui()

    def path_changed(self):
        if not self.initializing and self.action() != 'gpm' and not self.path.isReadOnly():
            self.paths[self.pages.currentIndex()]=self.path.text().strip()
            self.go.setEnabled(not self.worker and bool(self.table.selected()) and bool(self.path.text().strip()))

    def update_ui(self,*args):
        if self.initializing:
            return
        n=self.pages.currentIndex()
        a=self.action()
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
        self.go.setText({'pack':'  Nén đã chọn','unpack':'  Giải nén','gpm':'  Tạo trong GPM'}[a])
        self.go.setIcon(icon('pack' if not n else 'unpack','#0d2d27'))
        self.place.setText({'pack':'Nơi lưu ZIP','unpack':'Giải nén vào','gpm':'Dữ liệu GPM'}[a])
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
            'pack':'Đóng trình duyệt của các profile đã chọn trước khi nén. Mỗi profile tạo một ZIP riêng, không mã hóa.',
            'unpack':'Chỉ giải nén ZIP do GPM Transfer tạo. Muốn thêm vào danh sách GPM, chọn “Tạo profile mới trong GPM”.',
            'gpm':('Chỉ dùng ZIP đáng tin cậy. Profile trùng tên sẽ được thêm số. Có thể cần đặt lại proxy và đăng nhập lại.'
                   if linked else 'Hãy mở GPM-Login rồi bấm Tải lại. Nếu cần, chọn thư mục lưu profile trong Thiết lập.')
        }[a])

    def filter(self,*args):
        self.pack.filter_rows(self.search.text(),self.group.currentData() or '')

    def configure(self):
        dialog=Settings(self,self.port,self.root,self.state)
        if dialog.exec()==QDialog.Accepted:
            enabled = dialog.auto_update.isChecked()
            if enabled != self.auto_updates:
                self.auto_updates = enabled
                self.prefs.setValue('autoUpdates', enabled)
                if enabled:
                    self.check_updates()
                else:
                    self.update_cancel.set()
                    self.pending_update = None
                    self.update_idle()
            if (self.port, self.root) == (dialog.port.text().strip(), dialog.root.text().strip()) and (self.root or self.port):
                return
            self.port=dialog.port.text().strip()
            self.root=dialog.root.text().strip()
            self.prefs.setValue('port',self.port)
            self.prefs.setValue('root',self.root)
            self.connect_gpm()

    def help(self):
        text=Path(__file__).with_name('HUONG_DAN.txt').read_text(encoding='utf-8-sig')
        Notes(self,'Hướng dẫn chuyển profile',text).exec()

    def show_report(self):
        Notes(self,'Kết quả gần nhất','\n\n'.join(self.report)).exec()

    def say(self, text):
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
        self.go.show()
        self.stop_btn.hide()
        for item in self.controls:
            item.setEnabled(True)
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
            self.say('Đang dừng an toàn…')

    def connect_gpm(self):
        if self.worker:
            return
        self.indicator.setText('Đang kết nối…')
        self.say('Đang tìm API và thư mục GPM…')
        self.job(lambda w:read_gpm(w,int(self.port) if self.port else None,Path(self.root) if self.root else None),
                 self.loaded,self.disconnected,False)

    def set_badge(self,ok,caption):
        self.indicator.setText(caption)
        self.indicator.setObjectName('link' if ok else 'offline')
        self.indicator.style().unpolish(self.indicator)
        self.indicator.style().polish(self.indicator)

    def disconnected(self, error):
        self.state=None
        self.set_badge(False,'Chưa kết nối GPM')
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
        self.set_badge(True,f'●  GPM kết nối   ·   {s.port}')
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
            pic='chrome' if p.browser.casefold() in ('chrome','chromium') else 'browser'
            version=(p.browser+' '+p.version.split('.')[0]).strip() or '—'
            entries.append(Entry(p.id,[p.name,version,p.group or 'Chưa có nhóm',
                Path(p.folder).name if p.folder else '—',st],p,
                str(location) if location else 'Không có thư mục trên máy này. Kiểm tra Thiết lập.',
                ready,ready and p.id in previous,pic))
        self.pack.populate(entries)
        self.filter()
        self.empty_titles[0].setText('Chưa có profile trong GPM' if not entries else 'Không có kết quả')
        if not entries:
            self.empty_texts[0].setText('Bạn có thể dùng tab Giải nén để đưa profile từ máy khác vào GPM.')
        found=sum(bool(v[0]) for v in statuses.values())
        if s.root:
            full=str(s.root)
            self.storage.setText('Thư mục GPM    '+self.storage.fontMetrics().elidedText(full,Qt.ElideMiddle,320))
            self.storage.setToolTip(full)
            self.say(f'Đã tìm thấy {found:,}/{len(entries):,} thư mục profile trên máy này.'.replace(',','.'))
        else:
            self.storage.setText('Chưa xác định được thư mục GPM')
            self.say('Chưa dò được thư mục. Bấm Thiết lập và chọn thư mục chứa profile_data.db.')

    def add_dialog(self):
        paths,_=QFileDialog.getOpenFileNames(self,'Thêm tệp ZIP',self.paths[0],'Tệp GPM Transfer (*.zip)')
        self.add_files([Path(p) for p in paths])

    def add_files(self,paths):
        if not paths or self.worker:
            return
        self.switch(1)
        existing={e.data[0] for e in self.unpack.entries}
        files=list(dict.fromkeys(p for p in paths if p not in existing))
        if not files:
            self.say('Các tệp này đã có trong danh sách.')
            return
        self.job(lambda w:load_files(w,files),self.files_ready)

    def files_ready(self,entries):
        self.unpack.populate(self.unpack.entries+entries)
        errors=[f'{e.key}\n{e.detail}' for e in entries if not e.enabled]
        self.say(f'Đã thêm {len(entries)-len(errors)} tệp ZIP hợp lệ.'+ (f'  ·  {len(errors)} tệp lỗi. Xem kết quả để biết chi tiết.' if errors else ''))
        if errors:
            self.report=errors
            self.details.setEnabled(True)

    def remove(self):
        self.unpack.populate([e for e in self.unpack.entries if not e.selected])
        self.say('Đã bỏ các mục đã chọn khỏi danh sách. Tệp ZIP trên đĩa vẫn còn.')

    def clear_queue(self):
        self.unpack.populate([])
        self.say('Đã xóa danh sách. Tệp ZIP trên đĩa vẫn còn.')

    def dragEnterEvent(self, event):
        if not self.worker and any(u.isLocalFile() and u.toLocalFile().lower().endswith('.zip') for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self,event):
        if not self.worker:
            paths=[Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile() and u.toLocalFile().lower().endswith('.zip')]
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
                f'Thư mục đích  •  {target}\n\nChỉ tiếp tục nếu bạn tin cậy các tệp ZIP. Tên trùng sẽ được thêm số. Hãy giữ ZIP và kiểm tra lại cấu hình, proxy và đăng nhập sau khi chuyển.', 'Tạo profile'):
                return
        else:
            self.prefs.setValue('out'+str(self.pages.currentIndex()),str(output))
            hidden=sum(self.table.isRowHidden(self.table.bykey[e.key]) for e in entries)
            if (hidden or len(entries) >= 20) and not self.confirm(f'Xử lý {len(entries)} mục đã chọn?',
                         f'Có {hidden} mục nằm ngoài bộ lọc hiện tại.\nNơi lưu  •  {output}', 'Tiếp tục'):
                return
        self.report=[]
        self.details.setEnabled(False)
        self.job(lambda w:batch(w,entries,a,self.state,output),self.finished_transfer)

    def finished_transfer(self,result):
        done,failed,total,self.report=result
        self.progress.setValue(int(1000*(done+failed)/total))
        self.details.setEnabled(bool(self.report))
        remaining=total-done-failed
        note=f'Hoàn tất {done}/{total}' if not remaining else f'Đã dừng  ·  Hoàn tất {done}/{total}'
        if failed:
            note+=f'  ·  {failed} lỗi. Xem kết quả để biết chi tiết.'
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
        window.switch(1)
        app.processEvents()
        valid = not window.grab().isNull() and window.pages.currentIndex() == 1
        window.close()
        for filename in ('HUONG_DAN.txt', 'THIRD_PARTY_NOTICES.txt', 'UpdateHelper.exe'):
            if getattr(sys, 'frozen', False) and not Path(__file__).with_name(filename).is_file():
                return 2
        if not Path(updater.certifi.where()).is_file():
            return 3
        return 0 if valid else 1


if __name__=='__main__':
    if sys.argv[1:] == ['--self-test']:
        sys.exit(self_test())
    app=create_app()
    window=MainWindow()
    window.show()
    sys.exit(app.exec())

