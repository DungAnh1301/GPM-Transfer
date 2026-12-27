from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QFileDialog, QAbstractItemView,
    QWidget, QComboBox, QPlainTextEdit, QCheckBox)
from PySide6.QtCore import Qt, QSize, Signal, QTimer
from PySide6.QtGui import QIntValidator
from theme import icon, Header, RowPaint, ACCENT


def btn(text, action, pic='', kind=''):
    widget = QPushButton((' ' if pic and text else '') + text)
    if pic:
        widget.setIcon(icon(pic, '#102d26' if kind == 'primary' else ACCENT if kind == 'tab' else '#c8d5eb'))
        widget.setIconSize(QSize(18,18))
    if kind:
        widget.setObjectName(kind)
    widget.clicked.connect(action)
    widget.setCursor(Qt.PointingHandCursor)
    widget.setAutoDefault(False)
    return widget


def label(text='', kind='', wrap=False):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(kind)
    w.setWordWrap(wrap)
    return w


def hbox(*widgets, gap=10):
    row = QHBoxLayout()
    row.setSpacing(gap)
    row.setContentsMargins(0,0,0,0)
    for w in widgets:
        if isinstance(w, int):
            row.addStretch(w)
        elif isinstance(w, tuple):
            row.addWidget(*w)
        elif isinstance(w, QHBoxLayout):
            row.addLayout(w)
        else:
            row.addWidget(w)
    return row


def vbox(parent, margin=0, gap=12):
    col = QVBoxLayout(parent)
    col.setContentsMargins(margin, margin, margin, margin)
    col.setSpacing(gap)
    return col


def pretty_bytes(num):
    for unit in ('B','KB','MB','GB','TB'):
        if num < 1024 or unit=='TB':
            return f'{num:.0f} {unit}' if num >= 100 or unit == 'B' else f'{num:.1f} {unit}'
        num /= 1024


def pick_dir(parent, edit):
    current = Path(edit.text().strip() or Path.home())
    path = QFileDialog.getExistingDirectory(parent, 'Chọn thư mục', str(current if current.is_dir() else current.parent))
    if path:
        edit.setText(str(Path(path)))
        edit.setCursorPosition(0)


class Settings(QDialog):
    def __init__(self, parent, port, root, state):
        super().__init__(parent)
        self.setWindowTitle('Thiết lập GPM Transfer')
        self.setMinimumWidth(530)
        self.rediscover = False
        col = vbox(self, 16, 7)
        col.addWidget(label('Kết nối GPM-Login', 'title'))
        col.addWidget(label('Ứng dụng dùng cổng API để tải danh sách profile. Để trống để tự dò.', 'dim', True))
        col.addWidget(label('Cổng API trên 127.0.0.1', 'strong'))
        self.port = QLineEdit(str(port or ''))
        self.port.setPlaceholderText(f'Tự tìm  •  {state.port}' if state else 'Tự tìm từ GPM-Login')
        self.port.setValidator(QIntValidator(1,65535,self))
        col.addWidget(self.port)
        col.addWidget(label('Thư mục GPM cho “Nén dấu trang” và “Mở gói cũ”', 'strong'))
        self.root = QLineEdit(str(root or ''))
        self.root.setPlaceholderText(f'Tự tìm  •  {state.root}' if state and state.root else 'Chọn thư mục chứa profile_data.db')
        col.addLayout(hbox((self.root,1),btn('Chọn…', lambda:pick_dir(self,self.root),'folder')))
        col.addWidget(label('Trong GPM-Login, xem cổng ở “Tài liệu API” và thư mục ở “Cài đặt”.', 'dim', True))
        self.auto_update = QCheckBox('Kiểm tra GitHub khi mở, tự tải và cài bản mới khi đóng')
        self.auto_update.setChecked(parent.auto_updates)
        col.addWidget(self.auto_update)
        col.addLayout(hbox(btn('Giấy phép thư viện', self.licenses, '', 'light'), 1))
        self.ok = btn('Lưu', self.accept, '', 'primary')
        self.port.textChanged.connect(lambda value:self.ok.setEnabled(not value or self.port.hasAcceptableInput()))
        col.addLayout(hbox(btn('Tự dò lại', self.auto, '', 'light'),1,btn('Hủy',self.reject),self.ok))

    def licenses(self):
        text = Path(__file__).with_name('THIRD_PARTY_NOTICES.txt').read_text(encoding='utf-8')
        Notes(self, 'Giấy phép thư viện', text).exec()

    def auto(self):
        self.rediscover = True
        self.port.clear()
        self.root.clear()
        self.accept()


class Notes(QDialog):
    def __init__(self,parent,title,text):
        super().__init__(parent)
        self.setWindowTitle(title)
        area = self.screen().availableGeometry()
        self.resize(min(680,area.width()-24),min(510,area.height()-44))
        col=vbox(self,20)
        col.addWidget(label(title,'title'))
        self.view=QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setPlainText(text)
        col.addWidget(self.view,1)
        col.addLayout(hbox(1,btn('Đóng',self.accept)))


@dataclass
class Entry:
    key: str
    values: list[str]
    data: object
    detail: str = ''
    enabled: bool = True
    selected: bool = False
    pic: str = 'chrome'


class Grid(QTableWidget):
    changed = Signal()

    def __init__(self, unpack=False):
        super().__init__()
        self.entries=[]
        self.bykey={}
        self.blocked=False
        self.setColumnCount(6)
        self.hd = Header(Qt.Horizontal, self)
        self.setHorizontalHeader(self.hd)
        self.setHorizontalHeaderLabels(['','Tên profile','Trình duyệt','Dung lượng' if unpack else 'Nhóm',
                                         'Tệp nén' if unpack else 'Thư mục profile','Trạng thái'])
        self.horizontalHeaderItem(0).setToolTip('Chọn hoặc bỏ chọn tất cả kết quả đang hiển thị')
        self.hd.setSectionsClickable(True)
        self.hd.setHighlightSections(False)
        self.hd.setDefaultAlignment(Qt.AlignLeft|Qt.AlignVCenter)
        self.hd.setFixedHeight(35)
        self.hd.setMinimumSectionSize(29)
        for c,w in enumerate([42,190,125,109,231,180]):
            if c in (1,4):
                self.hd.setSectionResizeMode(c,QHeaderView.Stretch)
            else:
                self.hd.setSectionResizeMode(c,QHeaderView.Interactive if c else QHeaderView.Fixed)
                self.setColumnWidth(c,w)
        self.hd.sectionClicked.connect(self.head_click)
        self.setShowGrid(False)
        self.setMouseTracking(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalHeader().setDefaultSectionSize(37)
        self.verticalHeader().hide()
        self.setItemDelegate(RowPaint(self))
        self.cellClicked.connect(lambda row,col: self.toggle(row))
        self.setFrameShape(QFrame.NoFrame)

    def populate(self, entries):
        self.setUpdatesEnabled(False)
        self.clearContents()
        self.entries=list(entries)
        self.bykey={e.key:i for i,e in enumerate(self.entries)}
        self.setRowCount(len(entries))
        for r,e in enumerate(entries):
            cell=QTableWidgetItem('')
            cell.setData(Qt.UserRole+1,e.selected)
            cell.setData(Qt.UserRole+2,e.enabled)
            self.setItem(r,0,cell)
            for c,s in enumerate(e.values,1):
                item=QTableWidgetItem(s)
                if c==1:
                    item.setIcon(icon(e.pic))
                item.setToolTip(e.detail if c in (4,5) and e.detail else s)
                self.setItem(r,c,item)
        self.setUpdatesEnabled(True)
        self.refresh()

    def refresh(self):
        visible=[e for i,e in enumerate(self.entries) if not self.isRowHidden(i) and e.enabled]
        n=sum(e.selected for e in visible)
        self.hd.state = 0 if not n else 2 if n==len(visible) else 1
        self.hd.viewport().update()
        self.viewport().update()
        self.changed.emit()

    def filter_rows(self,query='',group=''):
        q=query.strip().casefold()
        self.setUpdatesEnabled(False)
        for i,e in enumerate(self.entries):
            hidden = ((group and e.values[2]!=group) or (q and q not in e.values[0].casefold() and q not in e.values[3].casefold()))
            self.setRowHidden(i,bool(hidden))
        self.setUpdatesEnabled(True)
        self.refresh()

    def toggle(self, row):
        if not self.blocked and 0<=row<len(self.entries) and self.entries[row].enabled:
            self.choose(row,not self.entries[row].selected)
            self.refresh()

    def choose(self,row,value):
        e=self.entries[row]
        e.selected=bool(value and e.enabled)
        self.item(row,0).setData(Qt.UserRole+1,e.selected)

    def head_click(self,col):
        if col == 0:
            self.choose_all(self.hd.state!=2, True)

    def choose_all(self, value, visible_only=False):
        if self.blocked:
            return
        for i in range(len(self.entries)):
            if not visible_only or not self.isRowHidden(i):
                self.choose(i,value)
        self.refresh()

    def selected(self):
        return [e for e in self.entries if e.selected]

    def status(self, key, value, detail=''):
        if key not in self.bykey:
            return
        r=self.bykey[key]
        self.entries[r].values[-1]=value
        self.item(r,5).setText(value)
        self.item(r,5).setToolTip(detail or value)

    def keyPressEvent(self, event):
        if event.key()==Qt.Key_Space:
            self.toggle(self.currentRow())
        elif event.key()==Qt.Key_A and event.modifiers() & Qt.ControlModifier:
            self.choose_all(True,True)
        else:
            super().keyPressEvent(event)

