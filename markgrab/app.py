"""MarkGrab: pick browsers, scan bookmarks, drop duplicates, download the videos (mp4, max 720p).

Design tokens live in one place (T). Flat surfaces, one accent colour, sentence-case labels,
visible keyboard focus, no gradients."""
from __future__ import annotations

import os
import sys
import threading
from urllib.parse import urlsplit

from PySide6.QtCore import (QAbstractTableModel, QModelIndex, QObject, QSettings, QSortFilterProxyModel, Qt,
                            QTimer, QUrl, Signal)
from PySide6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog, QFrame,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
                               QPushButton, QSlider, QStyle, QStyledItemDelegate, QTableView, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from . import __version__, bookmarks, engine, state as st
from .manager import MAX_WORKERS, Manager


class T:  # design tokens
    bg, surface, surface2, line = "#12151a", "#1a1e25", "#232933", "#2d3440"
    text, muted = "#e9edf2", "#96a0b0"
    accent, accent_text = "#3ddc97", "#08140e"
    warn, danger = "#f2b84b", "#ff7070"
    font = "Segoe UI Variable Text, Segoe UI, sans-serif"


QSS = f"""
* {{ font-family: {T.font}; font-size: 13px; color: {T.text}; }}
QMainWindow, QWidget#root {{ background: {T.bg}; }}
QWidget#side {{ background: {T.surface}; border-right: 1px solid {T.line}; }}
QLabel#h1 {{ font-size: 20px; font-weight: 600; }}
QLabel#h2 {{ font-size: 14px; font-weight: 600; }}
QLabel#muted, QLabel#statLabel {{ color: {T.muted}; }}
QLabel#statValue {{ font-size: 20px; font-weight: 600; }}
QFrame#rule {{ background: {T.line}; max-height: 1px; min-height: 1px; }}
QFrame#vrule {{ background: {T.line}; max-width: 1px; min-width: 1px; }}
QPushButton {{ background: {T.surface2}; border: 1px solid {T.line}; border-radius: 8px; padding: 8px 14px; }}
QPushButton:hover {{ border-color: {T.muted}; }}
QPushButton:disabled {{ color: {T.muted}; background: {T.surface}; }}
QPushButton:focus {{ border: 2px solid {T.accent}; padding: 7px 13px; }}
QPushButton#primary {{ background: {T.accent}; border-color: {T.accent}; color: {T.accent_text}; font-weight: 600; }}
QPushButton#primary:disabled {{ background: {T.surface2}; border-color: {T.line}; color: {T.muted}; }}
QLineEdit, QComboBox {{ background: {T.bg}; border: 1px solid {T.line}; border-radius: 8px; padding: 7px 10px; }}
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

LABEL = {st.PENDING: "Waiting", st.RUNNING: "Downloading", st.DONE: "Done", st.FAILED: "Failed",
         st.NOMEDIA: "No video found"}
COLOR = {st.DONE: T.accent, st.FAILED: T.danger, st.NOMEDIA: T.warn, st.RUNNING: T.text, st.PENDING: T.muted}
COLS = ["Title", "Site", "Status", "Progress"]
FILTERS = ["Unfinished", "All", "Finished", "Problems"]


class Bridge(QObject):  # worker threads -> Qt thread
    update = Signal(str, str, float, str, str)
    idle = Signal()
    scanned = Signal(object)


class JobModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.rows: list[dict] = []
        self.pos: dict[str, int] = {}

    def load(self, db_rows: list[tuple]) -> None:
        self.beginResetModel()
        self.rows = [dict(key=k, url=u, title=t or u, site=urlsplit(u).hostname or "", status=s, path=p, error=e,
                          pct=100.0 if s == st.DONE else 0.0, text="", old=(s == st.DONE))
                     for k, u, t, _src, s, p, e in db_rows]
        self.pos = {r["key"]: i for i, r in enumerate(self.rows)}
        self.endResetModel()

    def apply(self, ups: dict[str, tuple]) -> None:
        for key, (status, pct, text, path) in ups.items():
            i = self.pos.get(key)
            if i is None:
                continue
            r = self.rows[i]
            r.update(status=status, pct=pct, text=text)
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
            return r["error"] or r["url"] if c in (0, 2) else r["url"]
        elif role == Qt.UserRole:
            return r


class FilterProxy(QSortFilterProxyModel):
    mode = "Unfinished"

    def filterAcceptsRow(self, row, parent):
        r = self.sourceModel().rows[row]
        s = r["status"]
        if self.mode == "All":
            return True
        if self.mode == "Finished":
            return s == st.DONE
        if self.mode == "Problems":
            return s in (st.FAILED, st.NOMEDIA)
        return not (s == st.DONE and r["old"])  # Unfinished: hide links finished in earlier runs


class BarDelegate(QStyledItemDelegate):
    def paint(self, p: QPainter, opt, index):
        r = index.data(Qt.UserRole)
        if opt.state & QStyle.State_Selected:
            p.fillRect(opt.rect, QColor(T.surface2))
        if r["status"] in (st.RUNNING, st.DONE) or r["pct"]:
            p.setRenderHint(QPainter.Antialiasing)
            box = opt.rect.adjusted(8, opt.rect.height() // 2 - 3, -8, -(opt.rect.height() // 2 - 3))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.line))
            p.drawRoundedRect(box, 3, 3)
            w = int(box.width() * min(r["pct"], 100) / 100)
            if w > 0:
                p.setBrush(QColor(T.accent if r["status"] != st.FAILED else T.danger))
                p.drawRoundedRect(box.x(), box.y(), w, box.height(), 3, 3)


def label(text: str, name: str = "") -> QLabel:
    w = QLabel(text)
    if name:
        w.setObjectName(name)
    return w


def rule(vertical: bool = False) -> QFrame:
    f = QFrame()
    f.setObjectName("vrule" if vertical else "rule")
    return f


class Stat(QWidget):
    def __init__(self, title: str):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.value = label("0", "statValue")
        lay.addWidget(self.value)
        lay.addWidget(label(title, "statLabel"))

    def set(self, n: int) -> None:
        self.value.setText(f"{n:,}")


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"MarkGrab {__version__}")
        self.resize(1240, 780)
        self.settings = QSettings("MarkGrab", "MarkGrab")
        self.db = st.State()
        self.bridge = Bridge()
        self.cfg = engine.Config(out_dir="")
        self.mgr = Manager(self.db, self.cfg, self.bridge.update.emit, self.bridge.idle.emit)
        self.pending_updates: dict[str, tuple] = {}
        self.stats = {"found": 0, "dupes": 0, "done_before": 0}
        self.sources = bookmarks.list_sources()
        self._build()
        self.bridge.update.connect(self._on_update)
        self.bridge.idle.connect(self._on_idle)
        self.bridge.scanned.connect(self._on_scanned)
        self.flush = QTimer(self, interval=200, timeout=self._flush)
        self.flush.start()
        self._reload()
        left = self.db.counts().get(st.PENDING, 0)
        if left:
            self.status.setText(f"{left:,} unfinished links from your last session are ready. Press Start to resume.")

    # ---- layout --------------------------------------------------------------------------
    def _build(self) -> None:
        root = QWidget(objectName="root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        side = QWidget(objectName="side")
        side.setFixedWidth(340)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(20, 20, 20, 20)
        sl.setSpacing(10)
        sl.addWidget(label("MarkGrab", "h1"))
        sl.addWidget(label("Download the videos from your bookmarks.", "muted"))
        sl.addSpacing(8)
        sl.addWidget(label("1. Choose browsers", "h2"))
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setMinimumHeight(150)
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
        self.files: list[bookmarks.Source] = []
        row = QHBoxLayout()
        add = QPushButton("Add bookmarks file")
        add.clicked.connect(self._add_file)
        self.scan_btn = QPushButton("Scan bookmarks")
        self.scan_btn.setObjectName("primary")
        self.scan_btn.clicked.connect(self._scan)
        row.addWidget(add)
        row.addWidget(self.scan_btn)
        sl.addLayout(row)
        if not self.sources:
            sl.addWidget(label("No browser profiles found. Add an exported bookmarks .html file.", "muted"))

        sl.addSpacing(8)
        sl.addWidget(label("2. Save to", "h2"))
        self.out = QLineEdit(self.settings.value("out", os.path.join(os.path.expanduser("~"), "Videos", "MarkGrab")))
        pick = QPushButton("Browse")
        pick.clicked.connect(self._pick_out)
        r2 = QHBoxLayout()
        r2.addWidget(self.out)
        r2.addWidget(pick)
        sl.addLayout(r2)

        sl.addSpacing(8)
        sl.addWidget(label("3. Settings", "h2"))
        self.par_label = label("")
        sl.addWidget(self.par_label)
        self.par = QSlider(Qt.Horizontal)
        self.par.setRange(1, MAX_WORKERS)
        self.par.setValue(int(self.settings.value("workers", MAX_WORKERS)))
        self.par.valueChanged.connect(lambda v: self.par_label.setText(f"Parallel downloads: {v}"))
        self.par_label.setText(f"Parallel downloads: {self.par.value()}")
        sl.addWidget(self.par)
        self.deep = QCheckBox("Deep detection")
        self.deep.setChecked(self.settings.value("deep", "true") == "true")
        sl.addWidget(self.deep)
        note = label("When a page shows no video, open it in a hidden browser, press play and watch the network.", "muted")
        note.setWordWrap(True)
        sl.addWidget(note)
        sl.addWidget(label("Cookies for logged-in videos", "muted"))
        self.cookies = QComboBox()
        self.cookies.addItems(["Off", "Firefox", "Chrome", "Edge", "Opera"])
        self.cookies.setCurrentText(self.settings.value("cookies", "Off"))
        sl.addWidget(self.cookies)
        sl.addWidget(label("Proxy, if your network blocks some sites", "muted"))
        self.proxy = QLineEdit(self.settings.value("proxy", ""))
        self.proxy.setPlaceholderText("socks5://127.0.0.1:1080  (optional)")
        sl.addWidget(self.proxy)
        sl.addWidget(label("Videos are saved as mp4, 720p or lower.", "muted"))
        sl.addStretch()
        outer.addWidget(side)

        main = QWidget()
        ml = QVBoxLayout(main)
        ml.setContentsMargins(24, 20, 24, 20)
        ml.setSpacing(14)
        strip = QHBoxLayout()
        strip.setSpacing(24)
        self.s_found, self.s_dupes, self.s_before = Stat("Links found"), Stat("Duplicates removed"), Stat("Already downloaded")
        self.s_wait, self.s_done, self.s_bad = Stat("Waiting"), Stat("Finished"), Stat("Problems")
        for i, s in enumerate((self.s_found, self.s_dupes, self.s_before, self.s_wait, self.s_done, self.s_bad)):
            if i == 3:
                strip.addWidget(rule(True))
            strip.addWidget(s)
        strip.addStretch()
        ml.addLayout(strip)

        bar = QHBoxLayout()
        self.filter = QComboBox()
        self.filter.addItems(FILTERS)
        self.filter.currentTextChanged.connect(self._set_filter)
        bar.addWidget(label("Show", "muted"))
        bar.addWidget(self.filter)
        bar.addStretch()
        self.retry_btn = QPushButton("Retry problems")
        self.retry_btn.clicked.connect(self._retry)
        self.open_btn = QPushButton("Open folder")
        self.open_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.out.text())))
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.setEnabled(False)
        self.pause_btn.clicked.connect(self._pause)
        self.start_btn = QPushButton("Start")
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self._start)
        for b in (self.retry_btn, self.open_btn, self.pause_btn, self.start_btn):
            bar.addWidget(b)
        ml.addLayout(bar)

        self.model, self.proxy = JobModel(), FilterProxy()
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setItemDelegateForColumn(3, BarDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setShowGrid(False)
        h = self.table.horizontalHeader()
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(1, QHeaderView.Interactive)
        h.setSectionResizeMode(2, QHeaderView.Interactive)
        h.setSectionResizeMode(3, QHeaderView.Interactive)
        self.table.setColumnWidth(1, 170)
        self.table.setColumnWidth(2, 150)
        self.table.setColumnWidth(3, 200)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.table.doubleClicked.connect(self._open_row)
        ml.addWidget(self.table, 1)
        self.status = label("Choose your browsers, then press Scan bookmarks.", "muted")
        self.status.setWordWrap(True)
        ml.addWidget(self.status)
        outer.addWidget(main, 1)

    # ---- actions -------------------------------------------------------------------------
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
            for s in sources:
                try:
                    links += bookmarks.read_links(s)
                except Exception as e:
                    errors.append(f"{s.label}: {e}")
            unique, removed = bookmarks.dedupe(links)
            new, done = self.mgr.add_links(unique)
            self.bridge.scanned.emit(dict(found=len(links), dupes=removed, new=new, done=done, errors=errors))

        threading.Thread(target=work, daemon=True).start()

    def _on_scanned(self, r: dict) -> None:
        self.scan_btn.setEnabled(True)
        self.stats = {"found": r["found"], "dupes": r["dupes"], "done_before": r["done"]}
        self._reload()
        msg = (f"{r['found']:,} bookmarks read, {r['dupes']:,} duplicates removed, {r['done']:,} already downloaded "
               f"and skipped, {r['new']:,} new. Press Start.")
        if r["errors"]:
            msg += "  Could not read: " + "; ".join(r["errors"])
        self.status.setText(msg)
        self.settings.setValue("checked", [s.path for s in self._checked_sources()])

    def _reload(self) -> None:
        self.model.load(self.db.rows())
        self.proxy.invalidate()
        self._stats()

    def _stats(self) -> None:
        c = self.db.counts()
        self.s_found.set(self.stats["found"])
        self.s_dupes.set(self.stats["dupes"])
        self.s_before.set(self.stats["done_before"])
        self.s_wait.set(c.get(st.PENDING, 0) + c.get(st.RUNNING, 0))
        self.s_done.set(c.get(st.DONE, 0))
        self.s_bad.set(c.get(st.FAILED, 0) + c.get(st.NOMEDIA, 0))

    def _start(self) -> None:
        out = self.out.text().strip()
        try:
            os.makedirs(out, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "MarkGrab", f"Cannot use that folder: {e}")
            return
        self.cfg.out_dir, self.cfg.workers = out, self.par.value()
        self.cfg.use_browser_sniff = self.deep.isChecked()
        self.cfg.cookies_browser = None if self.cookies.currentText() == "Off" else self.cookies.currentText().lower()
        self.cfg.proxy = self.proxy.text().strip() or None
        n = self.mgr.start()
        if not n:
            self.status.setText("Nothing waiting. Scan bookmarks first, or press Retry problems.")
            return
        self.start_btn.setEnabled(False)
        self.pause_btn.setEnabled(True)
        self.status.setText(f"Downloading {n:,} links, {min(n, self.cfg.workers)} at a time.")

    def _pause(self) -> None:
        self.mgr.pause()
        self.pause_btn.setEnabled(False)
        self.status.setText("Pausing. Partial downloads are kept and continue when you press Start.")

    def _on_idle(self) -> None:
        self._flush()
        self.start_btn.setEnabled(True)
        self.pause_btn.setEnabled(False)
        c = self.db.counts()
        left = c.get(st.PENDING, 0)
        self.status.setText(f"Stopped. {c.get(st.DONE, 0):,} finished, {left:,} waiting, "
                            f"{c.get(st.FAILED, 0) + c.get(st.NOMEDIA, 0):,} with problems.")

    def _retry(self) -> None:
        self.mgr.retry_failed()
        self._reload()
        self.status.setText("Problem links are waiting again. Press Start.")

    def _set_filter(self, mode: str) -> None:
        self.proxy.mode = mode
        self.proxy.invalidate()

    # ---- live updates --------------------------------------------------------------------
    def _on_update(self, key, status, pct, text, path) -> None:
        self.pending_updates[key] = (status, pct, text, path)

    def _flush(self) -> None:
        if self.pending_updates:
            ups, self.pending_updates = self.pending_updates, {}
            self.model.apply(ups)
            self._stats()

    # ---- row menu ------------------------------------------------------------------------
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
        self.settings.setValue("deep", "true" if self.deep.isChecked() else "false")
        self.settings.setValue("cookies", self.cookies.currentText())
        self.settings.setValue("proxy", self.proxy.text().strip())
        self.settings.setValue("checked", [s.path for s in self._checked_sources()])
        self.mgr.pause()  # running jobs return to 'pending' and resume next time
        self.db._db.commit()
        e.accept()
        QTimer.singleShot(1500, lambda: os._exit(0))  # do not wait for threads stuck in a network call


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(QSS)
    app.setFont(QFont("Segoe UI", 10))
    w = Window()
    w.show()
    return app.exec()
