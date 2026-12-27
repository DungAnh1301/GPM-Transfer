"""Explicit device selection and file handoff through a shared sync folder."""
from __future__ import annotations

from datetime import datetime
from html import escape
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QDialog, QFileDialog,
    QFrame, QHeaderView, QLineEdit, QMessageBox, QProgressBar, QScrollArea, QSizePolicy,
    QStackedWidget, QTableWidget, QTableWidgetItem, QWidget)

from archive_engine import Cancelled
from widgets import btn, hbox, label, pretty_bytes, vbox

if TYPE_CHECKING:
    from cloud_sync import CloudController


class _Transfer(QThread):
    progress = Signal(int, str)

    def __init__(self, parent, operation, *args):
        super().__init__(parent)
        self.operation, self.args = operation, args
        self.result = None
        self.error = ''
        self.last_tick = -1.0

    def tick(self, done, total):
        now = monotonic()
        if now - self.last_tick >= 0.1 or done == total:
            self.last_tick = now
            self.progress.emit(int(1000 * done / max(1, total)),
                               f'{pretty_bytes(done)} / {pretty_bytes(total)}')

    def run(self):
        try:
            self.result = self.operation(*self.args, self.tick, self.isInterruptionRequested)
        except Cancelled:
            self.error = 'Đã hủy thao tác.'
        except Exception as exc:
            self.error = str(exc) or 'Không chuyển được tệp.'


def _date(epoch):
    try:
        return datetime.fromtimestamp(epoch).strftime('%d/%m %H:%M')
    except (ValueError, OSError, OverflowError):
        return '—'


class _List(QTableWidget):
    def __init__(self, headers, widths):
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(headers)
        header = self.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        header.setFixedHeight(32)
        for column, width in enumerate(widths):
            if width:
                self.setColumnWidth(column, width)
            else:
                header.setSectionResizeMode(column, QHeaderView.Stretch)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(35)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setShowGrid(False)
        self.setStyleSheet('QTableWidget::item {padding-left: 9px; border-bottom: 1px solid #293244;} '
                           'QTableWidget::item:selected {background:#1b4a45; color:#91f3dc;}')

    def selected(self):
        rows = self.selectionModel().selectedRows()
        return rows[0].data(Qt.UserRole) if rows else None

    def populate(self, entries, identity, fields):
        previous = self.selected()
        self.blockSignals(True)
        try:
            self.clearSelection()
            self.setRowCount(len(entries))
            for row, entry in enumerate(entries):
                for col, value in enumerate(fields(entry)):
                    cell = QTableWidgetItem(value)
                    cell.setToolTip(escape(value))
                    if col == 0:
                        cell.setData(Qt.UserRole, entry)
                    self.setItem(row, col, cell)
                if previous and identity(previous) == identity(entry):
                    self.selectRow(row)
        finally:
            self.blockSignals(False)


class CloudDialog(QDialog):
    received = Signal(str)

    def __init__(self, parent, controller: CloudController, suggested: Path | None = None):
        super().__init__(parent)
        self.controller = controller
        self.worker = None
        self.saved = None
        self.sync_error = ''
        self.setWindowTitle('Gửi / nhận qua thư mục đồng bộ')
        area = self.screen().availableGeometry()
        self.resize(min(850, area.width()-24), min(570, area.height()-44))
        self.setMinimumSize(700, 340)
        col = vbox(self, 15, 8)
        self.badge = label('', 'offline')
        self.refresh = btn('Làm mới', controller.refresh, 'reload')
        col.addLayout(hbox(label('Gửi / nhận', 'title'), self.badge, 1, self.refresh))

        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        self.form = QWidget()
        scroll.setWidget(self.form)
        col.addWidget(scroll, 1)
        body = vbox(self.form, 0, 8)
        self.folder = self._path_field('Chọn thư mục chung đã đồng bộ trên cả hai máy', controller.folder)
        self.choose_folder = btn('Chọn thư mục', self.pick_shared, 'folder')
        body.addLayout(hbox(label('Thư mục chung', 'strong'), (self.folder, 1), self.choose_folder))
        self.alias = QLineEdit(controller.alias)
        self.alias.setMaxLength(32)
        self.alias.setPlaceholderText('Nhập tên máy này')
        self.alias.setAccessibleName('Tên hiển thị của máy này')
        self.fingerprint = label('', 'count')
        self.fingerprint.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.toggle = btn('Kết nối', self.toggle_connection)
        body.addLayout(hbox(label('Tên máy này', 'strong'), (self.alias, 1), self.fingerprint, self.toggle))
        self.hint = label('', 'dim', True)
        body.addWidget(self.hint)

        self.tabs = QButtonGroup(self)
        self.outgoing = btn('Gửi tệp', lambda: self.switch(0), 'unpack', 'tab')
        self.incoming = btn('Hộp thư đến', lambda: self.switch(1), 'zip', 'tab')
        for index, tab in enumerate((self.outgoing, self.incoming)):
            self.tabs.addButton(tab, index)
            tab.setCheckable(True)
        body.addLayout(hbox(self.outgoing, self.incoming, 1, gap=4))
        self.pages = QStackedWidget()
        body.addWidget(self.pages, 1)
        self.peers = _List(['Máy nhận', 'Mã máy', 'Hoạt động gần nhất'], [0, 215, 166])
        self.inbox = _List(['Tệp', 'Máy gửi', 'Mã máy gửi', 'Dung lượng', 'Thời gian'], [0, 0, 184, 108, 115])
        self.source = self._path_field('Chọn tệp RAR hoặc ZIP trên máy này', suggested)
        self.dest = self._path_field('Chọn thư mục lưu riêng trên máy này')
        self.send = btn('Gửi tệp', self.send_file, 'unpack', 'primary')
        self.receive = btn('Lưu về máy', self.receive_file, 'folder', 'primary')
        self.lists, self.empty = [], []
        for table, field, picker, action in (
            (self.peers, self.source, btn('Chọn tệp', self.pick_source, 'zip'), self.send),
            (self.inbox, self.dest, btn('Chọn nơi lưu', self.pick_dest, 'folder'), self.receive),
        ):
            page = QWidget()
            self.pages.addWidget(page)
            content = vbox(page, 0, 8)
            stack = QStackedWidget()
            stack.setMinimumHeight(107)
            stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
            stack.setObjectName('panel')
            stack.addWidget(table)
            empty = label('', 'dim', True)
            empty.setAlignment(Qt.AlignCenter)
            stack.addWidget(empty)
            self.lists.append(stack)
            self.empty.append(empty)
            content.addWidget(stack, 1)
            content.addLayout(hbox((field, 1), picker, action, gap=7))
            table.itemSelectionChanged.connect(self.update_actions)
            field.textChanged.connect(self.update_actions)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.hide()
        col.addWidget(self.bar)
        self.status = label('', 'info')
        self.status.setMinimumWidth(80)
        self.open_file = btn('Mở Giải nén', self.open_saved, 'unpack', 'primary')
        self.cancel = btn('Hủy', self.stop, '', 'danger')
        self.close_btn = btn('Đóng', self.reject)
        self.cancel.hide()
        self.open_file.hide()
        col.addLayout(hbox((self.status, 1), self.open_file, self.cancel, self.close_btn))
        self.switch(0)
        controller.changed.connect(self.sync)
        self.sync()

    @staticmethod
    def _path_field(placeholder, path=None):
        field = QLineEdit()
        field.setReadOnly(True)
        field.setAccessibleName(placeholder)
        field.setPlaceholderText(placeholder)
        field.textChanged.connect(field.setToolTip)
        if path:
            field.setText(str(path))
        return field

    def say(self, text):
        self.status.setToolTip(escape(text))
        self.status.setText(self.status.fontMetrics().elidedText(text, Qt.ElideMiddle, max(80, self.width()-290)))

    def pick_shared(self):
        path = QFileDialog.getExistingDirectory(self, 'Chọn thư mục đồng bộ chung', self.folder.text())
        if path:
            self.folder.setText(str(Path(path)))

    def pick_source(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Chọn tệp để gửi', self.source.text(), 'Tệp nén (*.rar *.zip)')
        if path:
            self.source.setText(str(Path(path)))

    def pick_dest(self):
        path = QFileDialog.getExistingDirectory(self, 'Chọn thư mục lưu trên máy này', self.dest.text())
        if path:
            self.dest.setText(str(Path(path)))

    def toggle_connection(self):
        c = self.controller
        try:
            if c.enabled:
                c.disconnect_folder()
            else:
                if not self.folder.text() or not self.alias.text().strip():
                    self.say('Hãy chọn thư mục chung và nhập tên máy này.')
                    return
                c.configure(Path(self.folder.text()), self.alias.text().strip())
        except (ValueError, OSError) as exc:
            self.say(str(exc))
            return
        self.say(c.error)
        self.sync()

    def switch(self, index):
        self.tabs.button(index).setChecked(True)
        self.pages.setCurrentIndex(index)
        self.open_file.setVisible(bool(self.saved) and index == 1)

    def sync(self):
        c = self.controller
        self.badge.setText('Đã kết nối' if c.enabled and not c.error else 'Lỗi đồng bộ' if c.enabled else 'Chưa kết nối')
        self.badge.setObjectName('link' if c.enabled and not c.error else 'offline')
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)
        if c.enabled:
            self.folder.setText(str(c.folder))
            self.alias.setText(c.alias)
        self.alias.setReadOnly(c.enabled)
        self.choose_folder.setEnabled(not c.enabled)
        self.fingerprint.setText(f'Mã máy  {c.fingerprint}' if c.fingerprint else '')
        self.toggle.setText('Ngắt kết nối' if c.enabled else 'Kết nối')
        self.toggle.setToolTip('Ngắt kết nối để đổi thư mục hoặc tên máy.' if c.enabled else '')
        self.hint.setText('Đối chiếu mã máy trước khi chuyển tệp. Trạng thái có thể trễ do đồng bộ.' if c.enabled else
                          'Chỉ chọn thư mục chung tin cậy. Khi mở ứng dụng, các máy khác sẽ thấy tên và mã máy của bạn.')
        self.refresh.setEnabled(c.enabled and not self.worker)
        self.incoming.setText(f'  Hộp thư đến ({len(c.inbox)})' if c.enabled else '  Hộp thư đến')
        self.peers.populate(c.peers if c.enabled else [], lambda p: (p.key, p.alias, p.fingerprint),
                            lambda p: (p.alias, p.fingerprint, _date(p.seen)))
        self.inbox.populate(c.inbox if c.enabled else [], lambda p: p,
                            lambda p: (p.name, p.sender, p.fingerprint, pretty_bytes(p.size), _date(p.created)))
        for index, table in enumerate((self.peers, self.inbox)):
            self.lists[index].setCurrentIndex(0 if table.rowCount() else 1)
            self.empty[index].setText('Kết nối cùng một thư mục đồng bộ trên cả hai máy để gửi và nhận tệp.'
                                      if not c.enabled else 'Chưa có tệp gửi đến máy này.' if index else
                                      'Chưa thấy máy nhận. Hãy mở GPM Transfer trên máy kia và kết nối cùng thư mục.')
        if not self.worker and (c.error or self.sync_error):
            self.say(c.error)
        self.sync_error = c.error
        self.update_actions()

    def update_actions(self):
        ready = self.controller.enabled and not self.controller.error and not self.worker
        self.send.setEnabled(bool(ready and self.source.text() and self.peers.selected()))
        self.receive.setEnabled(bool(ready and self.dest.text() and self.inbox.selected()))

    def confirm(self, path, peer):
        box = QMessageBox(self)
        box.setWindowTitle('Xác nhận gửi tệp')
        box.setTextFormat(Qt.PlainText)
        box.setText(f'Gửi “{path.name}” đến máy “{peer.alias}”?')
        box.setInformativeText(f'Mã máy nhận  {peer.fingerprint}\n\nĐối chiếu mã với người nhận qua kênh tin cậy. '
                               'Ứng dụng sẽ mã hóa tệp trước khi lưu vào thư mục chung.')
        yes = box.addButton('Gửi tệp', QMessageBox.AcceptRole)
        box.setDefaultButton(box.addButton('Hủy', QMessageBox.RejectRole))
        box.exec()
        return box.clickedButton() == yes

    def send_file(self):
        peer = self.peers.selected()
        path = Path(self.source.text())
        if not peer or self.worker or not self.confirm(path, peer):
            return
        # The sync provider may have refreshed the device list during confirmation.
        current = self.peers.selected()
        if (not current or current.key != peer.key or current.alias != peer.alias
                or current.fingerprint != peer.fingerprint or not self.send.isEnabled()):
            self.say('Máy nhận đã thay đổi. Hãy chọn lại và kiểm tra mã máy.')
            return
        self.start('Đang mã hóa', self.controller.send, path, current)

    def receive_file(self):
        parcel = self.inbox.selected()
        if parcel and self.dest.text() and not self.worker:
            self.start('Đang nhận', self.controller.receive, parcel, Path(self.dest.text()))

    def start(self, caption, operation, *args):
        self.saved = None
        self.open_file.hide()
        self.form.setEnabled(False)
        self.refresh.setEnabled(False)
        self.close_btn.hide()
        self.cancel.setEnabled(True)
        self.cancel.show()
        self.bar.setValue(0)
        self.bar.show()
        self.caption = caption
        self.say(caption + '…')
        self.worker = _Transfer(self, operation, *args)
        self.worker.progress.connect(self.progress)
        self.worker.finished.connect(self.finished_transfer)
        self.worker.start()

    def progress(self, amount, text):
        self.bar.setValue(amount)
        if self.cancel.isEnabled():
            self.say(f'{self.caption}  ·  {text}')

    def stop(self):
        if self.worker:
            self.worker.requestInterruption()
            self.cancel.setEnabled(False)
            self.say('Đang hủy…')

    def finished_transfer(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        self.form.setEnabled(True)
        self.close_btn.show()
        self.cancel.hide()
        self.bar.hide()
        self.sync()
        if worker.error:
            self.say(worker.error)
        elif worker.result is not None:
            self.saved = worker.result
            self.open_file.show()
            self.open_file.setToolTip(str(self.saved))
            self.say(f'Đã lưu  ·  {self.saved}')
        else:
            self.peers.clearSelection()
            self.say('Đã lưu bản mã hóa vào thư mục chung. Hãy chờ đồng bộ.')

    def open_saved(self):
        if self.saved and not self.worker:
            self.received.emit(str(self.saved))
            self.accept()

    def reject(self):
        if self.worker:
            self.stop()
            return
        super().reject()
