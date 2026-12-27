"""Generate the Windows icon and installer artwork from the app's SVG icon."""
import os
from pathlib import Path

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtWidgets import QApplication
from theme import icon
from PIL import Image, ImageDraw

assets = Path(__file__).parent / 'build' / 'windows'
assets.mkdir(parents=True, exist_ok=True)
app = QApplication([])
img = Image.fromqimage(icon('box').pixmap(256, 256).toImage()).convert('RGBA')
img.save(assets / 'GPM-Transfer.ico', sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])

# NSIS replaces the icon of its uninstaller in place and expects BMP frames.
img.save(assets / 'Setup.ico', bitmap_format='bmp', sizes=[(s, s) for s in (16, 24, 32, 48, 64)])
art = Image.new('RGB', (164, 314), '#101623')
draw = ImageDraw.Draw(art)
for radius, color in [(134, '#1b2c3b'), (104, '#1d3b45'), (74, '#225055')]:
    draw.ellipse((82 - radius, 145 - radius, 82 + radius, 145 + radius), outline=color)
mark = img.resize((88, 88), Image.Resampling.LANCZOS)
art.paste(mark, (38, 101), mark)
art.save(assets / 'Wizard.bmp')

