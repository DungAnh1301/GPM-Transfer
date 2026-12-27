"""Two explicit entry points to GPM-Login's own export and import dialogs."""
from html import escape

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFrame, QPushButton, QSizePolicy, QWidget

from theme import ACCENT
from widgets import hbox, label, vbox


def _device_icon(outgoing, color):
    arrow = 'M20 19V5m-5 5 5-5 5 5' if outgoing else 'M20 5v14m-5-5 5 5 5-5'
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" fill="none"
        stroke="{color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M12 10H7a3 3 0 0 0-3 3v12a3 3 0 0 0 3 3h26a3 3 0 0 0 3-3V13a3 3 0 0 0-3-3h-5M20 28v6m-7 0h14"/>
        <path d="{arrow}"/>
    </svg>'''
    image = QPixmap(96, 96)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    return image


class _Device(QFrame):
    def __init__(self, outgoing, title, instructions, action):
        super().__init__()
        self.setObjectName('device')
        accent = ACCENT if outgoing else '#93bbff'
        tint = '#183c39' if outgoing else '#213754'
        hover = '#74ebd4' if outgoing else '#b1ceff'
        self.setStyleSheet(f'''
            QFrame#device {{background:#171f2e; border:1px solid #314055; border-radius:10px;}}
            QLabel#deviceIcon {{background:{tint}; border-radius:9px;}}
            QLabel#step {{color:{accent}; font-weight:600; font-size:13px;}}
            QLabel#instruction {{color:#c6d3e7;}}
            QPushButton#primary {{background:{accent}; color:#102137;}}
            QPushButton#primary:hover {{background:{hover};}}
            QPushButton#primary:pressed {{background:#e3f6ff;}}
            QPushButton#primary:focus {{border:1px solid #c2f7f5;}}
            QPushButton#primary:disabled {{background:#28394a; color:#899bad;}}
        ''')
        self.col = vbox(self, 12, 6)
        self.art = _device_icon(outgoing, accent)
        self.mark = label('', 'deviceIcon')
        self.mark.setAlignment(Qt.AlignCenter)
        self.heading = label(title, 'droptitle')
        self.col.addLayout(hbox(self.mark, self.heading, 1, gap=11))
        self.steps = []
        self.col.addStretch(1)
        for index, instruction in enumerate(instructions, 1):
            number = label(str(index), 'step')
            number.setAlignment(Qt.AlignCenter)
            text = label(instruction, 'instruction', True)
            self.steps.append((number, text))
            self.col.addLayout(hbox(number, (text, 1), gap=9))
            self.col.addStretch(1)
        self.action = QPushButton(action)
        self.action.setObjectName('primary')
        self.action.setAutoDefault(False)
        self.action.setCursor(Qt.PointingHandCursor)
        self.col.addWidget(self.action)
        self.set_spacious(False)

    def set_spacious(self, spacious):
        margin, gap, size = (24, 16, 56) if spacious else (12, 5, 35)
        self.col.setContentsMargins(margin, margin, margin, margin)
        self.col.setSpacing(gap)
        self.mark.setFixedSize(size, size)
        small = self.art.scaled((size - 9) * 2, (size - 9) * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        small.setDevicePixelRatio(2)
        self.mark.setPixmap(small)
        self.heading.setStyleSheet('font-size:22px' if spacious else 'font-size:18px')
        for number, text in self.steps:
            size = 26 if spacious else 19
            number.setFixedSize(size, size)
            number.setStyleSheet(f'background:#222e40; border-radius:{size//2}px')
            text.setStyleSheet('font-size:15px' if spacious else 'font-size:14px')
        self.action.setFixedHeight(43 if spacious else 36)


class NativePanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        # Keep the same minimum while switching between compact and roomy layouts.
        self.setMinimumHeight(184)
        self.sender = _Device(True, 'Máy gửi', (
            'Chọn các profile trong GPM-Login.',
            'Bấm “Xuất bằng GPM” bên dưới.',
            'Chọn nơi lưu rồi gửi nguyên tệp ZIP.',
        ), 'Xuất bằng GPM')
        self.receiver = _Device(False, 'Máy nhận', (
            'Bấm “Nhập bằng GPM” bên dưới.',
            'Chọn “From ZIP file”, nhóm và “Local”.',
            'Bấm “Import” rồi chọn tệp ZIP của GPM.',
        ), 'Nhập bằng GPM')
        self.export_btn = self.sender.action
        self.import_btn = self.receiver.action
        self.export_btn.setToolTip('Nếu chưa chọn profile, hãy chọn trong GPM-Login rồi bấm “Export profiles”.')
        self.import_btn.setToolTip('Mở hộp thoại Import Profile trong GPM-Login')
        self.feedback = label('', 'info')
        self.feedback.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.feedback.setAlignment(Qt.AlignCenter)
        self.feedback.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.spacious = False
        col = vbox(self, 0, 7)
        col.addLayout(hbox((self.sender, 1), (self.receiver, 1), gap=12), 1)
        col.addWidget(self.feedback)
        self.set_message('Nếu GPM chưa có lựa chọn, hãy chọn profile rồi bấm “Export profiles” ngay trong GPM.')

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
        spacious = self.height() >= 365 and self.width() >= 760
        if self.spacious != spacious:
            self.spacious = spacious
            for device in (self.sender, self.receiver):
                device.set_spacious(spacious)
        self._render_message()
