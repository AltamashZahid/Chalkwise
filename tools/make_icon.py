"""Draw the app icon (a page with a pen stroke and a play triangle) -> app/resources/icon.png + icon.ico."""
import os
import sys

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "app", "resources")


def draw(size: int) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 256
    g = QLinearGradient(0, 0, size, size)
    g.setColorAt(0, QColor("#3D5AFE"))
    g.setColorAt(1, QColor("#8E5CF6"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(g)
    p.drawRoundedRect(QRectF(8 * s, 8 * s, 240 * s, 240 * s), 52 * s, 52 * s)
    # page
    page = QPainterPath()
    page.moveTo(70 * s, 46 * s)
    page.lineTo(160 * s, 46 * s)
    page.lineTo(194 * s, 80 * s)
    page.lineTo(194 * s, 210 * s)
    page.lineTo(70 * s, 210 * s)
    page.closeSubpath()
    p.setBrush(QColor("#F5F7FB"))
    p.drawPath(page)
    p.setBrush(QColor("#C9D2F5"))
    fold = QPolygonF([QPointF(160 * s, 46 * s), QPointF(160 * s, 80 * s), QPointF(194 * s, 80 * s)])
    p.drawPolygon(fold)
    # pen stroke (a wave)
    pen = QPen(QColor("#F7B500"), 13 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    wave = QPainterPath(QPointF(88 * s, 128 * s))
    wave.cubicTo(108 * s, 92 * s, 122 * s, 92 * s, 132 * s, 128 * s)
    wave.cubicTo(142 * s, 164 * s, 160 * s, 164 * s, 176 * s, 120 * s)
    p.drawPath(wave)
    # play triangle
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#3D5AFE"))
    p.drawPolygon(QPolygonF([QPointF(112 * s, 168 * s), QPointF(112 * s, 198 * s), QPointF(138 * s, 183 * s)]))
    p.end()
    return img


def main():
    QGuiApplication(sys.argv)
    os.makedirs(OUT, exist_ok=True)
    big = draw(256)
    png = os.path.join(OUT, "icon.png")
    big.save(png)
    Image.open(png).save(os.path.join(OUT, "icon.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64),
                                                                (128, 128), (256, 256)])
    print("wrote", OUT)


if __name__ == "__main__":
    main()
