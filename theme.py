from functools import lru_cache

from PySide6.QtCore import Qt, QByteArray, QRectF, QSize
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor, QPen, QPainterPath
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QStyledItemDelegate, QStyle, QHeaderView, QComboBox

ACCENT = '#45dcc2'
# Icons are drawn locally so the utility also runs offline.
ART = {
    'box': '<rect x="1" y="1" width="22" height="22" rx="6" fill="#45dcc2" stroke="none"/><path d="M5.5 6.5h13v3h-13z M7 10v7.5h10V10 M10 13h4" stroke="#092920" stroke-width="1.6"/>',
    'settings': '<path d="M4 7h4m4 0h8M4 17h8m4 0h4"/><circle cx="10" cy="7" r="2.4"/><circle cx="14" cy="17" r="2.4"/>',
    'reload': '<path d="M20 4v5h-5M4 20v-5h5M20 9a8.5 8.5 0 0 0-15-2M4 15a8.5 8.5 0 0 0 15 2"/>',
    'folder': '<path d="M2.5 6a2 2 0 0 1 2-2h5l2 3h8A2 2 0 0 1 21.5 9v9a2 2 0 0 1-2 2h-15a2 2 0 0 1-2-2z M3 10h18"/>',
    'open': '<path d="M13 4h7v7m0-7L9 15m1-10H5a1 1 0 0 0-1 1v13a1 1 0 0 0 1 1h13a1 1 0 0 0 1-1v-5"/>',
    'search': '<circle cx="10" cy="10" r="6.8"/><path d="m15.5 15.5 5.5 5.5"/>',
    'pack': '<path d="M3 5h18v4H3zM5 10v10h14V10m-9 3h4"/>',
    'unpack': '<path d="M12 14V3M8 7l4-4 4 4M4 12H2.8v8h18.4v-8H20M3 12h4l2 4h6l2-4h4"/>',
    'add': '<path d="M12 4v16M4 12h16"/>',
    'zip': '<path d="M13 3H5v18h14V9z M13 3v6h6 M9 4v1m1 2v1m-1 2v1m1 2v1m-2 2h3v2H8z"/>',
    'chrome': '<circle cx="12" cy="12" r="10" fill="#232c3e" stroke="none"/><g stroke="none"><path fill="#ec645b" d="M3.35 7a10 10 0 0 1 17.3 0H12a5 5 0 0 0-4.33 7.5Z"/><path fill="#ebc250" d="M20.65 7A10 10 0 0 1 12 22l4.33-7.5A5 5 0 0 0 12 7Z"/><path fill="#48b582" d="M12 22A10 10 0 0 1 3.35 7l4.32 7.5a5 5 0 0 0 8.66 0Z"/><circle cx="12" cy="12" r="4" fill="#629cfd" stroke="#d6eaff" stroke-width="1.15"/></g>',
    'browser': '<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/>',
    'copy': '<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M15 5V4a1 1 0 0 0-1-1H5a2 2 0 0 0-2 2v10a1 1 0 0 0 1 1h1"/>',
    'help': '<circle cx="12" cy="12" r="9"/><path d="M9.4 9a2.7 2.7 0 1 1 4.3 2.2Q12 12 12 14 m0 2.6v.2"/>',
}


@lru_cache(None)
def icon(name, color='#c1cbe0'):
    svg = f'<svg viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg" fill="none" stroke="{color}" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8">{ART[name]}</svg>'
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    result = QIcon()
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        paint = QPainter(pm)
        renderer.render(paint)
        paint.end()
        result.addPixmap(pm)
    return result


def tick(painter, rect, state, enabled=True):
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    x, y = rect.center().x() - 7, rect.center().y() - 7
    painter.setBrush(QColor(ACCENT if state else '#151c29'))
    painter.setPen(QPen(QColor(ACCENT if state else '#7d8ca3' if enabled else '#394150'), 1.25))
    painter.drawRoundedRect(QRectF(x, y, 15, 15), 3, 3)
    if state:
        painter.setPen(QPen(QColor('#092c26'), 2.1, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        path = QPainterPath()
        if state == 2:
            path.moveTo(x+3.5, y+7.7)
            path.lineTo(x+6.4, y+10.7)
            path.lineTo(x+11.5, y+4.7)
        else:
            path.moveTo(x+4, y+7.5)
            path.lineTo(x+11, y+7.5)
        painter.drawPath(path)
    painter.restore()


class DropDown(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor('#a5b6cf' if self.isEnabled() else '#66768c'),1.6,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        x,y=self.width()-18,self.height()/2
        path=QPainterPath()
        path.moveTo(x-4,y-2)
        path.lineTo(x,y+2)
        path.lineTo(x+4,y-2)
        p.drawPath(path)
        p.end()


class Header(QHeaderView):
    state = 0

    def paintSection(self, painter, rect, logical):
        super().paintSection(painter, rect, logical)
        if logical == 0:
            tick(painter, rect, self.state)


class RowPaint(QStyledItemDelegate):
    def paint(self, painter, opt, idx):
        painter.save()
        row = self.parent().item(idx.row(), 0)
        selected = row and row.data(Qt.UserRole + 1)
        hovered = bool(opt.state & QStyle.State_MouseOver)
        painter.fillRect(opt.rect, QColor('#193332' if selected else '#212c3e' if hovered else '#171e2c'))
        painter.setPen(QColor('#293244'))
        painter.drawLine(opt.rect.bottomLeft(), opt.rect.bottomRight())
        if idx.column() == 0:
            tick(painter, opt.rect, 2 if selected else 0, bool(row and row.data(Qt.UserRole + 2)))
        else:
            r = opt.rect.adjusted(12, 0, -9, -1)
            text = str(idx.data() or '')
            font = opt.font
            fg = '#b4c2d9'
            if idx.column() == 1:
                i = idx.data(Qt.DecorationRole)
                if i:
                    i.paint(painter, r.x(), r.center().y()-9, 18, 18)
                    r.setLeft(r.left()+28)
                fg = '#f0f4fc'
                font.setWeight(font.Weight.DemiBold)
            elif idx.column() == self.parent().columnCount()-1:
                fg = (ACCENT if text in ('Sẵn sàng', 'Đã nén', 'Đã giải nén', 'Đã tạo mới') else
                      '#ff9398' if text in ('Lỗi', 'Thiếu thư mục', 'Gói không hợp lệ', 'Không đọc được') else
                      '#ffc778' if text in ('Đang mở', 'Đã dừng', 'Chỉ có thông tin', 'Không có tệp phù hợp') else '#84b4fa')
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setBrush(QColor(fg))
                painter.setPen(Qt.NoPen)
                painter.drawEllipse(QRectF(r.x(), r.center().y()-2.6, 6.5, 6.5))
                r.setLeft(r.left()+15)
            painter.setFont(font)
            painter.setPen(QColor(fg))
            painter.drawText(r, Qt.AlignLeft | Qt.AlignVCenter,
                             painter.fontMetrics().elidedText(text, Qt.ElideMiddle, max(1, r.width())))
        painter.restore()


STYLE = """
* { font-family:'Segoe UI'; font-size: 14px; color: #e8eef8; outline:0; }
QWidget { background: transparent; }
QMainWindow, QDialog, QMessageBox { background: #101623; }
QLabel#title { font-weight: 700; font-size: 21px; padding-right:5px; }
QLabel#strong { font-weight: 600; }
QLabel#dim, QLabel#count { color:#a3b2c9; font-size:13px; }
QLabel#link { color:#65e0ca; background:#163733; padding:3px 10px; max-height:20px; border-radius:12px; font-size:13px; }
QLabel#offline {color:#ffc27e; background:#3c3025; padding:3px 10px; max-height:20px; border-radius:12px; font-size:13px; }
QLabel#count { font-weight:600; color:#50dbc3; }
QLabel#mark { background:#193937; border-radius:12px; }
QLabel#droptitle { font-size:18px; font-weight:600; }
QLabel#info { color:#99b2ce; font-size:13px; }
QFrame#rule { background:#2b3548; max-height:1px; min-height:1px; }
QFrame#panel { border:1px solid #303b50; background:#171e2c; border-radius:6px; }
QFrame#result { background:#142c2e; border:1px solid #23504c; border-radius:7px; }
QFrame#tabs { background:#192335; border-radius:8px; }
QPushButton, QComboBox, QLineEdit { padding:0 11px; border:1px solid #374358; border-radius:6px; background:#1d2738; min-height:32px; }
QPushButton { font-weight: 500; }
QPushButton:focus { border-color:#49bca9; }
QPushButton:hover, QComboBox:hover { background:#29384d; border-color:#536881; }
QPushButton:pressed { background:#344159; }
QPushButton:disabled, QComboBox:disabled, QLineEdit:disabled {background:#1b2330; color:#66768c; border-color:#2a3444;}
QPushButton#primary { background:#47ddbf; color:#0b2925; font-weight:650; border:0; min-height:36px; padding:0 15px; }
QPushButton#primary:hover {background:#74ebd4;}
QPushButton#primary:disabled {color:#779792; background:#244440;}
QPushButton#danger {color:#ffa4a1; border-color:#7b3f4a;}
QPushButton#light {color:#73e2cc; border:0; padding:0 7px; background:transparent;}
QPushButton#light:hover {background:#1b3937;}
QPushButton#light:disabled {color:#627188;}
QPushButton#tab { font-size:14px; font-weight:600; border:1px solid transparent; border-radius:6px; min-height:30px; background:transparent; color:#b7c3d7; padding:0 15px; }
QPushButton#tab:hover {background:#243248;}
QPushButton#tab:checked { color:#75ecd7; border-color:#27655f; background:#173f3d; }
QLineEdit {background:#141c2a; selection-background-color:#236d64; padding:0 10px;}
QLineEdit:focus, QComboBox:focus {border-color:#49bca9;}
QComboBox {padding-right:8px;}
QComboBox::drop-down { border:0px; width:25px; }
QComboBox QAbstractItemView {background:#212d40; border:1px solid #41506a; selection-background-color:#2d4852; padding:4px;}
QComboBox QAbstractItemView::item { min-height:28px; }
QTableWidget {background:#171e2c; border:none; gridline-color:transparent;}
QHeaderView, QHeaderView::section {background:#222d40; color:#c2cfe2; border:0; }
QHeaderView::section { font-size:13px; font-weight:600; padding-left:12px; }
QScrollBar:vertical { width:12px; background:#171e2c; margin:2px; }
QScrollBar::handle:vertical {background:#43536c; min-height:30px; border-radius:4px;}
QScrollBar::handle:vertical:hover {background:#637999;}
QScrollBar:horizontal { height:10px; background:#171e2c; }
QScrollBar::handle:horizontal {background:#43536c; min-width:30px; border-radius:4px;}
QScrollBar::sub-line, QScrollBar::add-line { width:0; height:0; }
QScrollBar::sub-page, QScrollBar::add-page {background:transparent;}
QProgressBar {height:4px; max-height:4px; border:0; background:#263346; border-radius:2px;}
QProgressBar::chunk {background:#45dcc2; border-radius:2px;}
QToolTip {background:#233349; border:1px solid #41506a; color:#eef6ff; padding:6px;}
QMessageBox QLabel {min-width:330px; background:transparent;}
QTextEdit, QPlainTextEdit {background:#151d2b; border:1px solid #304057; border-radius:6px; padding:10px;}
"""

