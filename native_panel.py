"""Select profiles from supplied GPM metadata and hand off actions to the main window."""
from html import escape

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QLineEdit, QPushButton, QSizePolicy, QStackedWidget, QWidget

from gpm_api import Profile
from theme import DropDown, icon
from widgets import Entry, Grid, btn, hbox, label, vbox


class NativePanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._busy = False
        self._mode = 'idle'
        self._online = False
        self._message = ''
        self.search = QLineEdit()
        self.search.setPlaceholderText('Tìm tên hoặc thư mục…')
        self.search.setToolTip('Tìm theo tên profile hoặc thư mục (Ctrl+F)')
        self.search.setAccessibleName('Tìm profile')
        self.search.addAction(icon('search', '#9cb0c9'), QLineEdit.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.group = DropDown()
        self.group.setFixedWidth(164)
        self.group.setAccessibleName('Lọc theo nhóm')
        self.group.currentTextChanged.connect(self.group.setToolTip)
        self.table = Grid()
        self.table.setColumnHidden(5, True)
        self.table.setColumnWidth(3, 136)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setAccessibleName('Danh sách profile GPM')
        self.select_btn = btn('Chọn tất cả', lambda: self.table.choose_all(True, True), '', 'light')
        self.select_btn.setToolTip('Chọn tất cả kết quả đang hiển thị (Ctrl+A)')
        self.clear_btn = btn('Bỏ chọn', lambda: self.table.choose_all(False), '', 'light')
        self.clear_btn.setToolTip('Bỏ chọn tất cả, kể cả các profile đang ẩn do bộ lọc')
        self.empty = label('', 'dim')
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setStyleSheet('background:#171e2c; border-radius:6px;')
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty)
        self.count = label('', 'count')
        self.count.setToolTip('Tính cả các profile đã chọn đang ẩn do bộ lọc')
        self.target_label = label('Nhóm tạm', 'strong')
        self.target = DropDown()
        self.target.setAccessibleName('Nhóm tạm')
        self.target.setMinimumWidth(110)
        self.target.setMaximumWidth(210)
        self.target.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.target.currentTextChanged.connect(self.target.setToolTip)
        self.target.currentIndexChanged.connect(self._refresh)
        self.export_btn = QPushButton('Đồng bộ để nén')
        self.export_btn.setObjectName('primary')
        self.export_btn.setIcon(icon('pack', '#102d26'))
        self.import_btn = QPushButton('Theo dõi nhập ZIP')
        self.import_btn.setIcon(icon('unpack'))
        self.restore_btn = QPushButton('Trả về nhóm gốc')
        self.restore_btn.setObjectName('primary')
        self.check_btn = QPushButton('Kiểm tra ngay')
        self.finish_btn = QPushButton('Kết thúc')
        self.cancel_btn = QPushButton('Dừng')
        self.cancel_btn.setObjectName('danger')
        self.cancel_btn.hide()
        for button in (self.export_btn, self.import_btn, self.restore_btn, self.check_btn,
                       self.finish_btn, self.cancel_btn):
            button.setAutoDefault(False)
            button.setCursor(Qt.PointingHandCursor)
            button.setFixedHeight(36)
        self.feedback = label('', 'info')
        self.feedback.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.feedback.setTextInteractionFlags(Qt.TextSelectableByMouse)
        col = vbox(self, 0, 7)
        col.addLayout(hbox((self.search, 1), self.group, self.select_btn, self.clear_btn, gap=8))
        col.addWidget(self.stack, 1)
        self.summary = label('', 'count')
        self.summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        col.addLayout(hbox(self.count, (self.summary,1), self.target_label, (self.target,1),
                           self.import_btn, self.export_btn, self.restore_btn, self.check_btn,
                           self.finish_btn, self.cancel_btn, gap=7))
        col.addWidget(self.feedback)
        self.search.textChanged.connect(self._filter)
        self.group.currentIndexChanged.connect(self._filter)
        self.table.changed.connect(self._refresh)
        self.set_mode('idle')
        self.populate([])

    def set_targets(self, groups: dict[str, str], online: bool):
        self._online = online
        previous = self.target.currentData()
        with QSignalBlocker(self.target):
            self.target.clear()
            for gid, name in sorted(groups.items(), key=lambda row: row[1].casefold()):
                self.target.addItem(name, gid)
            if not groups:
                self.target.addItem('Chưa có nhóm trống', '')
            self.target.setCurrentIndex(max(0, self.target.findData(previous)))
        self.target.setToolTip(self.target.currentText())
        self._refresh()

    def set_mode(self, mode, summary=''):
        self._mode = mode
        idle = mode == 'idle'
        for widget in (self.count, self.select_btn, self.clear_btn, self.import_btn,
                       self.export_btn, self.target_label, self.target):
            widget.setVisible(idle)
        self.summary.setVisible(not idle)
        self.summary.setText(summary)
        self.summary.setToolTip(escape(summary))
        self.restore_btn.setVisible(mode == 'pending')
        self.check_btn.setVisible(mode == 'watch')
        self.finish_btn.setVisible(mode == 'watch')
        self._refresh()

    def populate(self, profiles: list[Profile]):
        entries = []
        for profile in profiles:
            browser = (profile.browser + ' ' + profile.version.split('.')[0]).strip() or '—'
            values = [profile.name, browser, profile.group or 'Chưa có nhóm', profile.folder or '—', '']
            pic = 'chrome' if profile.browser.casefold() in ('chrome', 'chromium') else 'browser'
            entries.append(Entry(profile.id, values, profile, pic=pic))
        with QSignalBlocker(self.search), QSignalBlocker(self.group):
            self.search.clear()
            self.group.clear()
            self.group.addItem('Tất cả nhóm', '')
            for group in sorted({entry.values[2] for entry in entries}, key=str.casefold):
                self.group.addItem(group, group)
            self.group.setToolTip(self.group.currentText())
        # Qt preserves row visibility across clearContents() when the row count stays the same.
        self.table.setRowCount(0)
        self.table.populate(entries)

    def selected_profiles(self) -> list[Profile]:
        return [entry.data for entry in self.table.selected()]

    def _filter(self):
        self.table.filter_rows(self.search.text(), self.group.currentData() or '')

    def _refresh(self):
        total = len(self.table.entries)
        selected = len(self.table.selected())
        visible = any(not self.table.isRowHidden(i) for i in range(total))
        self.count.setText(f'Đã chọn {selected} / {total}')
        if not visible:
            self.empty.setText('Không tìm thấy profile phù hợp.' if total else 'Chưa có profile từ GPM-Login.')
        self.stack.setCurrentWidget(self.table if visible else self.empty)
        self.select_btn.setEnabled(not self._busy and visible and self.table.hd.state != 2)
        self.clear_btn.setEnabled(not self._busy and selected > 0)
        enabled = not self._busy and self._online
        self.table.blocked = self._busy or self._mode != 'idle'
        self.target.setEnabled(enabled and bool(self.target.currentData()))
        self.export_btn.setEnabled(enabled and selected > 0 and bool(self.target.currentData()))
        self.import_btn.setEnabled(enabled)
        self.restore_btn.setEnabled(enabled)
        self.check_btn.setEnabled(not self._busy)
        self.finish_btn.setEnabled(not self._busy)

    def set_busy(self, busy: bool):
        self._busy = busy
        for control in (self.search, self.group):
            control.setEnabled(not busy)
        if not busy:
            self.cancel_btn.hide()
        self._refresh()

    def set_message(self, text, error=False):
        self._message = text
        self.feedback.setStyleSheet('color:#ffaca6' if error else 'color:#adbed6')
        self.feedback.setToolTip(escape(text))
        self._render_message()

    def _render_message(self):
        self.feedback.setText(self.feedback.fontMetrics().elidedText(
            ' '.join(self._message.split()), Qt.ElideRight, max(1, self.width() - 12)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._render_message()
