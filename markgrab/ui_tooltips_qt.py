"""Accessible tooltips for every Qt widget. Developed by www.3SVerse.com

install(app) once; afterwards every button, checkbox, radio, combo, spin box,
slider, line edit and tab that has no tooltip of its own gets a plain-language
one (explicit setToolTip() text always wins). Rules (ui-ux-pro-max):
  - shows on hover (Qt's ~700 ms) AND on keyboard focus (~400 ms), so it is
    never hover-only; Esc dismisses it; a touch / pen press shows it at once
  - the text is also set as accessibleDescription so screen readers read it
  - no animation, so reduced-motion is respected; colours come from the
    app's QToolTip stylesheet rule (>= 4.5:1)
"""
from __future__ import annotations

import re

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtWidgets import (QAbstractButton, QAbstractSpinBox, QApplication, QComboBox, QFormLayout, QGridLayout,
                               QLabel, QLayout, QLineEdit, QSlider, QTabBar, QToolTip, QWidget)

# Plain-language explanations for the most common labels. Matched on the
# lower-cased label with accelerators/ellipsis/emoji stripped.
_COMMON = {
    "ok": "Confirm and close this window.",
    "cancel": "Close this window without making any change.",
    "close": "Close this window.",
    "save": "Save your changes.",
    "save as": "Save a copy under a new name or place.",
    "browse": "Pick a file or folder from your computer.",
    "choose": "Pick a file or folder from your computer.",
    "select": "Choose an item.",
    "select all": "Tick every item in the list.",
    "clear": "Empty this field or list.",
    "clear all": "Remove everything from the list.",
    "reset": "Put this back to its default value.",
    "refresh": "Reload the list with the latest data.",
    "reload": "Reload with the latest data.",
    "start": "Begin the job now.",
    "run": "Begin the job now.",
    "stop": "Stop right now. Work already done is kept.",
    "pause": "Pause now. You can continue where it stopped.",
    "resume": "Continue from where it paused.",
    "retry": "Try the failed items again.",
    "open": "Open the selected file or folder.",
    "open folder": "Open the folder where the results are saved.",
    "export": "Save the results to a file.",
    "import": "Load data from a file.",
    "add": "Add a new item.",
    "remove": "Remove the selected item. Your files are not deleted.",
    "delete": "Delete the selected item. This cannot be undone.",
    "edit": "Change the selected item.",
    "copy": "Copy to the clipboard.",
    "paste": "Paste from the clipboard.",
    "login": "Sign in to continue.",
    "log in": "Sign in to continue.",
    "logout": "Sign out of your account.",
    "sign in": "Sign in to continue.",
    "next": "Go to the next step.",
    "back": "Go back to the previous step.",
    "previous": "Go back to the previous step.",
    "help": "Open help for this screen.",
    "settings": "Change how the app behaves.",
    "options": "Change how the app behaves.",
    "about": "Version and credits.",
    "dark": "Switch to the dark look.",
    "light": "Switch to the light look.",
    "theme": "Switch between the light and dark look.",
    "convert": "Convert the selected files now.",
    "process": "Process the selected files now.",
    "check": "Check the selected items now.",
    "download": "Download the selected items.",
    "upload": "Upload the selected items.",
    "send": "Send it now.",
    "apply": "Apply your changes.",
    "update": "Check for or install the latest version.",
    "activate": "Activate your licence on this PC.",
    "copy key": "Copy the licence key to the clipboard.",
    "generate": "Create a new one.",
    "search": "Find matching items.",
}

_ROLE = {
    QAbstractButton: "Click to",
    QComboBox: "Pick an option for",
    QAbstractSpinBox: "Set the number for",
    QSlider: "Drag to set",
    QLineEdit: "Type here:",
    QTabBar: "Show the",
}

_CLEAN = re.compile(r"[&…]|\.\.\.|[^\w\s/\-+]", re.UNICODE)


_GLYPH = {"+": "Increase", "-": "Decrease", "−": "Decrease", "×": "Remove", "x": "Close", "✕": "Close",
          "✓": "Confirm", "⋯": "More options", "⋮": "More options", "…": "More options",
          "‹": "Previous", "›": "Next", "◀": "Previous", "▶": "Play"}


def _neighbor_label(w: QWidget) -> str:
    """Text of the QLabel that sits just before w in its layout (form / grid / box)."""
    par = w.parentWidget()
    lay = par.layout() if par else None
    if lay is None:
        return ""

    def find(l: QLayout):
        for i in range(l.count()):
            it = l.itemAt(i)
            if it.widget() is w:
                return l, i
            sub = it.layout()
            if sub is not None:
                r = find(sub)
                if r:
                    return r
        return None

    hit = find(lay)
    if not hit:
        return ""
    l, i = hit
    if isinstance(l, QFormLayout):
        lab = l.labelForField(w)
        return lab.text() if isinstance(lab, QLabel) else ""
    if isinstance(l, QGridLayout):
        r, c, _, _ = l.getItemPosition(i)
        for cc in range(c - 1, -1, -1):
            it = l.itemAtPosition(r, cc)
            if it and isinstance(it.widget(), QLabel):
                return it.widget().text()
    for j in range(i - 1, max(i - 3, -1), -1):
        ww = l.itemAt(j).widget()
        if isinstance(ww, QLabel) and ww.text().strip() and not ww.pixmap():
            return ww.text()
    return ""


def _label(w: QWidget) -> str:
    text = ""
    if isinstance(w, QAbstractButton):
        text = w.text()
    elif isinstance(w, QLineEdit):
        text = w.placeholderText()
    if not text:
        text = w.accessibleName() or ""
    if isinstance(w, QAbstractButton) and text.strip() in _GLYPH:
        return _GLYPH[text.strip()]
    if not text and not isinstance(w, QAbstractButton):
        text = _neighbor_label(w)
    if not text and isinstance(w, QAbstractButton) and not w.icon().isNull():
        text = w.objectName().replace("_", " ") if w.objectName() else ""
    if not text:
        buddy = w.property("labelText")
        text = buddy if isinstance(buddy, str) else ""
    return _CLEAN.sub("", text).strip()


def describe(w: QWidget) -> str:
    """Plain-language tooltip for widget w ('' if nothing useful is known)."""
    label = _label(w)
    if not label:
        return ""
    key = label.lower()
    if key in _COMMON:
        return _COMMON[key]
    if key in ("increase", "decrease"):
        return f"{label} the value by one step."
    if key in ("more options", "previous", "next", "play", "confirm"):
        return f"{label}."
    if key in ("remove", "close"):
        return _COMMON[key]
    if isinstance(w, QAbstractButton) and w.isCheckable():
        return f"Turn on or off: {label}."
    for cls, lead in _ROLE.items():
        if isinstance(w, cls):
            tail = label if lead.endswith(":") else label[:1].lower() + label[1:]
            return f"{lead} {tail}" + ("" if lead.endswith(":") else ".")
    return ""


class _Tips(QObject):
    def __init__(self, app: QApplication):
        super().__init__(app)
        self._focus_timer = QTimer(self)
        self._focus_timer.setSingleShot(True)
        self._focus_timer.timeout.connect(self._show_focus_tip)
        self._focus_w = None

    @staticmethod
    def _eligible(o: QObject) -> bool:
        return isinstance(o, (QAbstractButton, QAbstractSpinBox, QComboBox, QSlider, QLineEdit, QTabBar))

    def _ensure(self, w: QWidget) -> None:
        if w.toolTip() or w.property("_tt_auto_done"):
            return
        w.setProperty("_tt_auto_done", True)
        tip = describe(w)
        if tip:
            w.setToolTip(tip)
            if not w.accessibleDescription():
                w.setAccessibleDescription(tip)

    def _show_focus_tip(self) -> None:
        w = self._focus_w
        if w is not None and w.hasFocus() and w.toolTip():
            QToolTip.showText(w.mapToGlobal(QPoint(8, w.height())), w.toolTip(), w)

    def eventFilter(self, obj, ev):  # noqa: N802
        try:
            t = ev.type()
            if t in (QEvent.Show, QEvent.Polish, QEvent.ToolTip) and isinstance(obj, QWidget) and self._eligible(obj):
                self._ensure(obj)
            elif t == QEvent.FocusIn and isinstance(obj, QWidget) and self._eligible(obj):
                self._ensure(obj)
                self._focus_w = obj
                self._focus_timer.start(400)
            elif t == QEvent.FocusOut:
                self._focus_timer.stop()
                QToolTip.hideText()
            elif t == QEvent.KeyPress and ev.key() == Qt.Key_Escape and QToolTip.isVisible():
                QToolTip.hideText()
            elif t == QEvent.TouchBegin and isinstance(obj, QWidget) and self._eligible(obj) and obj.toolTip():
                QToolTip.showText(obj.mapToGlobal(QPoint(8, obj.height())), obj.toolTip(), obj)
        except RuntimeError:
            pass  # widget deleted mid-event
        return False


def install(app: QApplication | None = None) -> None:
    app = app or QApplication.instance()
    if app is None or getattr(app, "_3sv_tips", None) is not None:
        return
    tips = _Tips(app)
    app._3sv_tips = tips
    app.installEventFilter(tips)
    for w in app.allWidgets():  # widgets built before install()
        if isinstance(w, QWidget) and tips._eligible(w):
            tips._ensure(w)
