"""Render the app icon (accent rounded square with a down arrow) to assets/markgrab.ico."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QImage, QPainter, QPen, QPolygonF

app = QGuiApplication(sys.argv)
S = 256
img = QImage(S, S, QImage.Format_ARGB32)
img.fill(Qt.transparent)
p = QPainter(img)
p.setRenderHint(QPainter.Antialiasing)
p.setPen(Qt.NoPen)
p.setBrush(QBrush(QColor("#1a1e25")))
p.drawRoundedRect(QRectF(8, 8, S - 16, S - 16), 52, 52)
pen = QPen(QColor("#3ddc97"), 26, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
p.setPen(pen)
p.drawLine(QPointF(128, 64), QPointF(128, 150))
p.drawPolyline(QPolygonF([QPointF(84, 112), QPointF(128, 156), QPointF(172, 112)]))
p.drawLine(QPointF(78, 196), QPointF(178, 196))
p.end()
out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
os.makedirs(out, exist_ok=True)
img.save(os.path.join(out, "markgrab.ico"))
print("saved", os.path.join(out, "markgrab.ico"))
