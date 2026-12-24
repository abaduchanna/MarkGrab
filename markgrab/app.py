"""MarkGrab: pick browsers, scan bookmarks, drop duplicates, download the videos (mp4, max 720p).

An Operate-mode desktop tool. Layout: a left rail (downloads by state, then Sources and Settings),
one page at a time on the right. The Downloads page is the working surface: header with the one
primary action, live readouts, then the table. Sources and Settings are quiet pages you visit once.
Design tokens live in T; icons are Lucide paths drawn at run time in the colour they are used in."""
from __future__ import annotations

import ctypes
import os
import re
import sys
import threading
import time
import traceback
from urllib.parse import urlsplit

from PySide6.QtCore import (QAbstractTableModel, QByteArray, QEvent, QModelIndex, QObject, QPointF, QRectF, QSettings,
                            QSortFilterProxyModel, Qt, QTimer, QUrl, Signal)
from PySide6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication, QIcon, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox,
                               QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSlider,
                               QSizePolicy, QSpinBox, QStackedWidget, QStyle, QStyledItemDelegate, QTableView, QVBoxLayout, QWidget)

from . import __version__, bookmarks, engine, state as st
from .manager import MAX_WORKERS, Manager


# --- AUTO-TOOLTIP (hover) injection: Qt buttons get a tooltip matching their label ---
def _install_auto_tooltips_qt():
    try:
        from PySide6 import QtWidgets
    except Exception:
        return

    def _patch(cls):
        if getattr(cls, '_auto_tip_patched', False):
            return
        _orig_init = cls.__init__

        def _patched_init(self, *a, **kw):
            _orig_init(self, *a, **kw)
            try:
                t = self.text()
                if t and str(t).strip():
                    self.setToolTip(str(t).strip())
            except Exception:
                pass

        cls.__init__ = _patched_init
        _orig_set_text = cls.setText

        def _patched_set_text(self, text):
            _orig_set_text(self, text)
            try:
                if text and str(text).strip():
                    self.setToolTip(str(text).strip())
            except Exception:
                pass

        cls.setText = _patched_set_text
        cls._auto_tip_patched = True

    for _cls in (QtWidgets.QPushButton, QtWidgets.QToolButton):
        try:
            _patch(_cls)
        except Exception:
            pass


_install_auto_tooltips_qt()
# --- END AUTO-TOOLTIP injection ---

class T:  # design tokens
    bg, rail, surface, surface2, line = "#0c0f14", "#10141b", "#151a22", "#1d2430", "#262f3c"
    text, muted, faint = "#e8edf3", "#93a0b2", "#6f7c8f"
    accent, accent_text, accent_hover = "#3ddc97", "#06130d", "#63e8b0"
    run = "#5cb8ff"  # a download in motion; green is kept for the action and for done
    warn, warn_bg, danger = "#f2b84b", "#231d10", "#ff7b7b"
    font = "Segoe UI Variable Text, Segoe UI, sans-serif"
    mono = "Consolas, Cascadia Mono, monospace"


QSS = f"""
* {{ font-family: {T.font}; font-size: 13px; color: {T.text}; }}
QMainWindow, QWidget#root, QWidget#page {{ background: {T.bg}; }}
QWidget#rail {{ background: {T.rail}; border-right: 1px solid {T.line}; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: 0; }}
QLabel {{ background: transparent; }}
QLabel#brand {{ font-size: 17px; font-weight: 700; }}
QLabel#h1 {{ font-size: 20px; font-weight: 650; }}
QLabel#h2 {{ font-size: 14px; font-weight: 600; }}
QLabel#muted {{ color: {T.muted}; }}
QLabel#small {{ color: {T.faint}; font-size: 12px; }}
QLabel#value {{ font-family: {T.mono}; font-size: 15px; font-weight: 600; }}
QLabel#cap {{ color: {T.muted}; font-size: 12px; }}
QLabel#detail {{ color: {T.muted}; padding: 0; }}
QLabel#empty {{ color: {T.muted}; font-size: 14px; }}
QLabel#emptyTitle {{ font-size: 17px; font-weight: 600; }}
QLabel#banner {{ background: {T.warn_bg}; border: 1px solid {T.warn}; border-radius: 10px; padding: 10px 14px; }}
QFrame#rule {{ background: {T.line}; max-height: 1px; min-height: 1px; border: 0; }}
QFrame#vrule {{ background: {T.line}; max-width: 1px; min-width: 1px; border: 0; }}
QFrame#panel {{ background: {T.surface}; border: 1px solid {T.line}; border-radius: 12px; }}
QPushButton {{ background: {T.surface2}; border: 1px solid {T.line}; border-radius: 9px; padding: 8px 14px; }}
QPushButton:hover {{ border-color: {T.faint}; }}
QPushButton:pressed {{ background: {T.line}; }}
QPushButton:disabled {{ color: {T.faint}; background: {T.surface}; border-color: {T.line}; }}
QPushButton:focus {{ border: 2px solid {T.accent}; padding: 7px 13px; }}
QPushButton#primary {{ background: {T.accent}; border-color: {T.accent}; color: {T.accent_text}; font-weight: 650; }}
QPushButton#primary:hover {{ background: {T.accent_hover}; border-color: {T.accent_hover}; }}
QPushButton#primary:disabled {{ background: {T.surface2}; border-color: {T.line}; color: {T.faint}; }}
QPushButton#ghost {{ background: transparent; border-color: transparent; color: {T.muted}; }}
QPushButton#ghost:hover {{ background: {T.surface2}; color: {T.text}; }}
QPushButton#ghost:disabled {{ color: {T.faint}; background: transparent; }}
QPushButton#ghost:focus {{ border: 2px solid {T.accent}; padding: 7px 13px; }}
QPushButton#seg {{ background: {T.surface}; padding: 7px 16px; }}
QPushButton#seg:checked {{ background: {T.surface2}; border: 1px solid {T.accent}; color: {T.text}; font-weight: 600; }}
QPushButton#seg:focus {{ border: 2px solid {T.accent}; padding: 6px 15px; }}
QLineEdit, QComboBox, QSpinBox {{ background: {T.surface}; border: 1px solid {T.line}; border-radius: 9px; padding: 7px 10px;
    selection-background-color: {T.accent}; selection-color: {T.accent_text}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border: 1px solid {T.accent}; }}
QLineEdit:disabled {{ color: {T.faint}; }}
QComboBox::drop-down {{ border: 0; width: 24px; }}
QComboBox QAbstractItemView {{ background: {T.surface2}; border: 1px solid {T.line}; selection-background-color: {T.line};
    outline: 0; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: 0; }}
QTableView {{ background: {T.bg}; border: 1px solid {T.line}; border-radius: 12px; outline: 0; gridline-color: transparent; }}
QTableView::item {{ border: 0; }}
QTableView:focus {{ border: 1px solid {T.accent}; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: {T.surface}; color: {T.muted}; border: 0; border-bottom: 1px solid {T.line};
    padding: 9px 12px; font-size: 12px; font-weight: 500; }}
QHeaderView::section:first {{ border-top-left-radius: 11px; }}
QHeaderView::section:last {{ border-top-right-radius: 11px; }}
QProgressBar {{ background: {T.line}; border: 0; max-height: 3px; min-height: 3px; }}
QProgressBar::chunk {{ background: {T.accent}; }}
QSlider::groove:horizontal {{ height: 4px; background: {T.line}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {T.accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; background: {T.text};
    border: 2px solid {T.bg}; }}
QSlider::handle:horizontal:hover {{ background: {T.accent_hover}; }}
QSlider::handle:horizontal:focus {{ background: {T.accent}; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {T.line}; border-radius: 4px; min-height: 36px; }}
QScrollBar::handle:vertical:hover {{ background: {T.faint}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; background: none; }}
QMenu {{ background: {T.surface2}; border: 1px solid {T.line}; border-radius: 10px; padding: 5px; }}
QMenu::item {{ padding: 7px 20px; border-radius: 6px; }}
QMenu::item:selected {{ background: {T.line}; }}
QToolTip {{ background: {T.surface2}; color: {T.text}; border: 1px solid {T.line}; padding: 5px 8px; }}
"""

LABEL = {st.PENDING: "Queued", st.RUNNING: "Downloading", st.DONE: "Done", st.FAILED: "Failed",
         st.NOMEDIA: "No video found"}
COLOR = {st.DONE: T.accent, st.FAILED: T.danger, st.NOMEDIA: T.warn, st.RUNNING: T.run, st.PENDING: T.faint}
MAX_CHUNKS = 32
PRESETS = [("Gentle", 2, 4), ("Balanced", 8, 8), ("Maximum", 32, 32)]  # name, downloads at once, chunks per file
COLS = ["Name", "Status", "Progress", "Speed"]
NAV = [("Queue", "Unfinished", "clock"), ("Downloading", "Downloading", "download"),
       ("Finished", "Finished", "check"), ("Problems", "Problems", "alert"), ("All links", "All", "layers")]
TITLE = {mode: name for name, mode, _i in NAV}
_SPEED = re.compile(r"([\d.]+)\s*MB/s")

# Lucide icon paths (24 x 24, stroke only)
ICONS = {
    "download": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/>'
                '<line x1="12" x2="12" y1="15" y2="3"/>',
    "clock": '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
    "check": '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>',
    "alert": '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/>'
             '<path d="M12 9v4"/><path d="M12 17h.01"/>',
    "layers": '<path d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"/>'
              '<path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65"/><path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65"/>',
    "bookmark": '<path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z"/>',
    "sliders": '<line x1="21" x2="14" y1="4" y2="4"/><line x1="10" x2="3" y1="4" y2="4"/><line x1="21" x2="12" y1="12" y2="12"/>'
               '<line x1="8" x2="3" y1="12" y2="12"/><line x1="21" x2="16" y1="20" y2="20"/><line x1="12" x2="3" y1="20" y2="20"/>'
               '<line x1="14" x2="14" y1="2" y2="6"/><line x1="8" x2="8" y1="10" y2="14"/><line x1="16" x2="16" y1="18" y2="22"/>',
    "play": '<polygon points="6 3 20 12 6 21 6 3"/>',
    "stop": '<rect x="5" y="5" width="14" height="14" rx="2"/>',
    "save": '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/><polyline points="17 21 17 13 7 13 7 21"/><polyline points="7 3 7 8 15 8"/>',
    "pause": '<rect x="14" y="4" width="4" height="16" rx="1"/><rect x="6" y="4" width="4" height="16" rx="1"/>',
    "retry": '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>',
    "folder": '<path d="m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2"/>',
    "search": '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    "file-plus": '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/>'
                 '<path d="M9 15h6"/><path d="M12 18v-6"/>',
}
_pix_cache: dict = {}


def _dpr() -> float:
    s = QGuiApplication.primaryScreen()
    return s.devicePixelRatio() if s else 1.0


def pixmap(name: str, color: str, size: int = 18) -> QPixmap:
    key = (name, color, size)
    if key not in _pix_cache:
        dpr = _dpr()
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
               f'stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</svg>')
        pm = QPixmap(int(size * dpr), int(size * dpr))
        pm.fill(Qt.transparent)
        pm.setDevicePixelRatio(dpr)
        p = QPainter(pm)
        QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, size, size))
        p.end()
        _pix_cache[key] = pm
    return _pix_cache[key]


def icon(name: str, color: str = T.text, size: int = 18) -> QIcon:
    ic = QIcon()
    ic.addPixmap(pixmap(name, color, size), QIcon.Normal)
    ic.addPixmap(pixmap(name, T.faint, size), QIcon.Disabled)
    return ic


def fmt_eta(sec: float) -> str:
    if sec < 90:
        return "about a minute"
    mins = sec / 60
    return f"about {int(mins)} min" if mins < 90 else f"about {mins / 60:.1f} h"


class Bridge(QObject):  # worker threads -> Qt thread
    update = Signal(str, str, float, str, str)
    idle = Signal()
    scanned = Signal(object)


# ---- model -----------------------------------------------------------------------------------
class JobModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.rows: list[dict] = []
        self.pos: dict[str, int] = {}
        self.parts: dict[str, list] = {}  # key -> progress of each chunk (shared with the Manager)
        self.checked: set[str] = set()  # keys ticked in the Finished view
        self.live: dict[str, float] = {}  # running key -> MB/s, so the totals never scan 48k rows

    def load(self, db_rows: list[tuple]) -> None:
        self.beginResetModel()
        self.rows = [dict(key=k, url=u, title=t or u, site=(urlsplit(u).hostname or "").removeprefix("www."),
                          status=s, path=p, error=e, pct=100.0 if s == st.DONE else 0.0, text="", speed="",
                          old=(s == st.DONE), hay=f"{t or ''} {u}".lower())
                     for k, u, t, _src, s, p, e in db_rows]
        self.pos = {r["key"]: i for i, r in enumerate(self.rows)}
        self.checked.clear()
        self.live.clear()
        self.endResetModel()

    def apply(self, ups: dict[str, tuple]) -> None:
        for key, (status, pct, text, path) in ups.items():
            i = self.pos.get(key)
            if i is None:
                continue
            r = self.rows[i]
            m = _SPEED.search(text or "")
            r.update(status=status, pct=pct, text=text, speed=f"{m.group(1)} MB/s" if m else "",
                     parts=self.parts.get(key) if status == st.RUNNING else None)
            if status == st.RUNNING:
                self.live[key] = float(m.group(1)) if m else 0.0
            else:
                self.live.pop(key, None)
            if path:
                r["path"] = path
            self.dataChanged.emit(self.index(i, 0), self.index(i, len(COLS) - 1))

    def totals(self) -> tuple[float, int]:
        """Combined MB/s and number of open connections across the running downloads."""
        conns = sum(max(len(self.parts.get(k) or ()), 1) for k in self.live)
        return sum(self.live.values()), conns

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(COLS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLS[section]

    def status_text(self, r: dict) -> str:
        if r["status"] == st.RUNNING and r["text"] and not r["speed"]:
            return r["text"][:1].upper() + r["text"][1:]
        return LABEL[r["status"]]

    def data(self, index, role=Qt.DisplayRole):
        r, c = self.rows[index.row()], index.column()
        if role == Qt.DisplayRole:
            if c == 0:
                return r["title"]
            if c == 1:
                return self.status_text(r)
            if c == 2:
                return f"{r['pct']:.0f}%" if r["status"] in (st.RUNNING, st.DONE) else ""
            return r["speed"]
        if role == Qt.ToolTipRole:
            return (r["error"] or r["url"]) if c in (0, 1) else r["url"]
        if role == Qt.UserRole:
            return r


class FilterProxy(QSortFilterProxyModel):
    mode = "Unfinished"
    needle = ""

    def filterAcceptsRow(self, row, parent):
        r = self.sourceModel().rows[row]
        s = r["status"]
        if self.needle and self.needle not in r["hay"]:
            return False
        if self.mode == "All":
            return True
        if self.mode == "Finished":
            return s == st.DONE
        if self.mode == "Downloading":
            return s == st.RUNNING
        if self.mode == "Problems":
            return s in (st.FAILED, st.NOMEDIA)
        return not (s == st.DONE and r["old"])  # Queue: hide links finished in earlier runs


# ---- widgets ---------------------------------------------------------------------------------
class NavItem(QAbstractButton):
    """Left-rail entry: icon, label, and an optional count on the right. Painted, so it can show
    all of it in one hit target with a visible keyboard focus ring."""

    def __init__(self, text: str, icon_name: str):
        super().__init__()
        self.setText(text)
        self.icon_name, self.count = icon_name, None
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)  # the ring shows for keyboard users only
        self.setAttribute(Qt.WA_Hover)
        self.setFixedHeight(38)
        self.mono = QFont("Consolas")
        self.mono.setPixelSize(13)

    def set_count(self, n: int | None) -> None:
        if n != self.count:
            self.count = n
            self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect()
        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.surface2))
            p.drawRoundedRect(r, 9, 9)
        elif self.underMouse():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 12))
            p.drawRoundedRect(r, 9, 9)
        if self.hasFocus():
            p.setPen(QPen(QColor(T.accent), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 9, 9)
        col = T.text if self.isChecked() else T.muted
        p.drawPixmap(12, (r.height() - 18) // 2, pixmap(self.icon_name, T.accent if self.isChecked() else col))
        p.setPen(QColor(col))
        p.setFont(self.font())
        p.drawText(r.adjusted(42, 0, -70, 0), Qt.AlignVCenter | Qt.AlignLeft,
                   p.fontMetrics().elidedText(self.text(), Qt.ElideRight, r.width() - 112))
        if self.count is not None:
            p.setFont(self.mono)
            p.setPen(QColor(T.text if self.isChecked() else T.faint))
            p.drawText(r.adjusted(0, 0, -12, 0), Qt.AlignVCenter | Qt.AlignRight, f"{self.count:,}")


class Check(QCheckBox):
    """Checkbox with a real tick (QSS cannot draw one without an image file)."""

    def sizeHint(self):
        s = super().sizeHint()
        return s.expandedTo(s.__class__(0, 24))

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        box = QRectF(1, (self.height() - 18) / 2, 18, 18)
        on = self.isChecked()
        p.setPen(QPen(QColor(T.accent if on or self.hasFocus() else T.faint), 2 if self.hasFocus() else 1.4))
        p.setBrush(QColor(T.accent) if on else QColor(T.surface))
        p.drawRoundedRect(box, 5, 5)
        if on:
            p.setPen(QPen(QColor(T.accent_text), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline(self._tick(box))
        p.setPen(QColor(T.text))
        p.drawText(self.rect().adjusted(28, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, self.text())

    @staticmethod
    def _tick(box: QRectF):
        x, y, w, h = box.x(), box.y(), box.width(), box.height()
        return [QPointF(x + w * 0.27, y + h * 0.53), QPointF(x + w * 0.44, y + h * 0.70), QPointF(x + w * 0.74, y + h * 0.34)]


class RowDelegate(QStyledItemDelegate):
    """Paints a download row: name over site, state, one bar segment per chunk, speed."""
    mono = QFont("Consolas")
    mono.setPixelSize(13)

    checkable = False  # Finished view: a tick box in front of every name
    checked: set = set()
    on_toggle = None

    def sizeHint(self, option, index):
        s = super().sizeHint(option, index)
        s.setHeight(54)
        return s

    @staticmethod
    def _box(rect) -> QRectF:
        return QRectF(rect.x() + 14, rect.center().y() - 9, 18, 18)

    def editorEvent(self, event, model, option, index):
        if (self.checkable and index.column() == 0 and event.type() == QEvent.MouseButtonRelease
                and event.button() == Qt.LeftButton and event.position().x() < option.rect.x() + 42):
            key = index.data(Qt.UserRole)["key"]
            self.checked.symmetric_difference_update({key})
            if self.on_toggle:
                self.on_toggle()
            return True
        return False

    def paint(self, p: QPainter, opt, index):
        r = index.data(Qt.UserRole)
        rect = opt.rect
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        if opt.state & QStyle.State_Selected:
            p.fillRect(rect, QColor(T.surface2))
        elif opt.state & QStyle.State_MouseOver:
            p.fillRect(rect, QColor(255, 255, 255, 9))
        p.setPen(QColor(T.line))
        p.drawLine(rect.bottomLeft(), rect.bottomRight())
        c = index.column()
        if c == 0:
            self._name(p, opt, r)
        elif c == 1:
            self._state(p, opt, r, index)
        elif c == 2:
            self._bar(p, rect, r)
        elif r["speed"]:
            p.setFont(self.mono)
            p.setPen(QColor(T.text))
            p.drawText(rect.adjusted(12, 0, -8, 0), Qt.AlignVCenter | Qt.AlignLeft, r["speed"])
        p.restore()

    def _name(self, p, opt, r) -> None:
        rect = opt.rect.adjusted(12, 0, -12, 0)
        if self.checkable:
            on = r["key"] in self.checked
            box = self._box(opt.rect)
            p.setPen(QPen(QColor(T.accent if on else T.faint), 1.4))
            p.setBrush(QColor(T.accent) if on else QColor(T.surface))
            p.drawRoundedRect(box, 5, 5)
            if on:
                p.setPen(QPen(QColor(T.accent_text), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPolyline(Check._tick(box))
            rect = rect.adjusted(34, 0, 0, 0)
        f = QFont(opt.font)
        f.setPixelSize(13)
        p.setFont(f)
        p.setPen(QColor(T.text))
        top = rect.adjusted(0, 9, 0, -(rect.height() // 2))
        p.drawText(top, Qt.AlignBottom | Qt.AlignLeft,
                   p.fontMetrics().elidedText(r["title"], Qt.ElideRight, rect.width()))
        f.setPixelSize(12)
        p.setFont(f)
        p.setPen(QColor(T.faint))
        bottom = rect.adjusted(0, rect.height() // 2 + 1, 0, -6)
        p.drawText(bottom, Qt.AlignTop | Qt.AlignLeft, p.fontMetrics().elidedText(r["site"], Qt.ElideRight, rect.width()))

    def _state(self, p, opt, r, index) -> None:
        col = QColor(COLOR[r["status"]])
        rect = opt.rect.adjusted(12, 0, -8, 0)
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawEllipse(rect.x(), rect.center().y() - 3, 7, 7)
        p.setPen(QColor(T.text if r["status"] == st.RUNNING else col if r["status"] != st.PENDING else T.muted))
        text = index.data(Qt.DisplayRole)
        p.drawText(rect.adjusted(15, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft,
                   p.fontMetrics().elidedText(text, Qt.ElideRight, rect.width() - 15))

    def _bar(self, p, rect, r) -> None:
        if r["status"] not in (st.RUNNING, st.DONE) and not r["pct"]:
            return
        pct_w = 44
        box = rect.adjusted(12, rect.height() // 2 - 4, -(pct_w + 12), -(rect.height() // 2 - 4))
        p.setPen(Qt.NoPen)
        parts = r.get("parts")
        if parts and len(parts) > 1 and r["status"] == st.RUNNING:  # one segment per connection, like IDM
            seg = box.width() / len(parts)
            for i, f in enumerate(parts):
                x = int(box.x() + i * seg)
                w = max(int(seg) - 2, 2)
                p.setBrush(QColor(T.line))
                p.drawRoundedRect(x, box.y(), w, box.height(), 1.5, 1.5)
                if f > 0:
                    p.setBrush(QColor(T.run))
                    p.drawRoundedRect(x, box.y(), max(int(w * min(f, 1)), 2), box.height(), 1.5, 1.5)
        else:
            mid = box.adjusted(0, 1, 0, -1)
            p.setBrush(QColor(T.line))
            p.drawRoundedRect(mid, 3, 3)
            w = int(mid.width() * min(r["pct"], 100) / 100)
            if w > 0:
                p.setBrush(QColor(T.accent if r["status"] == st.DONE else T.run))
                p.drawRoundedRect(mid.x(), mid.y(), w, mid.height(), 3, 3)
        p.setFont(self.mono)
        p.setPen(QColor(T.text if r["status"] == st.RUNNING else T.muted))
        p.drawText(rect.adjusted(0, 0, -12, 0), Qt.AlignVCenter | Qt.AlignRight, f"{min(r['pct'], 100):.0f}%")


class Note(QLabel):
    """Word-wrapped label that sizes its own height from its width. Plain wrapped labels get squashed
    inside scroll areas and next to other widgets, because Qt asks for their height before it knows the width."""

    def __init__(self, text: str):
        super().__init__(text)
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)

    def _fit(self) -> None:
        if self.width() > 20:
            h = self.heightForWidth(self.width())
            if h > 0 and h != self.minimumHeight():
                self.setMinimumHeight(h)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._fit()

    def setText(self, text: str) -> None:
        super().setText(text)
        self._fit()


def label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    w = Note(text) if wrap else QLabel(text)
    if name:
        w.setObjectName(name)
    return w


def rule(vertical: bool = False) -> QFrame:
    f = QFrame()
    f.setObjectName("vrule" if vertical else "rule")
    return f


def button(text: str, icon_name: str = "", kind: str = "", tip: str = "") -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setObjectName(kind)
    if icon_name:
        b.setIcon(icon(icon_name, T.accent_text if kind == "primary" else T.muted if kind == "ghost" else T.text))
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    return b


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"MarkGrab {__version__}")
        self.setWindowIcon(app_icon())
        self.resize(1320, 820)
        self.setMinimumSize(1080, 680)
        self.settings = QSettings("MarkGrab", "MarkGrab")
        self.db = st.State()
        self.bridge = Bridge()
        self.cfg = engine.Config(out_dir="")
        self.mgr = Manager(self.db, self.cfg, self.bridge.update.emit, self.bridge.idle.emit)
        self.pending_updates: dict[str, tuple] = {}
        self.counts: dict[str, int] = {}
        self.t_run = 0.0
        self.done_at_start = 0
        self.sources = bookmarks.list_sources()
        self._build()
        self.bridge.update.connect(self._on_update)
        self.bridge.idle.connect(self._on_idle)
        self.bridge.scanned.connect(self._on_scanned)
        self.flush = QTimer(self, interval=200, timeout=self._flush)
        self.flush.start()
        self.slow = QTimer(self, interval=1000, timeout=self._tick)
        self.slow.start()
        self._reload()
        left = self.counts.get(st.PENDING, 0)
        if left:
            self.status.setText(f"{left:,} links from your last session are ready. Press Start to continue.")

    # ---- shell ---------------------------------------------------------------------------
    def _build(self) -> None:
        root = QWidget(objectName="root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_rail())
        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_downloads())
        self.pages.addWidget(self._build_sources())
        self.pages.addWidget(self._build_settings())
        outer.addWidget(self.pages, 1)
        self._load_settings()
        self.tab_btns["Unfinished"].setChecked(True)
        root.setFocusPolicy(Qt.ClickFocus)  # start with no focus ring on the first nav item
        root.setFocus()

    def _build_rail(self) -> QWidget:
        rail = QWidget(objectName="rail")
        rail.setFixedWidth(236)
        lay = QVBoxLayout(rail)
        lay.setContentsMargins(14, 20, 14, 16)
        lay.setSpacing(2)
        brand = QHBoxLayout()
        mark = QLabel()
        mark.setPixmap(pixmap("download", T.accent, 24))
        brand.addWidget(mark)
        brand.addWidget(label("MarkGrab", "brand"))
        brand.addStretch()
        brand.setContentsMargins(8, 0, 0, 0)
        lay.addLayout(brand)
        lay.addSpacing(22)
        group = QButtonGroup(self)
        self.tab_btns: dict[str, NavItem] = {}
        for name, mode, ic in NAV:
            b = NavItem(name, ic)
            b.clicked.connect(lambda _=False, m=mode: self._show_downloads(m))
            group.addButton(b)
            lay.addWidget(b)
            self.tab_btns[mode] = b
        lay.addSpacing(14)
        lay.addWidget(rule())
        lay.addSpacing(14)
        for name, key, ic, page in (("Sources", "Sources", "bookmark", 1), ("Settings", "Settings", "sliders", 2)):
            b = NavItem(name, ic)
            b.clicked.connect(lambda _=False, i=page: self.pages.setCurrentIndex(i))
            group.addButton(b)
            lay.addWidget(b)
            self.tab_btns[key] = b
        lay.addStretch()
        lay.addWidget(label("Saves mp4, 720p or lower.", "small", True))
        lay.addWidget(label(f"Version {__version__}", "small"))
        return rail

    # ---- downloads page --------------------------------------------------------------------
    def _build_downloads(self) -> QWidget:
        page = QWidget(objectName="page")
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        v.addWidget(self.bar)
        body = QVBoxLayout()
        body.setContentsMargins(28, 22, 28, 18)
        body.setSpacing(12)
        v.addLayout(body, 1)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.title = label("Queue", "h1")
        head.addWidget(self.title, 1)
        self.retry_btn = button("Retry problems", "retry", "ghost", "Put every failed link back in the queue")
        self.retry_btn.clicked.connect(self._retry)
        self.open_btn = button("Open folder", "folder", "ghost", "Open the folder your videos are saved in")
        self.open_btn.clicked.connect(self._open_folder)
        self.pause_btn = button("Pause", "pause", tip="Pause now. Partial files are kept; Resume continues from them")
        self.pause_btn.setMinimumWidth(110)
        self.pause_btn.clicked.connect(self._pause)
        self.pause_btn.hide()
        self.stop_btn = button("Stop", "stop", tip="Stop now. Running links go back to the queue")
        self.stop_btn.setMinimumWidth(110)
        self.stop_btn.clicked.connect(self._stop)
        self.stop_btn.hide()
        self.start_btn = button("Start", "play", "primary")
        self.start_btn.setMinimumWidth(190)
        self.start_btn.clicked.connect(self._start)
        for w in (self.retry_btn, self.open_btn, self.pause_btn, self.stop_btn, self.start_btn):
            head.addWidget(w)
        body.addLayout(head)
        self.status = label("Choose your browsers under Sources, then scan.", "muted", True)
        body.addWidget(self.status)

        # live readouts: plain figures with a caption, no tiles
        stats = QHBoxLayout()
        stats.setSpacing(0)
        self.s_speed, self.s_conn, self.s_done, self.s_eta = (label("0.0 MB/s", "value"), label("0", "value"),
                                                              label("0 of 0", "value"), label("none", "value"))
        for i, (cap, w) in enumerate((("Speed", self.s_speed), ("Connections", self.s_conn),
                                      ("Finished", self.s_done), ("Time left", self.s_eta))):
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(label(cap, "cap"))
            col.addWidget(w)
            if i:
                stats.addSpacing(22)
                stats.addWidget(rule(True))
                stats.addSpacing(22)
            stats.addLayout(col)
        stats.addStretch()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search links")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(240)
        self.search.addAction(icon("search", T.faint, 16), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(self._set_search)
        stats.addWidget(self.search, 0, Qt.AlignBottom)
        body.addLayout(stats)

        self.banner = label("", "banner", True)
        self.banner.hide()
        body.addWidget(self.banner)

        self.model, self.proxy = JobModel(), FilterProxy()
        self.model.parts = self.mgr.parts
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.delegate = RowDelegate(self.table)
        self.delegate.checked = self.model.checked
        self.delegate.on_toggle = self._picked
        self.table.setItemDelegate(self.delegate)
        self.table.setMouseTracking(True)
        self.table.viewport().setAttribute(Qt.WA_Hover)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(54)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        h = self.table.horizontalHeader()
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.setHighlightSections(False)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        for c, w in ((1, 160), (2, 260), (3, 110)):
            h.setSectionResizeMode(c, QHeaderView.Interactive)
            self.table.setColumnWidth(c, w)
        h.setStretchLastSection(False)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.table.doubleClicked.connect(self._open_row)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._show_detail())

        empty = QWidget()
        el = QVBoxLayout(empty)
        el.setAlignment(Qt.AlignCenter)
        el.setSpacing(8)
        mark = QLabel()
        mark.setPixmap(pixmap("download", T.faint, 40))
        mark.setAlignment(Qt.AlignCenter)
        self.empty_title = label("Nothing here yet", "emptyTitle")
        self.empty_title.setAlignment(Qt.AlignCenter)
        self.empty = label("", "empty", True)
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setMaximumWidth(480)
        self.empty_btn = button("Choose sources", "bookmark", "primary")
        self.empty_btn.clicked.connect(lambda: self.tab_btns["Sources"].click())
        for w in (mark, self.empty_title, self.empty):
            el.addWidget(w, 0, Qt.AlignHCenter)
        el.addSpacing(8)
        el.addWidget(self.empty_btn, 0, Qt.AlignHCenter)
        self.pickbar = QWidget()
        pb = QHBoxLayout(self.pickbar)
        pb.setContentsMargins(4, 0, 0, 0)
        self.pick_all = Check("Select all")
        self.pick_all.clicked.connect(self._pick_all)
        self.pick_note = label("", "muted")
        self.requeue_btn = button("Queue again", "retry", "primary", "Put the ticked finished links back in the queue")
        self.requeue_btn.clicked.connect(self._requeue_checked)
        pb.addWidget(self.pick_all)
        pb.addWidget(self.pick_note, 1)
        pb.addWidget(self.requeue_btn)
        self.pickbar.hide()
        body.addWidget(self.pickbar)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(empty)
        body.addWidget(self.stack, 1)

        self.detail = label("Select a link to see its address and any error.", "detail", True)
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.detail.setMinimumHeight(34)
        body.addWidget(self.detail)
        return page

    # ---- sources page -----------------------------------------------------------------------
    def _build_sources(self) -> QWidget:
        page = QWidget(objectName="page")
        v = QVBoxLayout(page)
        v.setContentsMargins(40, 32, 40, 28)
        v.setSpacing(14)
        v.addWidget(label("Sources", "h1"))
        v.addWidget(label("Tick the browser profiles to read bookmarks from. Duplicate links are removed and videos "
                          "you already have are skipped.", "muted", True))
        cols = QHBoxLayout()
        cols.setSpacing(28)
        left = QVBoxLayout()
        left.setSpacing(10)
        pick_row = QHBoxLayout()
        pick_row.setSpacing(4)
        pick_row.addWidget(label("Browser profiles", "h2"), 1)
        for text, on in (("Select all", True), ("Select none", False)):
            bt = button(text, "", "ghost")
            bt.clicked.connect(lambda _=False, v=on: self._set_all(v))
            pick_row.addWidget(bt)
        left.addLayout(pick_row)
        panel = QFrame(objectName="panel")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(0, 0, 0, 0)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QWidget()
        il = QVBoxLayout(inner)
        il.setContentsMargins(18, 14, 18, 14)
        il.setSpacing(6)
        remembered = self.settings.value("checked", None)
        self.src_checks: list[tuple[Check, bookmarks.Source]] = []
        last = None
        for s_ in self.sources:
            if s_.browser != last:
                if last is not None:
                    il.addSpacing(10)
                il.addWidget(label(s_.browser, "muted"))
                last = s_.browser
            c = Check(s_.profile)
            c.setChecked(remembered is None or s_.path in (remembered or []))
            c.setCursor(Qt.PointingHandCursor)
            il.addWidget(c)
            self.src_checks.append((c, s_))
        il.addStretch()
        sc.setWidget(inner)
        pl.addWidget(sc)
        left.addWidget(panel, 1)
        self.files: list[bookmarks.Source] = []
        row = QHBoxLayout()
        add = button("Add bookmarks file", "file-plus", tip="Add an exported bookmarks .html file")
        add.clicked.connect(self._add_file)
        self.scan_btn = button("Scan bookmarks", "search", "primary")
        self.scan_btn.setMinimumWidth(190)
        self.scan_btn.clicked.connect(self._scan)
        row.addWidget(add)
        row.addStretch()
        row.addWidget(self.scan_btn)
        left.addLayout(row)
        cols.addLayout(left, 3)

        right = QVBoxLayout()
        right.setSpacing(0)
        right.addWidget(label("Last scan", "h2"))
        right.addSpacing(10)
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(12)
        self.scan_vals = {}
        for i, (key, cap) in enumerate((("found", "Bookmarks read"), ("dupes", "Duplicates removed"),
                                        ("done", "Already downloaded"), ("new", "New links added"))):
            grid.addWidget(label(cap, "muted"), i, 0)
            self.scan_vals[key] = label("none yet", "value")
            grid.addWidget(self.scan_vals[key], i, 1, Qt.AlignRight)
        right.addLayout(grid)
        right.addSpacing(14)
        self.scan_errors = label("", "small", True)
        right.addWidget(self.scan_errors)
        right.addStretch()
        cols.addLayout(right, 2)
        v.addLayout(cols, 1)
        return page

    # ---- settings page ----------------------------------------------------------------------
    def _section(self, lay: QVBoxLayout, title: str, hint: str = "") -> None:
        lay.addSpacing(10)
        lay.addWidget(rule())
        lay.addSpacing(14)
        lay.addWidget(label(title, "h2"))
        if hint:
            lay.addWidget(label(hint, "muted", True))
        lay.addSpacing(4)

    def _build_settings(self) -> QWidget:
        page = QWidget(objectName="page")
        pv = QVBoxLayout(page)
        pv.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QWidget(objectName="page")
        v = QVBoxLayout(inner)
        v.setContentsMargins(40, 32, 40, 32)
        v.setSpacing(8)
        wrap = QWidget()
        wrap.setMaximumWidth(620)
        col = QVBoxLayout(wrap)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(8)
        v.addWidget(wrap)
        v.addStretch()
        scroll.setWidget(inner)
        pv.addWidget(scroll, 1)
        pv.addWidget(rule())
        foot = QHBoxLayout()
        foot.setContentsMargins(40, 12, 40, 12)
        self.save_note = label("", "muted")
        self.save_btn = button("Save settings", "save", "primary", "Save and apply now. Running downloads keep their chunk count until they finish")
        self.save_btn.setMinimumWidth(170)
        self.save_btn.clicked.connect(self._save_settings)
        foot.addWidget(self.save_note, 1)
        foot.addWidget(self.save_btn)
        pv.addLayout(foot)

        col.addWidget(label("Settings", "h1"))

        self._section(col, "Speed", "Downloads at once are different links running together. Chunks per file are the "
                                    "parallel connections one file uses. Lower both if your network gets saturated.")
        seg = QHBoxLayout()
        seg.setSpacing(8)
        self.preset_btns: list[QPushButton] = []
        for i, (name, files, chunks) in enumerate(PRESETS):
            b = button(name, "", "seg", f"{files} downloads at once, {chunks} chunks each")
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=i: self._pick_preset(k))
            seg.addWidget(b)
            self.preset_btns.append(b)
        seg.addStretch()
        col.addLayout(seg)
        col.addSpacing(6)
        self.par = QSlider(Qt.Horizontal)
        self.par.setRange(1, MAX_WORKERS)
        self.par_box = QSpinBox()
        self.par_box.setRange(1, MAX_WORKERS)
        self.chunk = QSlider(Qt.Horizontal)
        self.chunk.setRange(1, MAX_CHUNKS)
        self.chunk_box = QSpinBox()
        self.chunk_box.setRange(1, MAX_CHUNKS)
        for text, sl, box in (("Downloads at once", self.par, self.par_box), ("Chunks per file", self.chunk, self.chunk_box)):
            col.addWidget(label(text))
            r = QHBoxLayout()
            r.setSpacing(14)
            box.setFixedWidth(72)
            _tip = ("How many different videos download at the same time. Higher is faster until your internet is full."
                    if text.startswith("Downloads") else
                    "How many pieces each single video is split into, downloaded together like IDM. Higher is faster per file.")
            sl.setToolTip(_tip)
            box.setToolTip(_tip)
            r.addWidget(sl, 1)
            r.addWidget(box)
            col.addLayout(r)
        self.conn_hint = label("", "small", True)
        col.addWidget(self.conn_hint)
        for a, b_ in ((self.par, self.par_box), (self.chunk, self.chunk_box)):
            a.valueChanged.connect(b_.setValue)
            b_.valueChanged.connect(a.setValue)
            b_.valueChanged.connect(self._sync_preset)

        self._section(col, "Detection", "When a page shows no video, MarkGrab can open it in a hidden browser, press "
                                        "play and watch the network.")
        self.deep = Check("Deep detection")
        col.addWidget(self.deep)
        self.ads = Check("Skip ads")
        self.ads.setToolTip("Ignore ad networks and ad players, click Skip ad, and prefer a longer video over a short clip")
        col.addWidget(self.ads)
        col.addWidget(label("Ad networks, pre-rolls and clips under 45 seconds are not downloaded when the page has a "
                            "longer video.", "small", True))
        col.addSpacing(6)
        col.addWidget(label("Use cookies from a browser, for videos behind a login"))
        self.cookies = QComboBox()
        self.cookies.addItems(["Off", "Firefox", "Chrome", "Edge", "Opera"])
        col.addWidget(self.cookies)

        self._section(col, "Network", "Set a proxy if your network blocks the sites in your bookmarks.")
        self.proxy_edit = QLineEdit()
        self.proxy_edit.setPlaceholderText("socks5://127.0.0.1:1080 (optional)")
        col.addWidget(self.proxy_edit)

        self._section(col, "Save videos to")
        r2 = QHBoxLayout()
        r2.setSpacing(8)
        self.out = QLineEdit()
        self.out.setToolTip("The folder where finished videos are saved.")
        pick = button("Browse", "folder")
        pick.clicked.connect(self._pick_out)
        r2.addWidget(self.out, 1)
        r2.addWidget(pick)
        col.addLayout(r2)
        return page

    def _load_settings(self) -> None:
        self.out.setText(self.settings.value("out", os.path.join(os.path.expanduser("~"), "Videos", "MarkGrab")))
        self.par.setValue(int(self.settings.value("workers", MAX_WORKERS)))
        self.chunk.setValue(int(self.settings.value("chunks", MAX_CHUNKS)))
        self.deep.setChecked(self.settings.value("deep", "true") == "true")
        self.ads.setChecked(self.settings.value("ads", "true") == "true")
        self.cookies.setCurrentText(self.settings.value("cookies", "Off"))
        self.proxy_edit.setText(self.settings.value("proxy", ""))
        self._sync_preset()

    # ---- navigation -----------------------------------------------------------------------
    def _show_downloads(self, mode: str) -> None:
        self.pages.setCurrentIndex(0)
        self._set_filter(mode)

    def _pick_all(self) -> None:
        keys = {self.proxy.index(i, 0).data(Qt.UserRole)["key"] for i in range(self.proxy.rowCount())}
        if self.pick_all.isChecked():
            self.model.checked |= keys
        else:
            self.model.checked -= keys
        self._picked()

    def _picked(self) -> None:
        self.table.viewport().update()
        shown = [self.proxy.index(i, 0).data(Qt.UserRole)["key"] for i in range(self.proxy.rowCount())]
        n = len(self.model.checked)
        self.pick_all.setChecked(bool(shown) and all(k in self.model.checked for k in shown))
        self.pick_note.setText(f"{n:,} ticked" if n else "Tick finished links to download them again.")
        self.requeue_btn.setEnabled(n > 0)
        self.requeue_btn.setText(f"Queue again ({n:,})" if n else "Queue again")

    def _requeue_checked(self) -> None:
        keys = [k for k in self.model.checked if self.model.rows[self.model.pos[k]]["status"] != st.RUNNING]
        if not keys:
            return
        self.db.requeue_keys(keys)
        self.model.checked.clear()
        for k in keys:
            self.model.rows[self.model.pos[k]].update(status=st.PENDING, pct=0.0, text="", speed="", old=False)
        self.model.dataChanged.emit(self.model.index(0, 0), self.model.index(len(self.model.rows) - 1, len(COLS) - 1))
        if self.mgr.running:
            self.mgr.add_jobs(keys)
        self.proxy.invalidate()
        self._picked()
        self._refresh()
        self.status.setText(f"{len(keys):,} links are queued again." + (" Press Start to run them." if not self.mgr.running else ""))

    def _set_filter(self, mode: str) -> None:
        self.proxy.mode = mode
        self.proxy.invalidate()
        pick = mode == "Finished"
        self.delegate.checkable = pick
        self.pickbar.setVisible(pick)
        if not pick:
            self.model.checked.clear()
        self._picked()
        self.title.setText(TITLE.get(mode, "Downloads"))
        self._update_empty()

    def _set_search(self, text: str) -> None:
        self.proxy.needle = text.strip().lower()
        self.proxy.invalidate()
        self._update_empty()

    # ---- scan ------------------------------------------------------------------------------
    def _checked_sources(self) -> list[bookmarks.Source]:
        return [src for c, src in self.src_checks if c.isChecked()] + self.files

    def _set_all(self, on: bool) -> None:
        for c, _src in self.src_checks:
            c.setChecked(on)

    def _add_file(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Bookmarks file", "", "Bookmarks (*.html *.htm)")
        for p in paths:
            self.files.append(bookmarks.html_source(p))
        if paths:
            self.status.setText(f"Added {len(paths)} bookmarks file(s). Press Scan bookmarks.")
            self.scan_errors.setText(f"Added {len(paths)} bookmarks file(s). Press Scan bookmarks.")

    def _pick_preset(self, i: int) -> None:
        _n, files, chunks = PRESETS[i]
        self.par.setValue(files)
        self.chunk.setValue(chunks)

    def _sync_preset(self, *_) -> None:
        cur = (self.par_box.value(), self.chunk_box.value())
        for b, (_n, f, c) in zip(self.preset_btns, PRESETS):
            b.setChecked((f, c) == cur)
        total = cur[0] * cur[1]
        text = f"Up to {total:,} connections at once ({cur[0]} downloads x {cur[1]} chunks)."
        if total > 128:
            text += " That is a lot: some sites and routers will throttle or block you."
        self.conn_hint.setText(text)

    def _pick_out(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Save videos to", self.out.text())
        if d:
            self.out.setText(d)

    def _scan(self) -> None:
        sources = self._checked_sources()
        if not sources:
            self.scan_errors.setText("Tick at least one browser profile first.")
            return
        self.scan_btn.setEnabled(False)
        self.scan_btn.setText("Reading bookmarks...")
        self.scan_errors.setText("")

        def work():
            links, errors = [], []
            try:
                for s in sources:
                    try:
                        links += bookmarks.read_links(s)
                    except Exception as e:
                        errors.append(f"{s.label}: {e}")
                unique, removed = bookmarks.dedupe(links)
                new, done = self.mgr.add_links(unique)
                self.bridge.scanned.emit(dict(found=len(links), dupes=removed, new=new, done=done, errors=errors))
            except Exception as e:  # never leave the button disabled
                self.bridge.scanned.emit(dict(found=0, dupes=0, new=0, done=0, errors=[str(e)]))

        threading.Thread(target=work, daemon=True).start()

    def _on_scanned(self, r: dict) -> None:
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("Scan bookmarks")
        for k, lbl in self.scan_vals.items():
            lbl.setText(f"{r[k]:,}")
        self.scan_errors.setText("Could not read: " + "; ".join(r["errors"]) if r["errors"] else "")
        self._reload()
        self.status.setText(f"{r['found']:,} bookmarks read. {r['dupes']:,} duplicates removed, {r['done']:,} already "
                            f"downloaded and skipped, {r['new']:,} new links added.")
        self.settings.setValue("checked", [s.path for s in self._checked_sources()])
        if r["new"] or self.counts.get(st.PENDING, 0):
            self.tab_btns["Unfinished"].click()  # show the result where the work happens

    # ---- state -------------------------------------------------------------------------------
    def _reload(self) -> None:
        self.model.load(self.db.rows())
        self.proxy.invalidate()
        self._refresh()

    def _refresh(self) -> None:
        """Counts, readouts, progress, banner, buttons. Cheap enough to run once a second."""
        c = self.counts = self.db.counts()
        pend, run, done = c.get(st.PENDING, 0), c.get(st.RUNNING, 0), c.get(st.DONE, 0)
        bad = c.get(st.FAILED, 0) + c.get(st.NOMEDIA, 0)
        total = sum(c.values())
        n = {"Unfinished": pend + run + bad, "Downloading": run, "Finished": done, "Problems": bad, "All": total}
        for mode, num in n.items():
            self.tab_btns[mode].set_count(num)
        self.bar.setRange(0, max(total, 1))
        self.bar.setValue(done)
        self.s_done.setText(f"{done:,} of {total:,}")
        eta = "none"
        if self.mgr.running and done > self.done_at_start and pend + run:
            rate = (done - self.done_at_start) / max(time.monotonic() - self.t_run, 1)
            eta = fmt_eta((pend + run) / rate)
        self.s_eta.setText(eta)
        speed, conns = self.model.totals()
        self.s_speed.setText(f"{speed:.1f} MB/s")
        self.s_conn.setText(f"{conns:,}")
        unreach = self.db.count_unreachable()
        if unreach:
            self.banner.setText(f"{unreach:,} links could not be opened because their sites are unreachable from this "
                                "network. Turn on a VPN or set a proxy in Settings, then press Retry problems.")
        self.banner.setVisible(bool(unreach))
        self.retry_btn.setEnabled(bad > 0)  # also while running: the links join the current run
        self._sync_buttons()
        self._update_empty()

    def _sync_buttons(self) -> None:
        waiting = self.counts.get(st.PENDING, 0) + self.counts.get(st.RUNNING, 0)
        running = self.mgr.running
        self.start_btn.setVisible(not running)
        self.pause_btn.setVisible(running)
        self.stop_btn.setVisible(running)
        if waiting:
            started = self.counts.get(st.DONE, 0) or self.counts.get(st.FAILED, 0) or self.counts.get(st.NOMEDIA, 0)
            self.start_btn.setText(f"{'Resume' if started else 'Start'} {waiting:,} downloads")
            self.start_btn.setEnabled(True)
            self.start_btn.setToolTip("")
        else:
            self.start_btn.setText("Start")
            self.start_btn.setEnabled(False)
            self.start_btn.setToolTip("Nothing is waiting. Scan your bookmarks first.")

    def _update_empty(self) -> None:
        if self.proxy.rowCount():
            self.stack.setCurrentWidget(self.table)
            return
        if self.counts and sum(self.counts.values()):
            self.empty_title.setText("Nothing in this view")
            self.empty.setText("Try another list on the left, or clear the search.")
            self.empty_btn.hide()
        else:
            self.empty_title.setText("No links yet")
            self.empty.setText("Tick your browsers under Sources and scan them, then press Start. Duplicates are "
                               "removed and finished links are skipped on resume.")
            self.empty_btn.show()
        self.stack.setCurrentIndex(1)

    def _tick(self) -> None:
        if self.mgr.running:
            self._refresh()

    # ---- run control -------------------------------------------------------------------------
    def _apply_settings(self) -> bool:
        """Copy the Settings page into the live config and save it. Everything except a download that is
        already running picks it up immediately; 'downloads at once' is applied to the current run too."""
        out = self.out.text().strip()
        try:
            os.makedirs(out, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "MarkGrab", f"Cannot use that folder: {e}")
            return False
        c = self.cfg
        c.out_dir, c.workers, c.chunks = out, self.par.value(), self.chunk.value()
        c.use_browser_sniff, c.skip_ads = self.deep.isChecked(), self.ads.isChecked()
        c.cookies_browser = None if self.cookies.currentText() == "Off" else self.cookies.currentText().lower()
        c.proxy = self.proxy_edit.text().strip() or None
        self.mgr.set_workers(c.workers)
        self._save_values()
        return True

    def _save_values(self) -> None:
        for k, v in (("out", self.out.text()), ("workers", self.par.value()), ("chunks", self.chunk.value()),
                     ("deep", "true" if self.deep.isChecked() else "false"),
                     ("ads", "true" if self.ads.isChecked() else "false"), ("cookies", self.cookies.currentText()),
                     ("proxy", self.proxy_edit.text().strip())):
            self.settings.setValue(k, v)
        self.settings.sync()

    def _save_settings(self) -> None:
        if self._apply_settings():
            self.save_note.setText("Saved. New downloads use these values now.")
            QTimer.singleShot(4000, lambda: self.save_note.setText(""))

    def _start(self) -> None:
        if not self._apply_settings():
            return
        self.t_run, self.done_at_start = time.monotonic(), self.counts.get(st.DONE, 0)
        n = self.mgr.start()
        if not n:
            self.status.setText("Nothing is waiting. Scan your bookmarks first.")
            self._refresh()
            return
        self.tab_btns["Downloading"].click()
        self.status.setText(f"Downloading {n:,} links, {min(n, self.cfg.workers)} at a time.")
        self._refresh()

    def _pause(self) -> None:
        self.mgr.pause()  # instant: running links are Queued again before this returns
        self.status.setText("Paused. Partial downloads are kept; press Resume to continue from them.")

    def _stop(self) -> None:
        self.mgr.stop()
        self.tab_btns["Unfinished"].click()
        self.status.setText("Stopped. Running links are back in the queue. Press Start to run them again.")

    def _on_idle(self) -> None:
        self._flush()
        self._refresh()
        c = self.counts
        if self.tab_btns["Downloading"].isChecked():
            self.tab_btns["Unfinished"].click()
        self.status.setText(f"Stopped. {c.get(st.DONE, 0):,} finished, {c.get(st.PENDING, 0):,} waiting, "
                            f"{c.get(st.FAILED, 0) + c.get(st.NOMEDIA, 0):,} with problems.")

    def _retry(self) -> None:
        running = self.mgr.running
        n = self.mgr.retry_failed()
        if not running:
            self._reload()
        else:
            self._flush()
            self._refresh()
        self.status.setText(("Retrying " if running else "") + (f"{n:,} problem links " + (
            "joined the current run." if running else "are waiting again. Press Start.") if n else "No problem links to retry."))

    def _open_folder(self) -> None:
        path = self.out.text().strip()
        os.makedirs(path, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _show_detail(self) -> None:
        r = self._row(self.table.currentIndex())
        if not r:
            self.detail.setText("Select a link to see its address and any error.")
            return
        text = r["url"]
        if r["error"]:
            text += f"\n{r['error']}"
        elif r["status"] == st.DONE and r["path"]:
            text += f"\nSaved to {r['path']}"
        self.detail.setText(text)

    # ---- live updates --------------------------------------------------------------------------
    def _on_update(self, key, status, pct, text, path) -> None:
        self.pending_updates[key] = (status, pct, text, path)

    def _flush(self) -> None:
        if self.pending_updates:
            ups, self.pending_updates = self.pending_updates, {}
            self.model.apply(ups)

    # ---- row menu ------------------------------------------------------------------------------
    def _row(self, idx) -> dict | None:
        return self.proxy.mapToSource(idx).data(Qt.UserRole) if idx.isValid() else None

    def _open_row(self, idx) -> None:
        r = self._row(idx)
        if r and r["status"] == st.DONE and os.path.isfile(r["path"]):
            QDesktopServices.openUrl(QUrl.fromLocalFile(r["path"]))
        elif r:
            QDesktopServices.openUrl(QUrl(r["url"]))

    def _menu(self, pos) -> None:
        r = self._row(self.table.indexAt(pos))
        if not r:
            return
        m = QMenu(self)
        if r["status"] == st.DONE and os.path.isfile(r["path"]):
            m.addAction("Play video", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(r["path"])))
            m.addAction("Show in folder", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(r["path"]))))
        m.addAction("Open page in browser", lambda: QDesktopServices.openUrl(QUrl(r["url"])))
        m.addAction("Copy link", lambda: QGuiApplication.clipboard().setText(r["url"]))
        if r["error"]:
            m.addAction("Copy error", lambda: QGuiApplication.clipboard().setText(r["error"]))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if sys.platform == "win32":  # dark title bar to match the window
            try:
                ctypes.windll.dwmapi.DwmSetWindowAttribute(int(self.winId()), 20, ctypes.byref(ctypes.c_int(1)), 4)
            except Exception:
                pass

    def closeEvent(self, e) -> None:
        self._save_values()
        self.settings.setValue("checked", [s.path for s in self._checked_sources()])
        self.mgr.pause()  # running jobs return to 'pending' and resume next time
        e.accept()
        QTimer.singleShot(1500, lambda: os._exit(0))  # do not wait for threads stuck in a network call


_last_error = [0.0, ""]


def _excepthook(kind, value, tb) -> None:
    """Never fail silently: log the traceback and tell the user."""
    text = "".join(traceback.format_exception(kind, value, tb))
    try:
        with open(os.path.join(st.data_dir(), "error.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass
    sys.__excepthook__(kind, value, tb)
    now = time.monotonic()
    if str(value) != _last_error[1] or now - _last_error[0] > 5:  # do not flood with dialogs
        _last_error[:] = [now, str(value)]
        QMessageBox.critical(None, "MarkGrab", f"Something went wrong: {value}\n\nDetails are saved in "
                             f"{os.path.join(st.data_dir(), 'error.log')}")


def app_icon() -> QIcon:
    """Window, title bar and taskbar icon: the packaged .ico when present, else drawn so it is never missing."""
    for base in (getattr(sys, "_MEIPASS", ""), os.path.join(os.path.dirname(__file__), "..")):
        f = os.path.join(base, "assets", "markgrab.ico")
        if base and os.path.isfile(f):
            ic = QIcon(f)
            if not ic.isNull():
                return ic
    ic = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.accent))
        p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.22, size * 0.22)
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{T.accent_text}" '
               f'stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">{ICONS["download"]}</svg>')
        QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(size * 0.2, size * 0.2, size * 0.6, size * 0.6))
        p.end()
        ic.addPixmap(pm)
    return ic


def main() -> int:
    if sys.platform == "win32":  # own identity, so Windows shows MarkGrab's icon on the taskbar, not python's
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MarkGrab.App")
        except Exception:
            pass
    app = QApplication(sys.argv)
    try:
        from markgrab import ui_tooltips_qt
        ui_tooltips_qt.install(app)
    except Exception:
        pass  # tooltips are cosmetic
    app.setWindowIcon(app_icon())
    app.setStyleSheet(QSS)
    app.setFont(QFont("Segoe UI", 10))
    sys.excepthook = _excepthook
    sys.setswitchinterval(0.001)  # 32 worker threads must not starve the UI thread
    w = Window()
    w.show()
    return app.exec()
