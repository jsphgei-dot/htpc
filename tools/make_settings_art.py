# Draws the Steam art of the HTPC Settings shortcut into shared/steam-art/htpc-settings
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QRadialGradient, QTransform

OUT = Path(__file__).resolve().parent.parent / "shared" / "steam-art" / "htpc-settings"
TOP = QColor("#2a475e")
BOTTOM = QColor("#0e1621")
GEAR = QColor("#66c0f4")
TITLE = "HTPC Settings"


def gear(center, radius, teeth=8):
    body = QPainterPath()
    body.addEllipse(center, radius * 0.78, radius * 0.78)
    for n in range(teeth):
        tooth = QPainterPath()
        tooth.addRoundedRect(QRectF(-radius * 0.17, -radius, radius * 0.34, radius * 0.4), radius * 0.06, radius * 0.06)
        turn = QTransform().translate(center.x(), center.y()).rotate(360 * n / teeth)
        body = body.united(turn.map(tooth))
    hole = QPainterPath()
    hole.addEllipse(center, radius * 0.34, radius * 0.34)
    return body.subtracted(hole)


def backdrop(painter, width, height):
    fill = QLinearGradient(0, 0, 0, height)
    fill.setColorAt(0, TOP)
    fill.setColorAt(1, BOTTOM)
    painter.fillRect(0, 0, width, height, fill)
    glow = QRadialGradient(QPointF(width * 0.5, height * 0.4), max(width, height) * 0.6)
    glow.setColorAt(0, QColor(102, 192, 244, 70))
    glow.setColorAt(1, QColor(102, 192, 244, 0))
    painter.fillRect(0, 0, width, height, glow)


def words(painter, rect, size, align=Qt.AlignmentFlag.AlignCenter):
    font = QFont("Noto Sans", 1, QFont.Weight.Bold)
    font.setPixelSize(size)
    painter.setFont(font)
    painter.setPen(QColor("#ffffff"))
    painter.drawText(rect, align, TITLE)


def image(width, height, clear=False):
    picture = QImage(width, height, QImage.Format.Format_ARGB32)
    picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if not clear:
        backdrop(painter, width, height)
    return picture, painter


def draw_gear(painter, center, radius, color=GEAR):
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawPath(gear(center, radius))


def main():
    QGuiApplication(sys.argv)
    OUT.mkdir(parents=True, exist_ok=True)

    picture, painter = image(600, 900)
    draw_gear(painter, QPointF(300, 360), 170)
    words(painter, QRectF(0, 600, 600, 120), 64)
    painter.end()
    picture.save(str(OUT / "tall.png"))

    picture, painter = image(920, 430)
    draw_gear(painter, QPointF(220, 215), 130)
    words(painter, QRectF(380, 0, 520, 430), 64, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
    painter.end()
    picture.save(str(OUT / "long.png"))

    picture, painter = image(1920, 620)
    for x, y, radius in ((1480, 330, 230), (1760, 140, 140), (1790, 520, 120)):
        draw_gear(painter, QPointF(x, y), radius, QColor(102, 192, 244, 45))
    painter.end()
    picture.save(str(OUT / "hero.png"))

    picture, painter = image(1280, 400, clear=True)
    draw_gear(painter, QPointF(190, 200), 150, QColor("#ffffff"))
    words(painter, QRectF(380, 0, 900, 400), 120, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
    painter.end()
    picture.save(str(OUT / "logo.png"))

    picture, painter = image(256, 256, clear=True)
    shape = QPainterPath()
    shape.addRoundedRect(QRectF(8, 8, 240, 240), 44, 44)
    fill = QLinearGradient(0, 0, 0, 256)
    fill.setColorAt(0, TOP)
    fill.setColorAt(1, BOTTOM)
    painter.fillPath(shape, fill)
    draw_gear(painter, QPointF(128, 128), 92)
    painter.end()
    picture.save(str(OUT / "icon.png"))
    print(f"art in {OUT}")


if __name__ == "__main__":
    main()
