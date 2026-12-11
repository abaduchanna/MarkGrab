"""MarkGrab: pick browsers, scan bookmarks, drop duplicates, download the videos (mp4, max 720p).

An Operate-mode tool UI: restrained palette, one accent used only for the primary action,
progress and selection. Design tokens live in T. Flat surfaces, sentence-case labels, visible
keyboard focus, no decoration."""
from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from urllib.parse import urlsplit

from PySide6.QtCore import (QAbstractTableModel, QModelIndex, QObject, QSettings, QSortFilterProxyModel, Qt,
                            QTimer, QUrl, Signal)
from PySide6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
                               QProgressBar, QPushButton, QScrollArea, QSlider, QSpinBox, QStackedWidget, QStyle, QStyledItemDelegate,
                               QTableView, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QFrame)

from . import __version__, bookmarks, engine, state as st
from .manager import MAX_WORKERS, Manager


class T:  # design tokens
    bg, surface, surface2, line = "#12151a", "#1a1e25", "#232933", "#2d3440"
    text, muted = "#e9edf2", "#a3adbb"
    accent, accent_text = "#3ddc97", "#08140e"
    warn, warn_bg, danger = "#f2b84b", "#262014", "#ff7b7b"
    font = "Segoe UI Variable Text, Segoe UI, sans-serif"


QSS = f"""
* {{ font-family: {T.font}; font-size: 13px; color: {T.text}; }}
QMainWindow, QWidget#root {{ background: {T.bg}; }}
QWidget#side {{ background: {T.surface}; border-right: 1px solid {T.line}; }}
QLabel#h1 {{ font-size: 20px; font-weight: 600; }}
QLabel#h2 {{ font-size: 14px; font-weight: 600; }}
QLabel#muted {{ color: {T.muted}; }}
QLabel#detail {{ color: {T.muted}; padding: 2px 0; }}
QLabel#empty {{ color: {T.muted}; font-size: 14px; }}
QLabel#banner {{ background: {T.warn_bg}; border: 1px solid {T.warn}; border-radius: 8px; padding: 10px 12px; }}
QFrame#rule {{ background: {T.line}; max-height: 1px; min-height: 1px; }}
QPushButton {{ background: {T.surface2}; border: 1px solid {T.line}; border-radius: 8px; padding: 8px 14px; }}
QPushButton:hover {{ border-color: {T.muted}; }}
QPushButton:pressed {{ background: {T.line}; }}
QPushButton:disabled {{ color: #7d8696; background: {T.surface}; border-color: {T.line}; }}
QPushButton:focus {{ border: 2px solid {T.accent}; padding: 7px 13px; }}
QPushButton#primary {{ background: {T.accent}; border-color: {T.accent}; color: {T.accent_text}; font-weight: 600; }}
QPushButton#primary:hover {{ background: #5be6ac; }}
QPushButton#primary:disabled {{ background: {T.surface2}; border-color: {T.line}; color: #7d8696; }}
QPushButton#tab {{ background: transparent; border: 1px solid transparent; color: {T.muted}; padding: 6px 12px; }}
QPushButton#tab:hover {{ color: {T.text}; }}
QPushButton#tab:checked {{ background: {T.surface2}; border-color: {T.line}; color: {T.text}; }}
QPushButton#tab:focus {{ border: 2px solid {T.accent}; padding: 5px 11px; }}
QLineEdit, QComboBox {{ background: {T.bg}; border: 1px solid {T.line}; border-radius: 8px; padding: 7px 10px;
    selection-background-color: {T.accent}; selection-color: {T.accent_text}; }}
QLineEdit:focus, QComboBox:focus {{ border: 2px solid {T.accent}; padding: 6px 9px; }}
QComboBox QAbstractItemView {{ background: {T.surface2}; selection-background-color: {T.line}; }}
QTreeWidget, QTableView {{ background: {T.bg}; border: 1px solid {T.line}; border-radius: 8px; outline: 0; }}
QTreeWidget::item {{ padding: 5px 2px; }}
QTableView {{ gridline-color: transparent; alternate-background-color: {T.surface}; }}
QTableView::item {{ padding: 0 8px; border: 0; }}
QTableView::item:selected, QTreeWidget::item:selected {{ background: {T.surface2}; color: {T.text}; }}
QTableView:focus, QTreeWidget:focus {{ border: 2px solid {T.accent}; }}
QHeaderView::section {{ background: {T.surface}; color: {T.muted}; border: 0; border-bottom: 1px solid {T.line};
    padding: 8px; font-weight: 500; }}
QProgressBar {{ background: {T.line}; border: 0; border-radius: 3px; max-height: 6px; min-height: 6px; }}
QProgressBar::chunk {{ background: {T.accent}; border-radius: 3px; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {T.muted}; border-radius: 4px; background: {T.bg}; }}
QCheckBox::indicator:checked {{ background: {T.accent}; border-color: {T.accent}; }}
QCheckBox:focus {{ color: {T.accent}; }}
QSlider::groove:horizontal {{ height: 4px; background: {T.line}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {T.accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; background: {T.text}; }}
QSlider::handle:horizontal:focus {{ background: {T.accent}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: {T.line}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QMenu {{ background: {T.surface2}; border: 1px solid {T.line}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {T.line}; }}
"""

LABEL = {st.PENDING: "Queued", st.RUNNING: "Downloading", st.DONE: "Done", st.FAILED: "Failed",
         st.NOMEDIA: "No video found"}
COLOR = {st.DONE: T.accent, st.FAILED: T.danger, st.NOMEDIA: T.warn, st.RUNNING: T.text, st.PENDING: T.muted}
MAX_CHUNKS = 32
PRESETS = [("Gentle (2 files x 4 chunks)", 2, 4), ("Balanced (8 files x 8 chunks)", 8, 8),
           ("Maximum (32 files x 32 chunks)", 32, 32)]  # name, files at once, chunks per file
COLS = ["Title", "Site", "Status", "Progress"]
TABS = [("Queue", "Unfinished"), ("Downloading", "Downloading"), ("Finished", "Finished"),
        ("Problems", "Problems"), ("All", "All")]


def fmt_eta(sec: float) -> str:
    if sec < 90:
        return "about a minute"
    mins = sec / 60
    return f"about {int(mins)} min" if mins < 90 else f"about {mins / 60:.1f} h"


class Bridge(QObject):  # worker threads -> Qt thread
    update = Signal(str, str, float, str, str)
    idle = Signal()
    scanned = Signal(object)


class JobModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.rows: list[dict] = []
        self.pos: dict[str, int] = {}
        self.parts: dict[str, list] = {}  # key -> progress of each chunk (shared with the Manager)

    def load(self, db_rows: list[tuple]) -> None:
        self.beginResetModel()
        self.rows = [dict(key=k, url=u, title=t or u, site=urlsplit(u).hostname or "", status=s, path=p, error=e,
                          pct=100.0 if s == st.DONE else 0.0, text="", old=(s == st.DONE),
                          hay=f"{t or ''} {u}".lower())
                     for k, u, t, _src, s, p, e in db_rows]
        self.pos = {r["key"]: i for i, r in enumerate(self.rows)}
        self.endResetModel()

    def apply(self, ups: dict[str, tuple]) -> None:
        for key, (status, pct, text, path) in ups.items():
            i = self.pos.get(key)
            if i is None:
                continue
            r = self.rows[i]
            r.update(status=status, pct=pct, text=text, parts=self.parts.get(key) if status == st.RUNNING else None)
            if path:
                r["path"] = path
            self.dataChanged.emit(self.index(i, 0), self.index(i, len(COLS) - 1))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(COLS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLS[section]

    def data(self, index, role=Qt.DisplayRole):
        r, c = self.rows[index.row()], index.column()
        if role == Qt.DisplayRole:
            if c == 0:
                return r["title"]
            if c == 1:
                return r["site"].removeprefix("www.")
            if c == 2:
                return r["text"] if r["status"] == st.RUNNING and r["text"] else LABEL[r["status"]]
        elif role == Qt.ForegroundRole and c == 2:
            return QColor(COLOR[r["status"]])
        elif role == Qt.ToolTipRole:
            return (r["error"] or r["url"]) if c in (0, 2) else r["url"]
        elif role == Qt.UserRole:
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


class BarDelegate(QStyledItemDelegate):
    def paint(self, p: QPainter, opt, index):
        r = index.data(Qt.UserRole)
        if opt.state & QStyle.State_Selected:
            p.fillRect(opt.rect, QColor(T.surface2))
        parts = r.get("parts")
        if parts and len(parts) > 1 and r["status"] == st.RUNNING:  # one segment per connection, like IDM
            box = opt.rect.adjusted(8, opt.rect.height() // 2 - 5, -8, -(opt.rect.height() // 2 - 5))
            n = len(parts)
            seg = box.width() / n
            p.setPen(Qt.NoPen)
            for i, f in enumerate(parts):
                x = int(box.x() + i * seg)
                w = max(int(seg) - 1, 1)
                p.setBrush(QColor(T.line))
                p.drawRect(x, box.y(), w, box.height())
                if f > 0:
                    p.setBrush(QColor(T.accent))
                    p.drawRect(x, box.y(), max(int(w * min(f, 1)), 1), box.height())
        elif r["status"] in (st.RUNNING, st.DONE) or r["pct"]:
            p.setRenderHint(QPainter.Antialiasing)
            box = opt.rect.adjusted(8, opt.rect.height() // 2 - 3, -8, -(opt.rect.height() // 2 - 3))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.line))
            p.drawRoundedRect(box, 3, 3)
            w = int(box.width() * min(r["pct"], 100) / 100)
            if w > 0:
                p.setBrush(QColor(T.accent))
                p.drawRoundedRect(box.x(), box.y(), w, box.height(), 3, 3)


def label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    w = QLabel(text)
    if name:
        w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


def rule() -> QFrame:
    f = QFrame()
    f.setObjectName("rule")
    return f


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"MarkGrab {__version__}")
        self.resize(1260, 800)
        self.setMinimumSize(1020, 660)
        self.settings = QSettings("MarkGrab", "MarkGrab")
        self.db = st.State()
        self.bridge = Bridge()
        self.cfg = engine.Config(out_dir="")
        self.mgr = Manager(self.db, self.cfg, self.bridge.update.emit, self.bridge.idle.emit)
        self.pending_updates: dict[str, tuple] = {}
        self.counts: dict[str, int] = {}
        self.t_run = 0.0
        self.done_at_start = 0
        self.stopping = False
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

    # ---- layout --------------------------------------------------------------------------
    def _build(self) -> None:
        root = QWidget(objectName="root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_side())
        outer.addWidget(self._build_main(), 1)

    def _build_side(self) -> QWidget:
        side = QWidget(objectName="side")
        sl = QVBoxLayout(side)
        sl.setContentsMargins(20, 20, 20, 20)
        sl.setSpacing(10)
        sl.addWidget(label("MarkGrab", "h1"))
        sl.addWidget(label("Download the videos from your bookmarks.", "muted", True))
        sl.addSpacing(6)

        sl.addWidget(label("Browsers", "h2"))
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setMinimumHeight(140)
        remembered = self.settings.value("checked", None)
        by_browser: dict[str, QTreeWidgetItem] = {}
        for s in self.sources:
            top = by_browser.get(s.browser)
            if top is None:
                top = QTreeWidgetItem([s.browser])
                top.setFlags(top.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
                self.tree.addTopLevelItem(top)
                top.setExpanded(True)
                by_browser[s.browser] = top
            item = QTreeWidgetItem([s.profile])
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            on = remembered is None or s.path in (remembered or [])
            item.setCheckState(0, Qt.Checked if on else Qt.Unchecked)
            item.setData(0, Qt.UserRole, s)
            top.addChild(item)
        sl.addWidget(self.tree)
        if not self.sources:
            sl.addWidget(label("No browser profiles found. Add an exported bookmarks .html file.", "muted", True))
        self.files: list[bookmarks.Source] = []
        row = QHBoxLayout()
        add = QPushButton("Add file")
        add.setToolTip("Add an exported bookmarks .html file")
        add.clicked.connect(self._add_file)
        self.scan_btn = QPushButton("Scan bookmarks")
        self.scan_btn.setObjectName("primary")
        self.scan_btn.clicked.connect(self._scan)
        row.addWidget(add)
        row.addWidget(self.scan_btn, 1)
        sl.addLayout(row)

        sl.addSpacing(6)
        sl.addWidget(rule())
        sl.addSpacing(2)
        sl.addWidget(label("Save to", "h2"))
        self.out = QLineEdit(self.settings.value("out", os.path.join(os.path.expanduser("~"), "Videos", "MarkGrab")))
        pick = QPushButton("Browse")
        pick.clicked.connect(self._pick_out)
        r2 = QHBoxLayout()
        r2.addWidget(self.out, 1)
        r2.addWidget(pick)
        sl.addLayout(r2)

        sl.addSpacing(6)
        sl.addWidget(rule())
        sl.addSpacing(2)
        sl.addWidget(label("Settings", "h2"))
        sl.addWidget(label("Speed preset"))
        self.preset = QComboBox()
        for name, _files, _chunks in PRESETS:
            self.preset.addItem(name)
        self.preset.addItem("Custom")
        self.preset.setToolTip("Downloads at once = different links at the same time. Chunks per file = "
                               "connections used for one file. Lower both if your network gets saturated.")
        sl.addWidget(self.preset)
        sl.addWidget(label("Downloads at once (different links)", "muted"))
        self.par = QSlider(Qt.Horizontal)
        self.par.setRange(1, MAX_WORKERS)
        self.par_box = QSpinBox()
        self.par_box.setRange(1, MAX_WORKERS)
        row = QHBoxLayout()
        row.addWidget(self.par, 1)
        row.addWidget(self.par_box)
        sl.addLayout(row)
        sl.addWidget(label("Chunks per file (parallel parts)", "muted"))
        self.chunk_box = QSpinBox()
        self.chunk_box.setRange(1, MAX_CHUNKS)
        sl.addWidget(self.chunk_box)
        self.par.valueChanged.connect(self.par_box.setValue)
        self.par_box.valueChanged.connect(self.par.setValue)
        self.par_box.valueChanged.connect(self._sync_preset)
        self.chunk_box.valueChanged.connect(self._sync_preset)
        self.preset.activated.connect(self._pick_preset)
        self.par.setValue(int(self.settings.value("workers", MAX_WORKERS)))
        self.chunk_box.setValue(int(self.settings.value("chunks", MAX_CHUNKS)))
        self._sync_preset()
        self.deep = QCheckBox("Deep detection")
        self.deep.setChecked(self.settings.value("deep", "true") == "true")
        self.deep.setToolTip("When a page shows no video, open it in a hidden browser, press play and watch the network.")
        sl.addWidget(self.deep)
        sl.addWidget(label("Cookies for logged-in videos", "muted"))
        self.cookies = QComboBox()
        self.cookies.addItems(["Off", "Firefox", "Chrome", "Edge", "Opera"])
        self.cookies.setCurrentText(self.settings.value("cookies", "Off"))
        sl.addWidget(self.cookies)
        sl.addWidget(label("Proxy, if your network blocks sites", "muted"))
        self.proxy_edit = QLineEdit(self.settings.value("proxy", ""))
        self.proxy_edit.setPlaceholderText("socks5://127.0.0.1:1080 (optional)")
        sl.addWidget(self.proxy_edit)
        sl.addStretch()
        sl.addWidget(label("Videos are saved as mp4, 720p or lower.", "muted", True))
        scroll = QScrollArea()  # the settings are taller than a small window: scroll instead of squashing
        scroll.setWidget(side)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFixedWidth(356)
        scroll.setStyleSheet(f"QScrollArea {{ background: {T.surface}; border-right: 1px solid {T.line}; }}")
        return scroll

    def _build_main(self) -> QWidget:
        main = QWidget()
        ml = QVBoxLayout(main)
        ml.setContentsMargins(24, 20, 24, 16)
        ml.setSpacing(12)

        top = QHBoxLayout()
        self.status = label("Choose your browsers, then press Scan bookmarks.", "muted", True)
        top.addWidget(self.status, 1)
        self.retry_btn = QPushButton("Retry problems")
        self.retry_btn.clicked.connect(self._retry)
        self.open_btn = QPushButton("Open folder")
        self.open_btn.clicked.connect(self._open_folder)
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.clicked.connect(self._pause)
        self.pause_btn.hide()
        self.start_btn = QPushButton("Start")
        self.start_btn.setObjectName("primary")
        self.start_btn.setMinimumWidth(200)
        self.start_btn.clicked.connect(self._start)
        self.pause_btn.setMinimumWidth(200)
        for b in (self.retry_btn, self.open_btn, self.pause_btn, self.start_btn):
            top.addWidget(b)
        ml.addLayout(top)

        self.banner = label("", "banner", True)
        self.banner.hide()
        ml.addWidget(self.banner)

        prog = QHBoxLayout()
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar_label = label("", "muted")
        prog.addWidget(self.bar, 1)
        prog.addWidget(self.bar_label)
        ml.addLayout(prog)

        tabs = QHBoxLayout()
        tabs.setSpacing(4)
        self.tab_btns: dict[str, QPushButton] = {}
        grp = QButtonGroup(self)
        for name, mode in TABS:
            b = QPushButton(name)
            b.setObjectName("tab")
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, m=mode: self._set_filter(m))
            grp.addButton(b)
            tabs.addWidget(b)
            self.tab_btns[mode] = b
        self.tab_btns["Unfinished"].setChecked(True)
        tabs.addStretch()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search links")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(240)
        self.search.textChanged.connect(self._set_search)
        tabs.addWidget(self.search)
        ml.addLayout(tabs)

        self.model, self.proxy = JobModel(), FilterProxy()
        self.model.parts = self.mgr.parts
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setItemDelegateForColumn(3, BarDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideRight)
        h = self.table.horizontalHeader()
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        for c in (1, 2, 3):
            h.setSectionResizeMode(c, QHeaderView.Interactive)
        self.table.setColumnWidth(1, 170)
        self.table.setColumnWidth(2, 150)
        self.table.setColumnWidth(3, 200)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.table.doubleClicked.connect(self._open_row)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._show_detail())

        self.empty = label("", "empty", True)
        self.empty.setAlignment(Qt.AlignCenter)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty)
        ml.addWidget(self.stack, 1)

        self.detail = label("Select a link to see its address and any error.", "detail", True)
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        ml.addWidget(self.detail)
        return main

    # ---- scan ------------------------------------------------------------------------------
    def _checked_sources(self) -> list[bookmarks.Source]:
        out = []
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                if top.child(j).checkState(0) == Qt.Checked:
                    out.append(top.child(j).data(0, Qt.UserRole))
        return out + self.files

    def _add_file(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Bookmarks file", "", "Bookmarks (*.html *.htm)")
        for p in paths:
            self.files.append(bookmarks.html_source(p))
        if paths:
            self.status.setText(f"Added {len(paths)} bookmarks file(s). Press Scan bookmarks.")

    def _pick_preset(self, i: int) -> None:
        if i < len(PRESETS):
            _n, files, chunks = PRESETS[i]
            self.par.setValue(files)
            self.chunk_box.setValue(chunks)

    def _sync_preset(self, *_) -> None:
        cur = (self.par_box.value(), self.chunk_box.value())
        idx = next((i for i, (_n, f, c) in enumerate(PRESETS) if (f, c) == cur), len(PRESETS))
        self.preset.setCurrentIndex(idx)

    def _pick_out(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Save videos to", self.out.text())
        if d:
            self.out.setText(d)

    def _scan(self) -> None:
        sources = self._checked_sources()
        if not sources:
            self.status.setText("Tick at least one browser profile first.")
            return
        self.scan_btn.setEnabled(False)
        self.status.setText("Reading bookmarks...")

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
        self._reload()
        msg = (f"{r['found']:,} bookmarks read. {r['dupes']:,} duplicates removed, {r['done']:,} already downloaded "
               f"and skipped, {r['new']:,} new links added.")
        if r["errors"]:
            msg += "  Could not read: " + "; ".join(r["errors"])
        self.status.setText(msg)
        self.settings.setValue("checked", [s.path for s in self._checked_sources()])

    # ---- state -------------------------------------------------------------------------------
    def _reload(self) -> None:
        self.model.load(self.db.rows())
        self.proxy.invalidate()
        self._refresh()

    def _refresh(self) -> None:
        """Counts, tabs, progress bar, banner, buttons. Cheap enough to run once a second."""
        c = self.counts = self.db.counts()
        pend, run, done = c.get(st.PENDING, 0), c.get(st.RUNNING, 0), c.get(st.DONE, 0)
        bad = c.get(st.FAILED, 0) + c.get(st.NOMEDIA, 0)
        total = sum(c.values())
        n = {"Unfinished": pend + run + bad, "Downloading": run, "Finished": done, "Problems": bad, "All": total}
        for (name, mode) in TABS:
            self.tab_btns[mode].setText(f"{name}  {n[mode]:,}")
        self.bar.setRange(0, max(total, 1))
        self.bar.setValue(done)
        text = f"{done:,} of {total:,} finished" if total else ""
        if self.mgr.running and done > self.done_at_start and pend + run:
            rate = (done - self.done_at_start) / max(time.monotonic() - self.t_run, 1)
            text += f", {fmt_eta((pend + run) / rate)} left"
        self.bar_label.setText(text)
        unreach = self.db.count_unreachable()
        if unreach:
            self.banner.setText(f"{unreach:,} links could not be opened because their sites are unreachable from this "
                                "network. Turn on a VPN or set a proxy in Settings, then press Retry problems.")
        self.banner.setVisible(bool(unreach))
        self.retry_btn.setEnabled(bad > 0 and not self.mgr.running)
        self._sync_buttons()
        self._update_empty()

    def _sync_buttons(self) -> None:
        waiting = self.counts.get(st.PENDING, 0) + self.counts.get(st.RUNNING, 0)
        running = self.mgr.running
        self.start_btn.setVisible(not running)
        self.pause_btn.setVisible(running)
        self.pause_btn.setEnabled(not self.stopping)
        self.pause_btn.setText("Pausing..." if self.stopping else "Pause")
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
            self.empty.setText("Nothing in this view.")
        else:
            self.empty.setText("No links yet.\n\nTick the browsers on the left, press Scan bookmarks, "
                               "then press Start.\nDuplicates are removed and finished links are skipped on resume.")
        self.stack.setCurrentWidget(self.empty)

    def _tick(self) -> None:
        if self.mgr.running:
            self._refresh()

    # ---- run control -------------------------------------------------------------------------
    def _start(self) -> None:
        out = self.out.text().strip()
        try:
            os.makedirs(out, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "MarkGrab", f"Cannot use that folder: {e}")
            return
        self.cfg.out_dir, self.cfg.workers, self.cfg.chunks = out, self.par.value(), self.chunk_box.value()
        self.cfg.use_browser_sniff = self.deep.isChecked()
        self.cfg.cookies_browser = None if self.cookies.currentText() == "Off" else self.cookies.currentText().lower()
        self.cfg.proxy = self.proxy_edit.text().strip() or None
        self.stopping = False
        self.t_run, self.done_at_start = time.monotonic(), self.counts.get(st.DONE, 0)
        n = self.mgr.start()
        if not n:
            self.status.setText("Nothing is waiting. Scan your bookmarks first.")
            self._refresh()
            return
        if self.tab_btns["Unfinished"].isChecked():
            self.tab_btns["Downloading"].click()
        self.status.setText(f"Downloading {n:,} links, {min(n, self.cfg.workers)} at a time.")
        self._refresh()

    def _pause(self) -> None:
        self.stopping = True
        self.mgr.pause()
        self.status.setText("Pausing. Partial downloads are kept and continue when you press Resume.")
        self._sync_buttons()

    def _on_idle(self) -> None:
        self.stopping = False
        self._flush()
        self._refresh()
        c = self.counts
        if self.tab_btns["Downloading"].isChecked():
            self.tab_btns["Unfinished"].click()
        self.status.setText(f"Stopped. {c.get(st.DONE, 0):,} finished, {c.get(st.PENDING, 0):,} waiting, "
                            f"{c.get(st.FAILED, 0) + c.get(st.NOMEDIA, 0):,} with problems.")

    def _retry(self) -> None:
        n = self.mgr.retry_failed()
        self._reload()
        self.status.setText(f"{n:,} problem links are waiting again. Press Start." if n else "No problem links to retry.")

    def _open_folder(self) -> None:
        path = self.out.text().strip()
        os.makedirs(path, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    # ---- filtering / detail ------------------------------------------------------------------
    def _set_filter(self, mode: str) -> None:
        self.proxy.mode = mode
        self.proxy.invalidate()
        self._update_empty()

    def _set_search(self, text: str) -> None:
        self.proxy.needle = text.strip().lower()
        self.proxy.invalidate()
        self._update_empty()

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
            m.addAction("Show in folder", lambda: os.startfile(os.path.dirname(r["path"])))
        m.addAction("Open page in browser", lambda: QDesktopServices.openUrl(QUrl(r["url"])))
        m.addAction("Copy link", lambda: QGuiApplication.clipboard().setText(r["url"]))
        if r["error"]:
            m.addAction("Copy error", lambda: QGuiApplication.clipboard().setText(r["error"]))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def closeEvent(self, e) -> None:
        self.settings.setValue("out", self.out.text())
        self.settings.setValue("workers", self.par.value())
        self.settings.setValue("chunks", self.chunk_box.value())
        self.settings.setValue("deep", "true" if self.deep.isChecked() else "false")
        self.settings.setValue("cookies", self.cookies.currentText())
        self.settings.setValue("proxy", self.proxy_edit.text().strip())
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


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(QSS)
    app.setFont(QFont("Segoe UI", 10))
    sys.excepthook = _excepthook
    sys.setswitchinterval(0.001)  # 32 worker threads must not starve the UI thread
    w = Window()
    w.show()
    return app.exec()
