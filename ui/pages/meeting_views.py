"""Meetings page parts (the route is ui/pages/meetings.py): shared small widgets,
the live view (a recording in progress) and the notes view (one saved meeting).

Both views are driven by the page (``page`` below is meetings.MeetingsPage):
they read the app's MeetingSession through ``page.session()`` and never stop a
recording on their own - hiding the page or closing the window leaves it
running. Disk work (reading a meeting, exports, saving My notes) runs on a
worker thread through BgRunner; set ``SYNC_BG = True`` in tests to run it
inline.
"""

import hashlib
import html as html_mod
import logging
import math
import os
import re
import tempfile
import threading
from collections import deque

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QDesktopServices, QGuiApplication, QKeySequence, QLinearGradient, QPainter, QPen,
                           QPixmap, QPolygonF, QRegion, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextFormat)
from PySide6.QtWidgets import (QApplication, QBoxLayout, QCheckBox, QComboBox, QFileDialog, QFrame,
                               QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit, QMenu, QPlainTextEdit,
                               QProgressBar, QScrollArea, QSizePolicy, QStackedWidget, QTextBrowser, QTextEdit,
                               QToolButton, QVBoxLayout, QWidget)

import meeting_titles
import rich_text
from app_info import APP_NAME
from ui import privacy_prompt, theme
from ui.components import clipboard as rich_clipboard
from ui.components import (AudioPlayer, Button, Card, Chip, Divider, IconButton, Keycaps, PageHeader, ProTag,
                           Segmented, Toggle, icons, label, mini_prompt)
from ui.components.page import ElidedTitle
# The glyph kit moved to ui/components/glyphs.py so Home can draw it without this file; every name stays
# importable from here (the Meetings page and the tests use them as ``views.<name>``).
from ui.components.glyphs import (CALL_TONES, GoogleTile, _CACHE, _GLYPHS, _dpr, call_mark, call_name,  # noqa: F401
                                  calendar_label, dot_icon, dot_label, dot_pixmap, glyph, google_label, google_pixmap,
                                  icon_label)
from ui.pages import meeting_people_ui, meeting_speakers_ui

logger = logging.getLogger("transcribe")

SYNC_BG = False            # tests: run background work inline
FLASH_MS = 1800            # how long "Copied" and friends stay up
FLASH_ERROR_MS = 5000      # a failure to read: the Notion errors
FLASH_MIN_W = 160          # the flash line wraps rather than get narrower than this
NOTE_MS = 6000             # how long the one line about how a speaker pass ended stays up (the header's note)
NOTION_THEN = "Send this meeting"       # the Notion sheet's button when it was opened from here
NOTION_REASONS = ("auth", "no_access", "rate", "offline", "full")      # telemetry: why a send failed (else "other")
ARTICLE_MAX_W = 620                 # the notes card stops growing here (it reads best at this width)
CHAT_MIN_W, CHAT_MAX_W = 320, 520   # the notes view's right column (the chat above People and the recording)
CHAT_H, CHAT_H_NARROW = 420, 440    # the chat card's height: at least, and when it sits below the notes
NARROW_W, WIDE_W = 852, 868         # the page is narrower than this: the column goes below the notes (the second
                                    # number is where it goes back: no flicker while a scroll bar comes and goes)

# ── words ────────────────────────────────────────────────────────────────────
LANGS = (("auto", "Detect automatically"), ("multi", "Mixed languages"), ("en", "English"),
         ("ar", "Arabic"), ("hy", "Armenian"), ("fr", "French"), ("de", "German"),
         ("ru", "Russian"), ("es", "Spanish"))
LANG_LABEL = dict(LANGS)
# meeting_session audio modes -> (plain words, leading icons)
AUDIO_MODES = {
    "smart_meeting": ("Both sides of the call", ("mic", "volume")),
    "default_mic": ("Only my microphone", ("mic",)),
    "system_only": ("Only the call's sound", ("volume",)),
}
NOTICE_TEXT = "Heads up: I'm using %s to take notes on this call." % APP_NAME
CONSENT_KEY = "meeting_consent_reminder"       # the setting that turns the "let everyone know" lines on
UPSELL_RECORD = "Meeting recording"


def lang_name(code):
    """'en' -> 'English'; '' / 'auto' -> ''."""
    code = str(code or "").strip()
    if not code or code == "auto":
        return ""
    return LANG_LABEL.get(code, code.upper() if len(code) <= 3 else code)


def fmt_duration(sec):
    """42 min / 1 h 05 min / 25 s (the list and the notes header)."""
    try:
        sec = max(0, int(sec or 0))
    except (TypeError, ValueError):
        sec = 0
    if sec < 60:
        return "%d s" % sec
    if sec < 3600:
        return "%d min" % max(1, int(round(sec / 60.0)))
    h, rem = divmod(sec, 3600)
    return "%d h %02d min" % (h, rem // 60)


def fmt_clock(sec):
    """12:34 or 1:02:03 (the live timer, the audio card)."""
    sec = max(0, int(sec or 0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return "%d:%02d:%02d" % (h, m, s) if h else "%d:%02d" % (m, s)


def parse_started(text):
    from datetime import datetime
    try:
        return datetime.strptime(str(text or "")[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def fmt_when(started, with_time=True):
    """'2026-09-29 11:00:00' -> 'Tue 29 Sep · 11:00' (or 'Tue 29 Sep')."""
    dt = parse_started(started)
    if dt is None:
        return str(started or "")
    day = "%s %d %s" % (dt.strftime("%a"), dt.day, dt.strftime("%b"))
    return "%s · %s" % (day, dt.strftime("%H:%M")) if with_time else day


# ── background work ──────────────────────────────────────────────────────────
class BgRunner(QObject):
    """fn() on a worker thread, on_done(result, error) back on the GUI thread.
    A runner parented to a view dies with it, and late results are dropped."""

    _done = Signal(int, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cbs = {}
        self._n = 0
        self._done.connect(self._finish)

    def run(self, fn, on_done=None):
        self._n += 1
        token = self._n
        self._cbs[token] = on_done
        if SYNC_BG:
            res, err = self._call(fn)
            self._finish(token, res, err)
            return token

        def work():
            res, err = self._call(fn)
            try:
                self._done.emit(token, res, err)
            except RuntimeError:
                pass                    # the view is gone

        threading.Thread(target=work, daemon=True, name="gusan-meetings").start()
        return token

    @staticmethod
    def _call(fn):
        try:
            return fn(), None
        except Exception as e:          # noqa: BLE001 - reported to the caller
            logger.warning("Meetings background task failed", exc_info=True)
            return None, e

    def _finish(self, token, res, err):
        cb = self._cbs.pop(token, None)
        if cb is not None:
            try:
                cb(res, err)
            except Exception:
                logger.warning("Meetings background result failed", exc_info=True)


def atomic_write(path, text):
    """Write a small text file through a temp file + one rename."""
    folder = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".gusan.", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


_WRITE_LOCK = threading.Lock()
_WRITTEN = {}                   # path -> newest version on disk
_VERSION = [0]


def next_version():
    """A ticket taken on the GUI thread when a change is made (see write_latest)."""
    _VERSION[0] += 1
    return _VERSION[0]


def write_latest(path, text, version):
    """atomic_write, but an older change that reaches the disk late never
    overwrites a newer one (two quick ticks run on two worker threads)."""
    with _WRITE_LOCK:
        key = os.path.normcase(os.path.abspath(path))
        if _WRITTEN.get(key, 0) > version:
            return False
        atomic_write(path, text)
        _WRITTEN[key] = version
        return True


# ── the page's stylesheet (tokens only) ──────────────────────────────────────
def page_qss():
    """The Meetings page's own rules in the active look's colours (the page sets it with theme.sheet, so a
    switch builds it again)."""
    c = theme.qss_color
    return f"""
QFrame[gusan="whiteCard"][radius="20"] {{ border-radius: 20px; }}
QFrame[gusan="whiteCard"][radius="16"] {{ border-radius: 16px; }}
QFrame[gusan="soFar"] {{ background: {c('blue-sub')}; border: 1px solid {c('blue-line')}; border-radius: 16px; }}
QFrame[gusan="banner"] {{ background: {c('amber-sub')}; border: 1px solid {c('amber-line')}; border-radius: 12px; }}
QFrame[gusan="banner"][tone="red"] {{ background: {c('red-sub')}; border: 1px solid {c('red-line')}; }}
QFrame[gusan="banner"][tone="blue"] {{ background: {c('blue-sub')}; border: 1px solid {c('blue-line')}; }}
QFrame[gusan="banner"][tone="neutral"] {{ background: {c('bg2')}; border: 1px solid {c('line')}; }}
QFrame[gusan="peopleField"] {{ background: {c('input')}; border: 1px solid {c('line2')}; border-radius: 10px; }}
QFrame[gusan="peopleField"][focus="true"] {{ border: 1px solid {c('blue-l')}; }}
QFrame[gusan="option"] {{ background: {c('surface')}; border: 1px solid {c('line')}; border-radius: 10px; }}
QFrame[gusan="option"]:hover {{ border: 1px solid {c('line2')}; }}
QFrame[gusan="upRow"] {{ background: transparent; border: 1px solid transparent; border-radius: 12px; }}
QFrame[gusan="upRow"][next="true"] {{ background: {c('surface')}; border: 1px solid {c('line')}; }}
QFrame[gusan="liveStrip"] {{ background: {c('red-sub')}; border: 1px solid {c('red-line')}; border-radius: 12px; }}
QFrame[gusan="liveStrip"][tone="blue"] {{ background: {c('blue-sub')}; border: 1px solid {c('blue-line')}; }}
QLineEdit[gusan="bare"] {{ background: transparent; border: none; padding: 0px; }}
QLineEdit[gusan="titleEdit"] {{
    background: transparent; border: none; border-bottom: 1px solid transparent; border-radius: 0px;
    padding: 0px; color: {c('ink')};
}}
QLineEdit[gusan="titleEdit"]:focus {{ border-bottom: 1px solid {c('blue-l')}; }}
QLineEdit[gusan="search"] {{ padding: 0px 10px 0px 4px; }}
QPlainTextEdit[gusan="notesBox"] {{ border-radius: 10px; padding: 10px 12px; }}
QPlainTextEdit[gusan="bare"], QTextEdit[gusan="bare"], QTextBrowser[gusan="bare"] {{
    background: transparent; border: none; padding: 0px;
}}
QTextEdit[gusan="notesEdit"], QTextEdit[gusan="notesEdit"]:focus {{
    background: transparent; border: none; border-radius: 0px; padding: 0px;
}}
QLabel[gusan="editHint"] {{ background: {c('surface')}; border-radius: 6px; padding: 1px 6px; }}
QPushButton[gusan="personChip"] {{
    background: {c('bg2')}; border: 1px solid {c('line')}; border-radius: 13px; padding: 0px;
}}
QPushButton[gusan="personChip"]:hover {{ border: 1px solid {c('line2')}; }}
QPushButton[gusan="personChip"][focusVisible="true"] {{ border: 2px solid {c('blue-l')}; }}
QLabel[gusan="moreChip"] {{
    background: {c('bg2')}; border: 1px solid {c('line')}; border-radius: 13px; color: {c('text2')};
    padding: 0px 8px;
}}
QToolButton[gusan="bell"] {{ background: {c('surface')}; border: 1px solid {c('line2')}; border-radius: 9px; }}
QToolButton[gusan="bell"]:checked {{ background: {c('blue-sub')}; border: 1px solid {c('blue-line')}; }}
QToolButton[gusan="bell"]:hover {{ border: 1px solid {c('blue-l')}; }}
QToolButton[gusan="bell"][focusVisible="true"] {{ border: 2px solid {c('blue-l')}; }}
QPushButton[gusan="btn"][hero="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {c('hero-a')}, stop:1 {c('hero-b')});
    border: 1px solid transparent; color: {c('on-accent')}; padding: 0px 22px;
}}
QPushButton[gusan="btn"][hero="true"]:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {c('hero-ha')}, stop:1 {c('hero-hb')});
}}
QPushButton[gusan="btn"][hero="true"][focusVisible="true"] {{ border: 2px solid {c('focus')}; }}
QPushButton[gusan="btn"][kind="link"][tone="muted"] {{ color: {c('text2')}; }}
QPushButton[gusan="btn"][kind="link"][tone="muted"]:hover {{ color: {c('ink')}; }}
QPushButton[gusan="btn"][kind="secondary"][open="true"] {{ background: {c('bg2')}; border: 1px solid {c('blue-line')}; }}
QMenu[gusan="menu"] {{
    background: {c('popup')}; border: 1px solid {c('line')}; border-radius: 12px; padding: 6px;
}}
QMenu[gusan="menu"]::item {{
    padding: 8px 14px 8px 10px; border-radius: 8px; color: {c('text')}; background: transparent;
}}
QMenu[gusan="menu"]::item:selected {{ background: {c('bg2')}; color: {c('ink')}; }}
QMenu[gusan="menu"]::item:disabled {{ color: {c('faint')}; }}
QMenu[gusan="menu"]::separator {{ height: 1px; background: {c('line')}; margin: 4px 6px; }}
QCheckBox[gusan="task"] {{ spacing: 0px; }}
QCheckBox[gusan="task"]::indicator {{ width: 15px; height: 15px; border-radius: 4px; }}
QCheckBox[gusan="task"][focusVisible="true"]::indicator {{ border: 2px solid {c('blue-l')}; }}
QLabel[mtone="ink"] {{ color: {c('ink')}; }}
QLabel[mtone="text"] {{ color: {c('text')}; }}
QLabel[mtone="text2"] {{ color: {c('text2')}; }}
QLabel[mtone="muted"] {{ color: {c('muted')}; }}
QLabel[mtone="faint"] {{ color: {c('faint')}; }}
QLabel[mtone="blue"] {{ color: {c('blue-tx')}; }}
QLabel[mtone="red"] {{ color: {c('red-tx')}; }}
QLabel[mtone="amber"] {{ color: {c('amber-tx')}; }}
QLabel[mtone="ok"] {{ color: {c('ok-tx')}; }}
QLabel[mtone="pro"] {{ color: {c('pro-tx')}; }}
"""


# ── text helpers ─────────────────────────────────────────────────────────────
def tlabel(text="", px=14, weight=400, tone="text", display=False, parent=None, wrap=False,
           letter_spacing=None, tabular=False):
    """A QLabel with an exact font and a token colour (``tone``)."""
    lb = QLabel(text, parent)
    lb.setProperty("mtone", tone)
    lb.setFont(theme.font(px, weight, display=display, letter_spacing=letter_spacing, tabular=tabular))
    if wrap:
        lb.setWordWrap(True)
    return lb


def set_tone(widget, tone):
    theme.set_prop(widget, "mtone", tone, children=False)


def eyebrow(text, tone="blue", parent=None):
    return tlabel(text.upper(), 11, 800, tone, parent=parent, letter_spacing=1.54)


class ElidedLabel(QLabel):
    """One line that ends in '…' when it doesn't fit (full text in the tooltip)."""

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._full = text or ""
        self.setTextFormat(Qt.PlainText)        # a name from outside (a Notion workspace) is text, never markup
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._elide()

    def full_text(self):
        return self._full

    def setText(self, text):                                    # noqa: N802 (Qt name)
        self._full = text or ""
        self.setAccessibleName(self._full)
        self._elide()
        self.updateGeometry()

    def sizeHint(self):
        fm = self.fontMetrics()
        return QSize(fm.horizontalAdvance(self._full) + 2, super().sizeHint().height())

    def minimumSizeHint(self):
        return QSize(16, super().minimumSizeHint().height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._elide()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.FontChange:
            self._elide()

    def _elide(self):
        fm = self.fontMetrics()
        shown = fm.elidedText(self._full, Qt.ElideRight, max(0, self.width()))
        QLabel.setText(self, shown)
        self.setToolTip(theme.plain_tip(self._full) if shown != self._full else "")


# Markdown helpers live in rich_text (one renderer for display, copy, paste
# and export); these names stay for callers and tests.
md_inline = rich_text.inline_html       # escape, then **bold**, *italic* / _italic_; `code` as plain text
strip_md = rich_text.strip_inline       # no ** * _ ` markers


def with_line_height(html, px):
    """Rich text with a CSS-like line height (the notes read at 14.5/23 px)."""
    return "<div style='line-height:%dpx'>%s</div>" % (int(px), html)


# ── faces ── (the glyph kit - glyph, dots, the Google G, call marks - is ui/components/glyphs.py)
FACE_TONES = (("blue-sub", "blue-tx"), ("ok-sub", "ok-tx"), ("line", "text2"), ("pro-sub", "pro-tx"),
              ("pink-sub", "pink-tx"), ("amber-sub", "amber-tx"))


# The user's own face: the sidebar avatar's blue gradient (its top colour; the bottom is the "blue" token).
ME_GRADIENT_TOP = "#60a5fa"


def face_tone(name):
    key = (name or "?").strip() or "?"
    return FACE_TONES[sum(ord(ch) for ch in key) % len(FACE_TONES)]


class Faces(QWidget):
    """Overlapping round initials (people of a meeting). ``me``: the user's
    first name, drawn on the blue gradient like the sidebar avatar."""

    def __init__(self, names=(), size=24, me="", parent=None, limit=3):
        super().__init__(parent)
        self._size = int(size)
        self._me = (me or "").strip().lower()
        self._limit = limit
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.set_names(names)

    def set_names(self, names):
        names = [n for n in (names or []) if (n or "").strip()]
        self._names = names[: self._limit] if self._limit else names
        self.setAccessibleName(", ".join(names))
        w = self._size + max(0, len(self._names) - 1) * (self._size - 7) if self._names else 0
        self.setFixedSize(w, self._size)
        self.update()

    def set_me(self, me):
        self._me = (me or "").strip().lower()
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        s = self._size
        f = theme.font(max(8, int(s * 0.42)), 700)
        p.setFont(f)
        for i, name in enumerate(self._names):
            x = i * (s - 7)
            outer = QRectF(x, 0, s, s)
            inner = outer.adjusted(2, 2, -2, -2)
            p.setPen(Qt.NoPen)
            p.setBrush(theme.qcolor("surface"))           # the ring: the card under the faces
            p.drawEllipse(outer)
            first = name.strip().split()[0].lower() if name.strip() else ""
            if self._me and first == self._me:
                g = QLinearGradient(inner.topLeft(), inner.bottomRight())
                g.setColorAt(0, QColor(ME_GRADIENT_TOP))       # the sidebar avatar's own gradient
                g.setColorAt(1, theme.qcolor("blue"))
                p.setBrush(g)
                p.drawEllipse(inner)
                fg = theme.qcolor("on-accent")
            else:
                bg, fg_name = face_tone(name)
                p.setBrush(theme.qcolor(bg))
                p.drawEllipse(inner)
                fg = theme.qcolor(fg_name)
            p.setPen(fg)
            p.drawText(outer, Qt.AlignCenter, name.strip()[:1].upper() or "?")
        p.end()


class _RemoveButton(IconButton):
    """The little x of a People row. Quiet: it shows while the pointer is on the row or this button has the keyboard (the
    Tab key reaches it even before it shows, and showing it is what the focus does)."""

    def __init__(self, row, name):
        IconButton.__init__(self, "x", "Remove %s from People" % name, size=24, icon_size=16, color="text2", parent=row)
        self.setIcon(icons.icon("x", 16, "text2", sw=2.2))        # (a stronger stroke: the x is small, and there only on hover)
        self.setToolTip(theme.plain_tip("Remove %s" % name))      # a name read off a screen is text, never markup
        self._row = row

    def focusInEvent(self, e):                                      # noqa: N802 (Qt name)
        super().focusInEvent(e)
        self._row.sync_reveal()

    def focusOutEvent(self, e):                                     # noqa: N802 (Qt name)
        super().focusOutEvent(e)
        self._row.sync_reveal()


class PersonRow(QWidget):
    """One person of the People card: the face with the initial, the name (ending in "…" when it is long) and "You" on the
    user's own row. A name that was read off the call's screen can be wrong - small tiles, nicknames - so its row has a quiet
    remove control (``removable``); removing asks nothing and emits ``remove_requested(name)``."""

    remove_requested = Signal(str)

    def __init__(self, name, me="", removable=False, parent=None):
        super().__init__(parent)
        self.name = name
        self.remove_btn = None
        self.setAttribute(Qt.WA_Hover, True)
        r = QHBoxLayout(self)
        r.setContentsMargins(0, 0, 0, 0)
        r.setSpacing(10)
        r.addWidget(Faces([name], 28, me=me), 0, Qt.AlignVCenter)
        self.who = ElidedLabel(name)                       # a guest's name from an invite or a screen: plain text
        self.who.setProperty("mtone", "text")
        self.who.setFont(theme.font(13.5, 600))
        r.addWidget(self.who, 1, Qt.AlignVCenter)
        self.is_me = bool(me and name.split()[0].lower() == me.lower())
        if self.is_me:
            self.you = label("You", "muted")
            r.addWidget(self.you, 0, Qt.AlignVCenter)
        if removable and not self.is_me:
            self.remove_btn = _RemoveButton(self, name)
            self.remove_btn.clicked.connect(lambda _=False: self.remove_requested.emit(self.name))
            self._fade = QGraphicsOpacityEffect(self.remove_btn)
            self.remove_btn.setGraphicsEffect(self._fade)
            r.addWidget(self.remove_btn, 0, Qt.AlignVCenter)
            self.sync_reveal()
        self.setAccessibleName(name + (", you" if self.is_me else ""))

    def sync_reveal(self):
        """The x at full strength while the pointer is on the row or the x has the keyboard; invisible (but still in the
        tab order, and still there for a screen reader) otherwise."""
        if self.remove_btn is None:
            return
        on = self.underMouse() or self.remove_btn.hasFocus()
        self._fade.setOpacity(1.0 if on else 0.0)

    def enterEvent(self, e):                                        # noqa: N802 (Qt name)
        super().enterEvent(e)
        self.sync_reveal()

    def leaveEvent(self, e):                                        # noqa: N802 (Qt name)
        super().leaveEvent(e)
        self.sync_reveal()


def hline(parent=None):
    d = Divider(parent)
    return d


def clear_layout(lay):
    while lay.count():
        it = lay.takeAt(0)
        w = it.widget()
        if w is not None:
            w.hide()
            w.deleteLater()
        elif it.layout() is not None:
            clear_layout(it.layout())


def white_card(radius=16, shadow="card", parent=None):
    """A plain white surface (start card r20, notes article r16)."""
    fr = QFrame(parent)
    fr.setProperty("gusan", "whiteCard")
    fr.setProperty("radius", str(radius))
    if shadow:
        theme.elevate(fr, shadow)
    return fr


def make_menu(parent):
    m = QMenu(parent)
    m.setProperty("gusan", "menu")
    m.setWindowFlags(m.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
    m.setAttribute(Qt.WA_TranslucentBackground, True)
    m.setFont(theme.font(13.5))
    return m


def hidden_status(app):
    """The Live Assistant chip's HideStatus: what the open card reports, else
    live_context.hide_status for the saved choice; None when unknown."""
    card = getattr(app, "live_assist", None)
    if card is not None and callable(getattr(card, "hide_state", None)):
        try:
            if card.isVisible():
                st = card.hide_state()
                if st is not None:
                    return st
        except Exception:
            logger.debug("card hide state unavailable", exc_info=True)
    try:
        import live_context
        cfg = getattr(app, "cfg", None) or {}
        return live_context.hide_status(cfg.get("live_assist_private", True))
    except Exception:
        logger.debug("hide status unavailable", exc_info=True)
        return None


def runs_on(app, feature, **kwargs):
    try:
        import engine_choice
        return engine_choice.runs_on(app, feature, **kwargs)
    except Exception:
        logger.debug("runs_on(%s) failed", feature, exc_info=True)
        return None


# ── the live view ────────────────────────────────────────────────────────────
class Meter(QWidget):
    """One sound meter: 44 thin bars, the newest level on the right."""

    BARS, W, GAP, H = 44, 3, 3, 32

    def __init__(self, accessible, parent=None):
        super().__init__(parent)
        self._hist = deque([0.0] * self.BARS, maxlen=self.BARS)
        self.setFixedSize(self.BARS * (self.W + self.GAP) - self.GAP, self.H)
        self.setAccessibleName(accessible)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def push(self, level):
        try:
            v = max(0.0, min(1.0, float(level)))
        except (TypeError, ValueError):
            v = 0.0
        self._hist.append(v)
        self.update()

    def clear(self):
        self._hist.extend([0.0] * self.BARS)
        self.update()

    def level(self):
        return self._hist[-1]

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(theme.qcolor("blue-l"))
        for i, v in enumerate(self._hist):
            h = 4.0 if v < 0.02 else max(4.0, self.H * (0.14 + 0.86 * v))
            x = i * (self.W + self.GAP)
            p.drawRoundedRect(QRectF(x, (self.H - h) / 2.0, self.W, h), 1.5, 1.5)
        p.end()


class _Fade(QWidget):
    """Older transcript lines scroll away under a soft fade."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _e):
        p = QPainter(self)
        g = QLinearGradient(0, 0, 0, self.height())
        top = theme.qcolor("glass-solid")
        g.setColorAt(0, top)
        end = QColor(top)
        end.setAlpha(0)
        g.setColorAt(1, end)
        p.fillRect(self.rect(), g)
        p.end()


class TranscriptPane(Card):
    """'Live transcript': You / Them lines, newest at the bottom; older ones fade.

    The conversation in the caption language (founder 2026-11-14: "have the choice between the original or the
    translated conversation"): while live captions are on in a language, a small switch - Original | that
    language - sits beside the title (set_language); the lines then show their translation as it arrives
    (set_translation: by the line's place in the session's live_lines()), as spoken until then."""

    FADE = (0.8, 0.6, 0.46, 0.38, 0.3, 0.25, 0.2, 0.16, 0.12)
    FULL = 4
    LIMIT = 400

    def __init__(self, parent=None):
        super().__init__(parent, pad=(22, 18), gap=14)
        self.setAccessibleName("Live transcript")
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(label("Live transcript", "h3", self))
        self.lang_switch = Segmented(["Original", "Translated"], 0, "Transcript language", size="s", parent=self)
        self.lang_switch.changed.connect(self._on_lang_switch)
        self.lang_switch.hide()
        head.addWidget(self.lang_switch)
        head.addStretch(1)
        self.model_icon = icon_label("laptop", 15, "muted", parent=self)
        head.addWidget(self.model_icon)
        self.model_label = label("", "model", self)
        head.addWidget(self.model_label)
        self.add(head)

        self.scroll = QScrollArea(self)
        self.scroll.setProperty("gusan", "scroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)   # wheel / keys still scroll
        self.scroll.viewport().setAutoFillBackground(False)
        body = QWidget()
        body.setProperty("gusan", "scrollContent")
        self._lay = QVBoxLayout(body)
        self._lay.setContentsMargins(0, 0, 6, 0)
        self._lay.setSpacing(16)
        self._lay.addStretch(1)
        self.empty = tlabel("Listening…", 14.5, 400, "muted", parent=body)
        self._lay.addWidget(self.empty)
        self.scroll.setWidget(body)
        self.add(self.scroll, 1)
        self._fade = _Fade(self.scroll.viewport())
        self.scroll.viewport().installEventFilter(self)
        self._lines = []                 # (row, who label, text label, who)
        self._spoken = []                # each line's words as spoken (the label may show their translation)
        self._first = 0                  # where _lines[0] is in the session's live_lines() (older ones are dropped)
        self._tr = {}                    # a line's place in live_lines() -> its translation
        self._language = ""              # the language of the translations ("" = none: no switch)
        self._translated = False         # the switch: show the translations
        self._labels = True
        bar = self.scroll.verticalScrollBar()
        bar.rangeChanged.connect(self._on_range)
        bar.valueChanged.connect(lambda _v: self._apply_fade())
        self._follow = True
        theme.on_change(self, self._recolour)

    def eventFilter(self, obj, ev):
        if obj is self.scroll.viewport() and ev.type() == QEvent.Resize:
            self._fade.setGeometry(0, 0, obj.width(), 40)
            self._fade.raise_()
        return False

    def set_model(self, info):
        if not info:
            self.model_label.setText("")
            self.model_icon.hide()
            return
        kind = info.get("kind")
        ic = {"cloud": "cloud", "own_key": "key"}.get(kind, "laptop")
        self.model_icon.setPixmap(glyph(ic, 15, "muted"))
        self.model_icon.show()
        self.model_label.setText(info.get("label") or "")

    def set_speaker_labels(self, on):
        self._labels = bool(on)
        for _row, who_lb, _t, _w in self._lines:
            who_lb.setVisible(self._labels)

    def clear(self):
        for row, _a, _b, _c in self._lines:
            row.hide()
            row.deleteLater()
        self._lines = []
        self._spoken = []
        self._first = 0
        self.empty.show()
        self._follow = True

    def set_lines(self, lines, first=0):
        """Show these lines; ``first`` is where the first of them is in the session's live_lines()."""
        self.clear()
        self._first = max(0, int(first or 0))
        for who, text in lines or []:
            self.add_line(text, who, fade=False)
        self._apply_fade()

    def lines(self):
        """[(who, the words as spoken)] - whatever the switch shows."""
        return [(w, self._spoken[k]) for k, (_r, _wl, _t, w) in enumerate(self._lines)]

    # ── Original | the caption language ──
    def language(self):
        return self._language

    def shows_translation(self):
        return bool(self._language) and self._translated

    def set_language(self, code):
        """The language the conversation is also kept in ("" = none). The switch shows only then; another language
        (or none) starts from the words as spoken."""
        code = str(code or "")
        if code == self._language:
            return
        self._language = code
        self._tr = {}
        if code:
            import meeting_translation
            name = meeting_translation.language_name(code)
            button = self.lang_switch.buttons()[1]
            button.setText(name)
            button.setAccessibleName(name)
        else:
            self._translated = False
            self.lang_switch.set_index(0)
        self.lang_switch.setVisible(bool(code))
        self._retext()

    def set_translations(self, translations):
        """{place in live_lines(): translation} - what is known so far."""
        self._tr = {int(k): str(v) for k, v in (translations or {}).items() if v}
        self._retext()

    def set_translation(self, index, text):
        """One line's translation arrived."""
        if not text:
            return
        self._tr[int(index)] = str(text)
        k = int(index) - self._first
        if self._translated and 0 <= k < len(self._lines):
            self._lines[k][2].setText(str(text))

    def _text_for(self, k):
        if self._translated and self._language:
            return self._tr.get(self._first + k) or self._spoken[k]
        return self._spoken[k]

    def _retext(self):
        for k, (_row, _wl, t, _w) in enumerate(self._lines):
            want = self._text_for(k)
            if t.text() != want:
                t.setText(want)

    def _on_lang_switch(self, idx):
        self._translated = bool(idx) and bool(self._language)
        self._retext()

    def add_line(self, text, who="", fade=True):
        text = (text or "").strip()
        if not text:
            return
        self.empty.hide()
        bar = self.scroll.verticalScrollBar()
        self._follow = bar.value() >= bar.maximum() - 4
        # Every widget of the row is made INSIDE the row: a label shown before it had a parent opened for a moment as a
        # little window of its own (the founder saw one flash at every new line, 2026-11-12).
        row = QWidget(self._lay.parentWidget())
        row.hide()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(12)
        who_lb = tlabel((who or "").upper(), 11, 800, "blue" if who == "You" else "muted", letter_spacing=0.88,
                        parent=row)
        who_lb.setFixedWidth(46)
        who_lb.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        who_lb.setContentsMargins(0, 3, 0, 0)
        h.addWidget(who_lb, 0, Qt.AlignTop)
        who_lb.setVisible(self._labels)
        self._spoken.append(text)
        shown = text
        if self._translated and self._language:          # its translation, when it is already here
            shown = self._tr.get(self._first + len(self._spoken) - 1) or text
        t = tlabel(shown, 14.5, 400, "ink", wrap=True, parent=row)
        t.setTextInteractionFlags(Qt.TextSelectableByMouse)
        t.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        h.addWidget(t, 1)
        self._lay.addWidget(row)
        row.show()                                       # in place now: shown inside the transcript, never alone
        self._lines.append((row, who_lb, t, who or ""))
        while len(self._lines) > self.LIMIT:
            old = self._lines.pop(0)
            self._spoken.pop(0)
            self._tr.pop(self._first, None)
            self._first += 1
            old[0].hide()
            old[0].deleteLater()
        if fade:
            self._apply_fade()

    def _on_range(self, _lo, hi):
        if self._follow:
            self.scroll.verticalScrollBar().setValue(hi)

    def _apply_fade(self):
        bar = self.scroll.verticalScrollBar()
        follow = bar.value() >= bar.maximum() - 4
        n = len(self._lines)
        start = max(0, n - (self.FULL + len(self.FADE) + 2))
        for i in range(start, n):
            _row, who_lb, t, who = self._lines[i]
            age = n - 1 - i
            alpha = 1.0
            if follow and age >= self.FULL:
                k = age - self.FULL
                alpha = self.FADE[k] if k < len(self.FADE) else self.FADE[-1]
            base = "text2" if age == 0 else "ink"
            wbase = "blue-tx" if who == "You" else "muted"
            t.setStyleSheet("color: %s;" % _alpha_qss(base, alpha))
            who_lb.setStyleSheet("color: %s;" % _alpha_qss(wbase, alpha))
        if follow and start > 0:
            for i in range(0, start):
                _row, who_lb, t, who = self._lines[i]
                if t.property("faded") is not True:
                    t.setProperty("faded", True)
                    t.setStyleSheet("color: %s;" % _alpha_qss("ink", self.FADE[-1]))
                    who_lb.setStyleSheet("color: %s;" % _alpha_qss("muted", self.FADE[-1]))
        elif not follow:
            for i in range(0, start):
                _row, who_lb, t, who = self._lines[i]
                t.setProperty("faded", False)
                t.setStyleSheet("color: %s;" % _alpha_qss("ink", 1.0))
                who_lb.setStyleSheet("color: %s;" % _alpha_qss("blue-tx" if who == "You" else "muted", 1.0))


    def _recolour(self):
        """The look changed: every line's colour again (each is set on the line, with the fade's alpha)."""
        bar = self.scroll.verticalScrollBar()
        follow = bar.value() >= bar.maximum() - 4
        n = len(self._lines)
        start = max(0, n - (self.FULL + len(self.FADE) + 2))
        for i in range(0, start):
            _row, who_lb, t, who = self._lines[i]
            alpha = self.FADE[-1] if follow else 1.0
            t.setProperty("faded", bool(follow))
            t.setStyleSheet("color: %s;" % _alpha_qss("ink", alpha))
            who_lb.setStyleSheet("color: %s;" % _alpha_qss("blue-tx" if who == "You" and not follow else "muted",
                                                            alpha))
        self._apply_fade()


def _alpha_qss(token, alpha):
    c = theme.qcolor(token)
    return "rgba(%d, %d, %d, %d)" % (c.red(), c.green(), c.blue(), int(round(255 * alpha)))


class SoFarBox(QFrame):
    """'So far': the rolling recap as a few blue bullets."""

    MAX = 6

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("gusan", "soFar")
        self.setAccessibleName("So far")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(label("So far", "h3", self))
        head.addWidget(dot_label("blue-l", 7, self), 0, Qt.AlignVCenter)
        head.addStretch(1)
        lay.addLayout(head)
        self._items = QVBoxLayout()
        self._items.setSpacing(6)
        lay.addLayout(self._items)
        self.placeholder = tlabel("The main points show up here as you talk.", 13.5, 400, "muted", wrap=True)
        lay.addWidget(self.placeholder)
        self._text = ""

    def text(self):
        return self._text

    def set_text(self, md):
        self._text = md or ""
        clear_layout(self._items)
        items = []
        for line in (md or "").splitlines():
            s = line.strip()
            if not s:
                continue
            s = re.sub(r"^#+\s*", "", s)
            s = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", s)
            if s:
                items.append(s)
        italic_only = len(items) == 1 and re.fullmatch(r"_(.+)_", items[0] or "")
        if italic_only:
            self.placeholder.setText(strip_md(items[0].strip("_")))
            self.placeholder.show()
            return
        self.placeholder.setVisible(not items)
        for s in items[: self.MAX]:
            row = QHBoxLayout()
            row.setSpacing(10)
            holder = QVBoxLayout()
            holder.setContentsMargins(0, 7, 0, 0)
            holder.addWidget(dot_label("blue-l", 5))
            holder.addStretch(1)
            row.addLayout(holder)
            t = tlabel("", 13.5, 400, "text", wrap=True)
            t.setTextFormat(Qt.RichText)
            t.setText(md_inline(s))
            row.addWidget(t, 1)
            self._items.addLayout(row)


class LiveView(QWidget):
    """A recording in progress: timer, two meters, Pause / Stop, the live
    transcript, 'So far', My notes and Open Live Assistant. After Stop the
    hero shows the processing status; the page opens the notes when ready."""

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.page = page
        self.app = page.app
        self._status_text = ""
        self._loading_notes = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.header = PageHeader("Meeting", "", parent=self, elide_title=True)     # (a long name ends in "…")
        root.addWidget(self.header)
        body = QVBoxLayout()
        body.setContentsMargins(32, 0, 32, 28)
        body.setSpacing(16)
        self.hero = self._build_hero()
        body.addWidget(self.hero)
        self.consent_row = self._build_consent_row()
        body.addWidget(self.consent_row)

        bottom = QHBoxLayout()
        bottom.setSpacing(16)
        self.transcript = TranscriptPane(self)
        bottom.addWidget(self.transcript, 1)
        right = QWidget(self)
        right.setFixedWidth(340)
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(16)
        self.so_far = SoFarBox(right)
        rl.addWidget(self.so_far)
        notes_col = QVBoxLayout()
        notes_col.setSpacing(10)
        notes_head = QHBoxLayout()
        notes_head.setSpacing(8)
        notes_head.addWidget(label("My notes", "h3", right))
        notes_head.addStretch(1)
        notes_head.addWidget(label("Saved with the meeting", "muted", right))
        notes_col.addLayout(notes_head)
        self.my_notes = QPlainTextEdit(right)
        self.my_notes.setProperty("gusan", "notesBox")
        self.my_notes.setAccessibleName("My notes")
        self.my_notes.setFont(theme.font(14))
        self.my_notes.setTabChangesFocus(True)
        self.my_notes.setMinimumHeight(72)
        self.my_notes.textChanged.connect(self._on_notes_typed)
        notes_col.addWidget(self.my_notes, 1)
        rl.addLayout(notes_col, 1)
        rl.addWidget(self._build_assist_rows(right))
        bottom.addWidget(right)
        body.addLayout(bottom, 1)
        root.addLayout(body, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._tick)

    # ── building ──
    def _build_hero(self):
        hero = white_card(20, "lg", self)
        hero.setAccessibleName("Recording")
        lay = QHBoxLayout(hero)
        lay.setContentsMargins(28, 22, 28, 22)
        lay.setSpacing(36)

        tcol = QVBoxLayout()
        tcol.setSpacing(4)
        ey = QHBoxLayout()
        ey.setSpacing(8)
        self.state_dot = dot_label("red", 10, hero)
        ey.addWidget(self.state_dot, 0, Qt.AlignVCenter)
        self.state_label = eyebrow("Recording", "red", hero)
        ey.addWidget(self.state_label, 0, Qt.AlignVCenter)
        ey.addStretch(1)
        tcol.addLayout(ey)
        self.timer_label = tlabel("0:00", 76, 700, "ink", display=True, parent=hero,
                                  letter_spacing=-1.52, tabular=True)
        self.timer_label.setFixedHeight(88)
        self.timer_label.setAccessibleName("Recorded time")
        tcol.addWidget(self.timer_label)
        lay.addLayout(tcol, 0)

        self.meters = QWidget(hero)
        ml = QVBoxLayout(self.meters)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(10)
        ml.addStretch(1)                # the two rows sit together, centred on the timer
        self.mic_meter = Meter("Your microphone level", self.meters)
        self.call_meter = Meter("The call's sound level", self.meters)
        for ic, text, meter in (("mic", "You", self.mic_meter), ("volume", "The call", self.call_meter)):
            row = QHBoxLayout()
            row.setSpacing(12)
            row.addWidget(icon_label(ic, 16, "muted"), 0, Qt.AlignVCenter)
            lb = tlabel(text, 13.5, 600, "text")
            lb.setFixedWidth(64)
            row.addWidget(lb, 0, Qt.AlignVCenter)
            row.addWidget(meter, 0, Qt.AlignVCenter)
            row.addStretch(1)
            ml.addLayout(row)
        ml.addStretch(1)
        lay.addWidget(self.meters, 1)

        self.status_box = QWidget(hero)
        sl = QVBoxLayout(self.status_box)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(10)
        self.status_label = tlabel("Writing notes…", 15, 600, "ink", wrap=True)
        sl.addWidget(self.status_label)
        self.progress = QProgressBar(self.status_box)
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.setAccessibleName("Writing notes")
        sl.addWidget(self.progress)
        self.status_hint = tlabel("You can leave this page. The notes keep coming.", 12.5, 400, "muted", wrap=True)
        sl.addWidget(self.status_hint)
        self.status_box.hide()
        lay.addWidget(self.status_box, 1)

        acts = QWidget(hero)
        acts.setFixedWidth(240)
        al = QVBoxLayout(acts)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(10)
        self.stop_btn = Button("Stop and write notes", "danger", "l", icon="stop", full=True, parent=acts)
        self.stop_btn.clicked.connect(self._stop)
        al.addWidget(self.stop_btn)
        self.pause_btn = Button("Pause", "secondary", "l", icon="pause", full=True, parent=acts)
        self.pause_btn.clicked.connect(self._pause)
        al.addWidget(self.pause_btn)
        # Live captions, on and off (and whose words) in the middle of the meeting (captions.py).
        self.cap_box = QWidget(acts)
        cl = QHBoxLayout(self.cap_box)
        cl.setContentsMargins(2, 2, 0, 0)
        cl.setSpacing(8)
        self.cap_switch = Toggle("Live captions", False, parent=self.cap_box)
        self.cap_switch.toggled.connect(self._toggle_captions)
        cl.addWidget(self.cap_switch, 0, Qt.AlignVCenter)
        cl.addWidget(label("Captions", "label", self.cap_box), 0, Qt.AlignVCenter)
        cl.addStretch(1)
        import captions as _captions
        self.cap_who = QComboBox(self.cap_box)
        self.cap_who.setAccessibleName("Whose words in the captions")
        self.cap_who.setFont(theme.font(12.5))
        self.cap_who.setFixedHeight(30)
        for code, text in _captions.WHO_NAMES:
            self.cap_who.addItem(text, code)
        self.cap_who.activated.connect(
            lambda _i: self.page.set_setting(_captions.CFG_WHO, self.cap_who.currentData() or _captions.WHO_BOTH))
        cl.addWidget(self.cap_who, 0, Qt.AlignVCenter)
        al.addWidget(self.cap_box)
        # The captions' size, while the meeting runs (founder 2026-11-13: "make it bigger within the meeting";
        # 2026-11-14: a slider).
        from ui.captions_style import SizeSlider
        self.cap_size = SizeSlider(compact=True, parent=acts,
                                   on_pick=lambda pct: self.page.set_setting(_captions.CFG_SIZE, int(pct)))
        al.addWidget(self.cap_size)
        self.back_btn = Button("Back to meetings", "secondary", "l", icon="chev_l", full=True, parent=acts)
        self.back_btn.clicked.connect(self._back)
        self.back_btn.hide()
        al.addWidget(self.back_btn)
        lay.addWidget(acts, 0, Qt.AlignVCenter)
        return hero

    def _build_consent_row(self):
        """The start card's "Let everyone know you're recording." line, for a calendar
        meeting recorded from the reminder (which goes straight to this view and never
        shows the card). One calm row; hidden unless consent_wanted()."""
        row = QWidget(self)
        h = QHBoxLayout(row)
        h.setContentsMargins(4, 0, 0, 0)
        h.setSpacing(10)
        h.addWidget(icon_label("bubble", 16, "muted", parent=row), 0, Qt.AlignVCenter)
        h.addWidget(tlabel("Let everyone know you’re recording.", 13.5, 400, "text2", parent=row))
        h.addStretch(1)
        self.copy_notice_btn = Button("Copy notice", "secondary", "s", icon="copy", parent=row)
        self.copy_notice_btn.setToolTip(NOTICE_TEXT)
        self.copy_notice_btn.clicked.connect(self._copy_notice)
        h.addWidget(self.copy_notice_btn)
        self._copied = QTimer(self)
        self._copied.setSingleShot(True)
        self._copied.setInterval(1600)
        self._copied.timeout.connect(lambda: self.copy_notice_btn.setText("Copy notice"))
        self._consent_wanted = False
        row.hide()
        return row

    def _copy_notice(self):
        QGuiApplication.clipboard().setText(NOTICE_TEXT)
        self.copy_notice_btn.setText("Copied")
        self._copied.start()

    def consent_wanted(self, snap):
        """True for a calendar meeting with somebody else on it, while the setting
        "Let everyone know" is on: the session came from the calendar (the reminder,
        or the start card with a meeting) or from Live Assistant with an invite. The
        names include you when the reminder started it, so you are taken out first."""
        cfg = getattr(self.app, "cfg", None) or {}
        if not cfg.get(CONSENT_KEY, True):
            return False
        snap = snap if isinstance(snap, dict) else {}
        source = snap.get("source") or ""
        if not (source == "calendar" or (source == "live_assist" and snap.get("calendar_event_id"))):
            return False
        me = self.page.me().lower()
        names = [n for n in (snap.get("attendees_list") or []) if str(n).strip()]
        others = [n for n in names if str(n).split()[0].lower() != me]
        return bool(others)

    def _build_assist_rows(self, parent):
        self.assist_box = QWidget(parent)
        parent = self.assist_box
        col = QVBoxLayout(self.assist_box)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)
        r1 = QHBoxLayout()
        r1.setSpacing(8)
        self.assist_btn = Button("Open Live Assistant", "primary", "m", icon="incognito", parent=parent)
        self.assist_btn.setProperty("hero", True)
        self.assist_btn.setFont(theme.font(13.5, 700))
        self.assist_btn.setAccessibleName("Open Live Assistant, Pro feature")
        self.assist_btn.clicked.connect(self._open_assistant)
        r1.addWidget(self.assist_btn)
        r1.addWidget(ProTag("s", parent=parent), 0, Qt.AlignVCenter)
        r1.addStretch(1)
        self.hidden_chip = Chip("Hidden", "ok", "incognito", parent=parent)
        r1.addWidget(self.hidden_chip, 0, Qt.AlignVCenter)
        col.addLayout(r1)
        r2 = QHBoxLayout()
        r2.setSpacing(8)
        r2.addWidget(label("Or press", "muted", parent))
        self.assist_keys = Keycaps.from_hotkey("ctrl+alt+a", parent=parent)
        r2.addWidget(self.assist_keys)
        r2.addStretch(1)
        col.addLayout(r2)
        self.sync_assist()
        return self.assist_box

    # ── live captions ──
    def sync_captions(self):
        import captions as _captions
        cfg = getattr(self.app, "cfg", None) or {}
        on = bool(cfg.get(_captions.CFG_ON)) and self.page.is_pro()
        self.cap_switch.blockSignals(True)
        self.cap_switch.setChecked(on)
        self.cap_switch.blockSignals(False)
        self.cap_switch.update()
        i = self.cap_who.findData(cfg.get(_captions.CFG_WHO) or _captions.WHO_BOTH)
        self.cap_who.blockSignals(True)
        self.cap_who.setCurrentIndex(i if i >= 0 else 0)
        self.cap_who.blockSignals(False)
        self.cap_who.setVisible(on)
        self.cap_size.set_value(cfg.get(_captions.CFG_SIZE) or _captions.DEFAULT_SIZE)
        self.cap_size.setVisible(on)

    def _toggle_captions(self, on):
        import captions as _captions
        if on and not self.page.is_pro():
            self.page.call("_pro_upsell", "Live captions")
        else:
            self.page.set_setting(_captions.CFG_ON, bool(on))
        self.sync_captions()

    # ── state ──
    def sync_assist(self):
        self.sync_captions()
        cfg = getattr(self.app, "cfg", None) or {}
        hk = cfg.get("live_assist_hotkey") or ""
        try:
            self.assist_keys.set_hotkey(hk)
        except Exception:
            self.assist_keys.set_keys([])
        self.assist_keys.setVisible(bool(hk))
        st = hidden_status(self.app)
        if st is None:
            self.hidden_chip.hide()
            return
        self.hidden_chip.show()
        self.hidden_chip.setText(st.text)
        theme.set_prop(self.hidden_chip, "tone", st.tone)
        self.hidden_chip.setToolTip("Not seen when you share your screen" if st.key == "on" else st.tip)
        ic = st.icon if st.icon in icons.IC else ("eye_off" if st.key == "partial" else None)
        lab = getattr(self.hidden_chip, "_icon", None)
        if lab is not None:
            if ic:
                lab.setPixmap(icons.pixmap(ic, 13, Chip._ICON_TONE.get(st.tone, "text2"), sw=2))
            lab.setVisible(bool(ic))

    def sync_model(self):
        """The live transcript's engine line: what transcribes THIS session - a meeting's own pick (the
        Meetings card's Transcribes with: Automatic follows the meeting language), or a Live Assistant
        session's - never simply Dictation's."""
        s = self.page.session()
        running = s is not None and getattr(s, "phase", getattr(s, "state", "")) in ("recording", "paused")
        # A change of Transcribes with during a recording is for the NEXT meeting (the picker says so): the
        # meeting being recorded keeps the line it started with.
        if running and getattr(self, "_model_for", None) is s:
            return
        feature, language = "meeting_speech", None
        if s is not None:
            if getattr(s, "source", "") == "live_assist":
                feature = "live_assistant_speech"
            language = getattr(s, "_session_language", None) or None
        self.transcript.set_model(runs_on(self.app, feature, language=language))
        self._model_for = s if running else None

    def sync_people(self):
        """The header's sub-line: who is on the call and the language. Called again when the people change (names read off
        the call's screen join them while it is recorded). Returns the session's snapshot ({} without one)."""
        s = self.page.session()
        if s is None:
            return {}
        people = []
        try:
            import meeting_store
            people = meeting_store.split_attendees(getattr(s, "attendees", ""))
        except Exception:
            pass
        snap = {}
        try:
            snap = s.snapshot() or {}
        except Exception:
            snap = {}
        lang = lang_name(snap.get("language") or getattr(s, "_session_language", "") or "")
        sub = " · ".join(p for p in (", ".join(people), lang) if p)
        self.header.set_sub(sub)
        return snap

    def sync(self):
        """Read everything from the session (on show, on a phase change)."""
        s = self.page.session()
        if s is None:
            return
        title = getattr(s, "title", "") or "Meeting"
        self.header.set_title(title)
        snap = self.sync_people()
        self._consent_wanted = self.consent_wanted(snap)
        mode = snap.get("audio_mode") or getattr(s, "_session_audio_mode", "") or ""
        self.transcript.set_speaker_labels(mode == "smart_meeting")
        self.sync_model()
        self.sync_assist()
        try:
            every = list(s.live_lines())
        except Exception:
            every = []
        lines = every[-TranscriptPane.LIMIT:]
        if [(w or "", (t or "").strip()) for w, t in lines] != self.transcript.lines():
            self.transcript.set_lines(lines, first=len(every) - len(lines))
        self.sync_translation()
        self.so_far.set_text(getattr(s, "_live_summary_text", "") or "")
        self._loading_notes = True
        try:
            text = getattr(s, "my_notes", "") or ""
            if self.my_notes.toPlainText() != text:
                self.my_notes.setPlainText(text)
        finally:
            self._loading_notes = False
        self.set_phase(getattr(s, "phase", "idle"))

    def set_phase(self, phase):
        s = self.page.session()
        recording = phase in ("recording", "paused")
        self.meters.setVisible(recording)
        self.status_box.setVisible(not recording)
        self.stop_btn.setVisible(recording)
        self.pause_btn.setVisible(recording)
        self.cap_box.setVisible(recording)
        self.back_btn.setVisible(not recording)
        self.my_notes.setReadOnly(not recording)
        self.assist_box.setVisible(recording)
        self.consent_row.setVisible(recording and self._consent_wanted)
        if phase == "recording":
            self._state("Recording", "red", "red")
            self.pause_btn.setText("Pause")
            self.pause_btn.setAccessibleName("Pause")
            self.pause_btn.setIcon(icons.icon("pause", 18, "text2"))
        elif phase == "paused":
            self._state("Paused", "amber", "amber")
            self.pause_btn.setText("Resume")
            self.pause_btn.setAccessibleName("Resume")
            self.pause_btn.setIcon(icons.icon("play", 18, "text2"))
            self.mic_meter.clear()
            self.call_meter.clear()
        elif phase == "processing":
            self._state("Writing notes", "blue", "blue")
            self.status_label.setText(self._status_text or "Writing notes…")
            self.progress.show()
            self.status_hint.show()
            set_tone(self.status_label, "ink")
        elif phase == "failed":
            self._state("Nothing recorded", "red", "red")
            err = getattr(s, "last_error", "") if s is not None else ""
            self.status_label.setText(err or "Nothing was recorded.")
            set_tone(self.status_label, "text")
            self.progress.hide()
            self.status_hint.hide()
        else:
            self._state("Done", "ok", "ok")
            self.progress.hide()
            self.status_hint.hide()
        self._tick()
        if recording and self.isVisible():
            self._timer.start()
        elif not recording:
            self._timer.stop()

    def _state(self, text, tone, dot):
        self.state_label.setText(text.upper())
        set_tone(self.state_label, tone)
        self.state_dot.setPixmap(dot_pixmap({"red": "red", "amber": "amber", "blue": "blue-l",
                                             "ok": "ok"}.get(dot, dot), 10))

    def set_status(self, text):
        self._status_text = text or ""
        if self.status_box.isVisible() and self.progress.isVisible():
            self.status_label.setText(self._status_text or "Writing notes…")

    def add_line(self, piece, who=""):
        self.transcript.add_line(piece, who)

    def sync_translation(self):
        """The transcript's Original | language switch: there while this meeting's words are also kept in the
        caption language (the session says which), with the translations known so far."""
        s = self.page.session()
        language, known = "", {}
        if s is not None and getattr(s, "phase", getattr(s, "state", "")) in ("recording", "paused"):
            try:
                language = s.translation_language()
                lang, known = s.live_translation()
                if lang != language:
                    known = {}
            except Exception:
                language, known = "", {}
        self.transcript.set_language(language)
        if language:
            self.transcript.set_translations(known)

    def set_line_translation(self, index, text):
        self.transcript.set_translation(index, text)

    def set_recap(self, text):
        self.so_far.set_text(text)

    def set_levels(self, mic, call):
        self.mic_meter.push(mic)
        self.call_meter.push(call)

    def _tick(self):
        s = self.page.session()
        if s is None:
            return
        try:
            self.timer_label.setText(fmt_clock(s.elapsed_sec()))
        except Exception:
            pass

    def showEvent(self, e):
        super().showEvent(e)
        s = self.page.session()
        if s is not None and getattr(s, "phase", "") in ("recording", "paused"):
            self._timer.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._timer.stop()             # the recording itself keeps going

    # ── actions ──
    def _on_notes_typed(self):
        if self._loading_notes:
            return
        s = self.page.session()
        if s is not None and hasattr(s, "update_my_notes"):
            try:
                s.update_my_notes(self.my_notes.toPlainText())
            except Exception:
                logger.debug("update_my_notes failed", exc_info=True)

    def _stop(self):
        s = self.page.session()
        if s is None:
            return
        try:
            s.stop(self.my_notes.toPlainText())
        except Exception:
            logger.warning("Stopping the meeting failed", exc_info=True)

    def _pause(self):
        s = self.page.session()
        if s is None:
            return
        try:
            if getattr(s, "phase", "") == "paused":
                s.resume()
            else:
                s.pause()
        except Exception:
            logger.warning("Pause/resume failed", exc_info=True)

    def _back(self):
        s = self.page.session()
        if s is not None and getattr(s, "phase", "") == "failed" and not (getattr(s, "transcript", "") or "").strip():
            try:
                s.reset()
            except Exception:
                pass
        self.page.show_list()

    def _open_assistant(self):
        """Open (never hide) the Live Assistant card - same path as its page,
        for every plan: the card itself asks for Pro when Start is pressed."""
        if callable(getattr(self.app, "show_live_assist", None)):
            self.page.call("show_live_assist")
            return
        card = getattr(self.app, "live_assist", None)
        if card is not None and callable(getattr(card, "open_card", None)):
            try:
                card.open_card()
                return
            except Exception:
                logger.warning("open_card failed", exc_info=True)
        self.page.call("toggle_live_assist")


# ── the notes view ───────────────────────────────────────────────────────────
# The notes parser moved to rich_text (same blocks, same line_index: a ticked
# checkbox rewrites its own notes.md line). These names stay for callers/tests:
#   parse_notes(md) -> ("head", text) / ("para", text) / ("bullet", text) /
#                      ("task", (done, text, line_index)) / ("quote", text)
parse_task = rich_text.parse_task               # '`Fix X` (Owner: David, Due: Wed)' -> (task, owner, due)
parse_notes = rich_text.parse_notes
toggle_task_line = rich_text.toggle_task_line   # the notes with one checkbox line flipped
notes_plain = rich_text.notes_plain             # notes as plain paragraphs: no #, - [ ] -> ☐ / ☑


def owner_names(owner):
    """An action item's owner (parse_task: 'Aram, Marc') as its names."""
    return [n.strip() for n in (owner or "").split(", ") if n.strip()]


def owner_shown(owner, me=""):
    """The owner as an action item says it: the viewer's own name is 'You' ('Aram, Marc' -> 'You, Marc'), the others
    stay. ``me``: the viewer's first name (any case)."""
    me = (me or "").strip().lower()
    names = owner_names(owner)
    if me:
        names = ["You" if n.split()[0].lower() == me else n for n in names]
    return ", ".join(dict.fromkeys(names)) if names else (owner or "")


def owner_faces(names, me=""):
    """The faces an action item draws for its owner's names: "You" is the viewer (their own face)."""
    return [(me or n) if n.lower() == "you" else n for n in names]


class ActionItem(QWidget):
    """One action item: checkbox, face, **Owner** task, due. The face and the bold name are only for a person: parse_task
    leaves out an empty or generic owner ('Them', 'Speaker 2', 'the other side'), so those items are just the task."""

    toggled = Signal(int, bool)

    def __init__(self, done, text, line_index, me="", parent=None):
        super().__init__(parent)
        self.line_index = line_index
        task, owner, due = parse_task(text)
        self.task, self.owner, self.due = task, owner, due
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.setMinimumHeight(30)
        self.box = QCheckBox(self)
        self.box.setProperty("gusan", "task")
        self.box.setFixedSize(18, 18)       # the mockup's 18 px box, no text gap
        self.box.setChecked(bool(done))
        self.box.setAccessibleName(task or "Action item")
        self.box.setCursor(Qt.PointingHandCursor)
        theme.focus_ring(self.box)
        lay.addWidget(self.box, 0, Qt.AlignVCenter)
        self._me = (me or "").strip().lower()
        if owner:
            # the person who recorded is drawn as in the sidebar, whether the notes say "You" or their name; two owners,
            # two faces
            lay.addWidget(Faces(owner_faces(self._owner_names(), me), 22, me=me, parent=self), 0, Qt.AlignVCenter)
        self.text_label = QLabel(self)
        self.text_label.setTextFormat(Qt.RichText)
        self.text_label.setWordWrap(True)
        self.text_label.setFont(theme.font(14.5))
        self.text_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        lay.addWidget(self.text_label, 1, Qt.AlignVCenter)
        self.due_label = tlabel(due, 12.5, 400, "muted")
        self.due_label.setTextFormat(Qt.PlainText)          # words from the notes, never markup
        self.due_label.setVisible(bool(due))
        lay.addWidget(self.due_label, 0, Qt.AlignVCenter)
        self.box.toggled.connect(self._on_toggle)
        self._render()
        theme.on_change(self, self._render)

    def _owner_names(self):
        return owner_names(self.owner)

    def owner_shown(self):
        """The owner as the chip says it: the viewer's own name is 'You' ('Aram, Marc' -> 'You, Marc'), the others stay."""
        return owner_shown(self.owner, self._me)

    def _render(self):
        done = self.box.isChecked()
        ink = theme.qss_color("ink")
        col = theme.qss_color("muted" if done else "text")
        body = md_inline(self.task)
        if done:
            body = "<s>%s</s>" % body
        who = self.owner_shown()
        head = ("<b style='color:%s'>%s</b>&nbsp;&nbsp;" % (ink, html_mod.escape(who))) if who else ""
        self.text_label.setText(with_line_height("%s<span style='color:%s'>%s</span>" % (head, col, body), 22))

    def _on_toggle(self, on):
        self._render()
        self.toggled.emit(self.line_index, bool(on))


class NotesDoc(QWidget):
    """The rendered notes (Summary, Decisions, Action items, Open questions, Discussion: its topics are sub-headings).

    The notes themselves sit in ``body``. A click on them (not on a checkbox) asks for them to be edited
    (``edit_requested``, when ``editable``): NotesView then shows its NotesEditor in the body's place (``editor``)."""

    task_toggled = Signal(int, bool)
    edit_requested = Signal(int, object, object)    # (block number, the widget clicked or None, global QPoint)
    LINE = 23                   # 14.5 / 23 px, as the mockup's notes
    BULLET_TOP = 12             # the bullet dot on the first line's x-height middle (Qt sets the
                                # baseline at 4/5 of a fixed line height)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("gusan", "scrollContent")
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(32, 28, 32, 28)
        self._lay.setSpacing(0)
        self.tasks = []
        self.me = ""
        self.body = None
        self.editor = None          # NotesView's NotesEditor (kept from one render to the next)
        self.editable = False
        self.blocks = []            # [(the block's widget, its text label or None, kind)], in the notes' order

    def set_editor(self, editor):
        self.editor = editor
        editor.setParent(self)
        editor.hide()

    def render(self, md, banner=None, notices=(), written_by=None, blocks=None, editable=False, editing=False):
        """``blocks`` (instead of parsing ``md``): parse_notes' blocks, plus
        ("html", rich text) paragraphs (the transcript shown when there are no notes). Parsed from ``md``, a section with
        nothing under it is not shown and a topic under a section is a sub-heading (parse_notes(sections=True)).
        ``editable``: a click on the notes asks for them to be edited; ``editing``: the editor is shown instead."""
        if self.editor is not None:
            self._lay.removeWidget(self.editor)         # (it outlives the render: never deleted with the rest)
        clear_layout(self._lay)
        self.tasks = []
        self.blocks = []
        self.editable = bool(editable)
        lay = self._lay
        if banner is not None:
            lay.addWidget(banner)
            lay.addSpacing(20)
        for n in notices or ():
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(icon_label("alert", 15, "amber-tx"), 0, Qt.AlignTop)
            row.addWidget(tlabel(str(n), 13, 400, "muted", wrap=True), 1)
            lay.addLayout(row)
            lay.addSpacing(10)
        if notices:
            lay.addSpacing(10)
        self.body = QWidget(self)
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        first = True
        prev = None
        for kind, data in (parse_notes(md, sections=True) if blocks is None else blocks):
            text = None
            if kind == "head":
                if not first:
                    body.addSpacing(20)
                lb = text = tlabel(data, 18, 600, "ink", display=True, wrap=True)
                lb.setTextFormat(Qt.PlainText)          # a heading the AI wrote is text, never markup
                lb.setAccessibleName(data)
                body.addWidget(lb)
                body.addSpacing(10)
                widget = lb
            elif kind == "subhead":
                body.addSpacing(0 if prev in ("head", None) else 14)
                lb = text = tlabel(data, 15, 600, "ink", wrap=True)
                lb.setTextFormat(Qt.PlainText)
                lb.setAccessibleName(data)
                body.addWidget(lb)
                body.addSpacing(5)
                widget = lb
            elif kind == "task":
                if prev == "task":
                    body.addSpacing(4)
                done, task_text, idx = data
                item = ActionItem(done, task_text, idx, me=self.me, parent=self.body)
                item.toggled.connect(self.task_toggled)
                self.tasks.append(item)
                body.addWidget(item)
                widget, text = item, item.text_label
            elif kind == "bullet":
                if prev == "bullet":
                    body.addSpacing(4)
                widget = QWidget(self.body)
                row = QHBoxLayout(widget)
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(10)
                holder = QVBoxLayout()
                holder.setContentsMargins(0, self.BULLET_TOP, 0, 0)
                holder.addWidget(dot_label("text2", 5))
                holder.addStretch(1)
                row.addLayout(holder)
                t = text = tlabel("", 14.5, 400, "text", wrap=True)
                t.setTextFormat(Qt.RichText)
                t.setText(with_line_height(md_inline(data), self.LINE))
                t.setTextInteractionFlags(Qt.TextSelectableByMouse)
                row.addWidget(t, 1)
                body.addWidget(widget)
            else:
                if prev in ("para", "quote", "html"):
                    body.addSpacing(10)
                t = text = widget = tlabel("", 14.5, 400, "muted" if kind == "quote" else "text", wrap=True)
                t.setTextFormat(Qt.RichText)
                t.setText(with_line_height(data if kind == "html" else md_inline(data), self.LINE))
                t.setTextInteractionFlags(Qt.TextSelectableByMouse)
                body.addWidget(t)
            self.blocks.append((widget, text, kind))
            first = False
            prev = kind
        lay.addWidget(self.body)
        if self.editor is not None:
            lay.addWidget(self.editor)
            self.body.setVisible(not editing)
            self.editor.setVisible(bool(editing))
        if self.editable:
            self.body.setCursor(Qt.IBeamCursor)         # (the cue that a click puts the cursor there)
            self.body.installEventFilter(self)
            for w in self.body.findChildren(QWidget):
                if not isinstance(w, QCheckBox):
                    w.installEventFilter(self)
        if written_by is not None:
            lay.addSpacing(20)
            lay.addWidget(Divider(self))
            lay.addSpacing(20)
            lay.addWidget(written_by)
        lay.addStretch(1)

    # ── a click on the notes: edit them, right there ──
    def _block_at(self, widget):
        """The number of the block ``widget`` is (or is in), or -1."""
        w = widget
        while w is not None and w is not self.body:
            for i, (top, _text, _kind) in enumerate(self.blocks):
                if w is top:
                    return i
            w = w.parentWidget()
        return -1

    def _nearest_block(self, y):
        """The block nearest to ``y`` (in the body), for a click between two of them."""
        best, dist = -1, None
        for i, (top, _text, _kind) in enumerate(self.blocks):
            g = top.geometry()
            d = 0 if g.top() <= y <= g.bottom() else min(abs(y - g.top()), abs(y - g.bottom()))
            if dist is None or d < dist:
                best, dist = i, d
        return best

    def eventFilter(self, obj, ev):                                    # noqa: N802 (Qt name)
        if (ev.type() == QEvent.MouseButtonPress and self.editable and ev.button() == Qt.LeftButton
                and self.body is not None and isinstance(obj, QWidget)):
            gpos = ev.globalPosition().toPoint()
            if obj is self.body:
                i = self._nearest_block(ev.position().toPoint().y())
                self.edit_requested.emit(i, None, gpos)
            else:
                i = self._block_at(obj)
                if i < 0:
                    return False
                self.edit_requested.emit(i, obj, gpos)
            return True
        return False

    def mousePressEvent(self, e):                                       # noqa: N802 (Qt name)
        """A click in the margin beside the notes edits them too (the line nearest to it)."""
        body = self.body
        if (self.editable and e.button() == Qt.LeftButton and body is not None and body.isVisible()
                and body.geometry().top() <= e.position().y() <= body.geometry().bottom()):
            self.edit_requested.emit(self._nearest_block(int(e.position().y()) - body.y()), None,
                                     e.globalPosition().toPoint())
            e.accept()
            return
        super().mousePressEvent(e)


def written_by_row(label_text, parent=None):
    """'Written by Gusan Cloud · Mistral Small' from meta notes_engine_label."""
    text = (label_text or "").strip()
    if not text:
        return None
    parts = [p.strip() for p in text.split(" · ")]
    head, model = parts[0], " · ".join(parts[1:])
    if head == "Gusan Cloud":
        ic, words = "cloud", "Written by Gusan Cloud"
    elif head == "This computer":
        ic, words = "laptop", "Written on this computer"
    elif head == "Built-in formatter":
        ic, words = "text", "Written by the built-in formatter"
    else:
        ic, words = "key", "Written by " + head
    w = QWidget(parent)
    row = QHBoxLayout(w)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    row.addWidget(icon_label(ic, 15, "muted"), 0, Qt.AlignVCenter)
    row.addWidget(label(words, "muted", w))
    if model:
        sep = tlabel("·", 12.5, 400, "faint")
        row.addWidget(sep)
        m = label(model, "model", w)
        m.setFont(theme.font(12.5, tabular=True))
        row.addWidget(m)
    row.addStretch(1)
    w.setAccessibleName(words + (" · " + model if model else ""))
    return w


# ── the AI notes, edited where they are read ─────────────────────────────────
# NotesEditor is the notes as a QTextEdit, one block per block of parse_notes(md, sections=True) - the same headings,
# sub-headings, paragraphs, bullets and action items (their checkboxes drawn by hand) in the reading look, never a
# Markdown mark. It writes back the same Markdown notes.md had: a block nobody changed keeps its own lines, and what
# the notes hid (an empty section) stays where it was; a changed or new block is written the plain way
# (to_markdown). Inline bold and italic come and go as **bold** and *italic*.
_P_KIND = QTextFormat.UserProperty + 1         # block: "head" | "subhead" | "para" | "quote" | "bullet" | "task"
_P_LEVEL = QTextFormat.UserProperty + 2        # block: a heading's number of "#" in notes.md
_P_ORIG = QTextFormat.UserProperty + 3         # block: the notes' block it was made from (a split or a new one: none)
_P_SIG = QTextFormat.UserProperty + 4          # block: what it said then (still the same: its lines go back as they were)
_P_DONE = QTextFormat.UserProperty + 5         # block: an action item is ticked
_P_OWNER = QTextFormat.UserProperty + 6        # block: an action item's owner as notes.md says it ("Aram")
_P_OWNER_SHOWN = QTextFormat.UserProperty + 7  # block: ... and as the page shows it ("You")
_P_DUE = QTextFormat.UserProperty + 8          # block: its due as notes.md says it ("Wed")
_P_DUE_SHOWN = QTextFormat.UserProperty + 9    # block: ... and as the page shows it ("by Wed")
_P_PREFIX = QTextFormat.UserProperty + 10      # block: a bullet's own mark ("- ", "* ", "1. ")
_P_FACE = QTextFormat.UserProperty + 11        # block: the room an action item's owner's faces take before its text
_P_ROLE = QTextFormat.UserProperty + 20        # text: "owner" | "due" (an action item's parts), else none
_P_BOLD = QTextFormat.UserProperty + 21        # text: **bold** (a heading's own weight is not bold text)
_LIST_KINDS = ("bullet", "task")
_HEAD_KINDS = ("head", "subhead")
_TASK_BOX, _TASK_GUTTER, _BULLET_GUTTER = 18, 28, 15         # (ActionItem's 18 px box and its 10 px gap)
_SPACING_AFTER = {"head": 10, "subhead": 5}


def _gap(prev, kind):
    """The room above a block that follows a ``prev`` block: NotesDoc's spacing, so editing moves nothing. (An action
    item's 22 px line sits in a row of 30: 4 px above and below it.)"""
    if prev is None:
        return 4 if kind == "task" else 0
    g = _SPACING_AFTER.get(prev, 0)
    if kind == "head":
        g += 20
    elif kind == "subhead":
        g += 0 if prev == "head" else 14
    elif kind in _LIST_KINDS:
        g += 4 if prev == kind else 0
    elif kind in ("para", "quote"):
        g += 10 if prev in ("para", "quote") else 0
    return g + (4 if kind == "task" else 0) + (4 if prev == "task" else 0)


def _notes_hash(md):
    """A short fingerprint of the notes: meta ``notes_edited`` holds the one of the notes the person last changed,
    so "Rewrite notes" can tell notes they edited from the ones Gusan wrote."""
    return hashlib.sha1((md or "").encode("utf-8")).hexdigest()[:16]


def notes_ranges(md):
    """[(first line, last line)] in ``md.split("\\n")`` of each block parse_notes(md, sections=True) gives - the lines a
    block was read from - or None when that can't be told for sure (the notes are then written back block by block).
    It reads the lines as rich_text does, and checks it read the same blocks."""
    try:
        R = rich_text
        lines = [ln[:-1] if ln.endswith("\r") else ln for ln in (md or "").split("\n")]
        out, para = [], []

        def flush():
            if para:
                out.append((("para", " ".join(t for t, _i in para)), para[0][1], para[-1][1]))
                del para[:]
        i, n = 0, len(lines)
        while i < n:
            raw = lines[i]
            s = raw.strip()
            if not s:
                flush()
                i += 1
                continue
            f = R._FENCE_RE.match(raw)
            if f:
                flush()
                mark = f.group(1)
                closing = re.compile(r"^\s*%s{%d,}\s*$" % (re.escape(mark[0]), len(mark)))
                start, body = i, []
                i += 1
                while i < n and not closing.match(lines[i]):
                    body.append(lines[i])
                    i += 1
                out.append((("code", f.group(2), "\n".join(body)), start, min(i, n - 1)))
                i += 1
                continue
            here = i
            i += 1
            m = R._HEAD_RE.match(s)
            if m:
                flush()
                out.append((("head", len(m.group(1)), R._strip_md(m.group(2))), here, here))
                continue
            m = R._BOLD_HEAD_RE.match(s)
            if m:
                flush()
                out.append((("head", R.BOLD_HEAD_LEVEL, m.group(1).strip()), here, here))
                continue
            m = R._TASK_RE.match(s)
            if m:
                flush()
                out.append((("task", m.group(1).lower() == "x", m.group(2), here), here, here))
                continue
            m = R._NUM_RE.match(s)
            if m:
                flush()
                out.append((("num", int(m.group(1)), m.group(2)), here, here))
                continue
            m = R._BULLET_RE.match(s)
            if m:
                flush()
                out.append((("bullet", m.group(1)), here, here))
                continue
            if s.startswith(">"):
                flush()
                out.append((("quote", s.lstrip("> ").strip()), here, here))
                continue
            if R._RULE_RE.fullmatch(s):
                flush()
                continue
            para.append((s, here))
        flush()
        blocks = [b for b, _s, _e in out]
        if blocks != [b for b, _gap in R._scan(md, " ")]:
            return None
        where = {id(b): (s, e) for b, s, e in out}
        ranges = [where[id(b)] for b in R._without_empty_sections(blocks)]
        if len(ranges) != len(parse_notes(md, sections=True)):
            return None
        return ranges
    except Exception:
        logger.debug("the notes' lines could not be told apart", exc_info=True)
        return None


def _starts_block(line):
    """A notes.md line that begins a block of its own (a heading, an item, a quote, a fence, a rule)."""
    s = (line or "").strip()
    try:
        return bool(rich_text._BLOCK_START_RE.match(line) or rich_text._BOLD_HEAD_RE.match(s)
                    or rich_text._RULE_RE.fullmatch(s))
    except Exception:
        return s.startswith(("#", "-", "*", ">", "`", "~"))


def _needs_blank(prev, kind):
    """A blank line between a ``prev`` block and the next: before a heading, and between two paragraphs (one line
    under another would be read as one paragraph)."""
    return kind in _HEAD_KINDS or (prev in ("para", "quote", "line") and kind in ("para", "quote"))


def _assemble(items, tail):
    """[("gap", line) | (kind, text)] -> notes.md: a line between blocks where Markdown needs one, never two blank
    lines, none at the start or the end (``tail``: the file ends in a new line)."""
    out, prev = [], None
    for kind, text in items:
        if kind == "gap":
            if not text.strip():
                if prev not in (None, "blank"):
                    out.append(text)
                    prev = "blank"
                continue
            if prev in ("para", "quote") and not _starts_block(text):
                out.append("")
            out.append(text)
            prev = "line"
            continue
        if not text.strip():
            continue                                    # a block emptied while editing is gone
        if prev not in (None, "blank") and _needs_blank(prev, kind):
            out.append("")
        out.append(text)
        prev = kind
    while out and not out[-1].strip():
        out.pop()
    md = "\n".join(out)
    return md + "\n" if (tail and md) else md


def _wrap(text, bold, italic):
    """A run of text with its **bold** / *italic* marks (the spaces at its ends stay outside them)."""
    core = text.strip()
    if not core or not (bold or italic):
        return text
    lead, trail = text[:len(text) - len(text.lstrip())], text[len(text.rstrip()):]
    mark = ("**_", "_**") if bold and italic else (("**", "**") if bold else ("*", "*"))
    return lead + mark[0] + core + mark[1] + trail


def _inline_md(runs):
    """[(text, bold, italic)] -> one line of Markdown."""
    merged = []
    for text, bold, italic in runs:
        if merged and merged[-1][1:] == (bool(bold), bool(italic)):
            merged[-1] = (merged[-1][0] + text, bool(bold), bool(italic))
        else:
            merged.append((text, bool(bold), bool(italic)))
    return "".join(_wrap(t, b, i) for t, b, i in merged).strip()


def _plain_due(text):
    """A due typed while editing, as notes.md keeps it: "by Friday" is "Friday" (the page says "by" again)."""
    s = " ".join((text or "").split())
    if s.lower().startswith("by "):
        rest = s[3:].strip()
        try:
            if rich_text._BY_DUE.match(rest):
                return rest
        except Exception:
            return rest
    return s


class NotesEditor(QTextEdit):
    """The AI notes being edited (see the notes above): as tall as its text (the notes' own scroll area scrolls), no
    frame, Esc ends it (``finished``), and so does Tab or a click that takes the cursor away (``left``)."""

    finished = Signal()
    left = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("gusan", "notesEdit")
        self.setAccessibleName("AI notes")
        self.setFrameShape(QFrame.NoFrame)
        self.setAcceptRichText(False)                   # a paste is plain text in the notes' own look
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setLineWrapMode(QTextEdit.WidgetWidth)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.viewport().setAutoFillBackground(False)
        self.viewport().setMouseTracking(True)
        self.setFont(theme.font(14.5))
        doc = self.document()
        doc.setDocumentMargin(0)
        doc.setDefaultFont(theme.font(14.5))
        doc.documentLayout().documentSizeChanged.connect(self.fit)
        self.me = ""
        self._md = ""
        self._lines = []
        self._ranges = None
        self._src = []
        self._faces = {}

    # ── the notes in, the notes out ──
    def load(self, md, me=""):
        """Show ``md`` (notes.md) to be edited; nothing to undo yet."""
        self.me = me or ""
        self._md = md or ""
        self._lines = self._md.split("\n")
        blocks = parse_notes(self._md, sections=True)
        self._ranges = notes_ranges(self._md)
        self._src = ["\n".join(self._lines[s:e + 1]) for s, e in self._ranges] if self._ranges else [None] * len(blocks)
        self._faces = {}
        doc = self.document()
        doc.setUndoRedoEnabled(False)
        doc.clear()
        c = QTextCursor(doc)
        for i, (kind, data) in enumerate(blocks):
            bf = QTextBlockFormat()
            bf.setProperty(_P_KIND, kind if kind in ("head", "subhead", "para", "quote", "bullet", "task") else "para")
            bf.setProperty(_P_ORIG, i)
            src = self._src[i] if i < len(self._src) else None
            runs = []
            if kind in _HEAD_KINDS:
                level = 2 if kind == "head" else 3
                s = (src or "").strip()
                m = rich_text._HEAD_RE.match(s) if s else None
                if m:
                    level = len(m.group(1))
                elif s and rich_text._BOLD_HEAD_RE.match(s):
                    level = rich_text.BOLD_HEAD_LEVEL
                bf.setProperty(_P_LEVEL, level)
                runs = [(str(data), False, False, None)]
            elif kind == "task":
                done, text, _idx = data
                task, owner, due_shown = parse_task(text)
                _t, _o, due = rich_text.split_task(text)
                shown = owner_shown(owner, self.me)
                bf.setProperty(_P_DONE, bool(done))
                bf.setProperty(_P_OWNER, owner)
                bf.setProperty(_P_OWNER_SHOWN, shown)
                bf.setProperty(_P_DUE, due)
                bf.setProperty(_P_DUE_SHOWN, due_shown)
                faces = min(3, len(owner_names(owner)))
                bf.setProperty(_P_FACE, (22 + 15 * (faces - 1) + 10) if faces else 0)   # (as ActionItem: 10 px after)
                if shown:
                    runs += [(shown, False, False, "owner"), ("  ", False, False, None)]
                runs += [(t, b, it, None) for t, b, it in rich_text.inline_runs(task)]
                if due_shown:
                    runs += [("  ", False, False, None), (due_shown, False, False, "due")]
            else:
                if kind == "bullet":
                    m = re.match(r"^\s*([-*•]|\d+[.)])\s+", src or "")
                    bf.setProperty(_P_PREFIX, (m.group(1) + " ") if m else "- ")
                runs = [(t, b, it, None) for t, b, it in rich_text.inline_runs(str(data).replace("\n", " "))]
            if i == 0:
                c.setBlockFormat(bf)
            else:
                c.insertBlock(bf)
            for text, bold, italic, role in runs:
                fmt = QTextCharFormat()
                if bold:
                    fmt.setProperty(_P_BOLD, True)
                if italic:
                    fmt.setFontItalic(True)
                if role:
                    fmt.setProperty(_P_ROLE, role)
                c.insertText(text, fmt)
        self.restyle(undoable=False)
        b = doc.begin()
        while b.isValid():                              # what each block says now: unchanged, it goes back as it was
            bf = b.blockFormat()
            bf.setProperty(_P_SIG, self._sig(b))
            QTextCursor(b).setBlockFormat(bf)
            b = b.next()
        doc.setUndoRedoEnabled(True)
        doc.setModified(False)
        self.fit()

    @staticmethod
    def kind(block):
        return str(block.blockFormat().property(_P_KIND) or "para")

    @staticmethod
    def _runs(block):
        """The block's text as merged runs: [(text, bold, italic, role)]."""
        out = []
        it = block.begin()
        while not it.atEnd():
            f = it.fragment()
            it += 1
            if not f.isValid():
                continue
            fmt = f.charFormat()
            role = fmt.property(_P_ROLE) or None
            key = (bool(fmt.property(_P_BOLD)), bool(fmt.fontItalic()), role)
            text = (f.text().replace(" ", " ").replace(" ", " ").replace(" ", " ")
                    .replace("￼", ""))
            if out and out[-1][1:] == key:
                out[-1] = (out[-1][0] + text,) + key
            else:
                out.append((text,) + key)
        return out

    def _sig(self, block):
        bf = block.blockFormat()
        return repr((self.kind(block), bf.property(_P_LEVEL), self._runs(block)))

    def _block_md(self, block):
        """One block as notes.md writes it ("" for an empty one)."""
        bf = block.blockFormat()
        kind = self.kind(block)
        orig = bf.property(_P_ORIG)
        src = self._src[orig] if isinstance(orig, int) and 0 <= orig < len(self._src) else None
        done = bool(bf.property(_P_DONE))
        if src is not None and bf.property(_P_SIG) == self._sig(block):
            if kind == "task":                          # the same words: only its box may have been ticked
                return toggle_task_line(src, 0, done)
            return src
        runs = self._runs(block)
        if kind in _HEAD_KINDS:
            text = " ".join("".join(r[0] for r in runs).split())
            level = bf.property(_P_LEVEL) or (2 if kind == "head" else 3)
            return ("#" * int(level) + " " + text) if text else ""
        if kind == "task":
            owner_text = " ".join("".join(r[0] for r in runs if r[3] == "owner").split())
            due_text = " ".join("".join(r[0] for r in runs if r[3] == "due").split())
            task = _inline_md([r[:3] for r in runs if r[3] is None])
            owner = (bf.property(_P_OWNER) or "") if owner_text and owner_text == bf.property(_P_OWNER_SHOWN) \
                else owner_text
            due = (bf.property(_P_DUE) or "") if due_text and due_text == bf.property(_P_DUE_SHOWN) \
                else _plain_due(due_text)
            meta = rich_text.render_task_meta(owner, due)
            if not (task or meta):
                return ""
            return ("- [x] " if done else "- [ ] ") + (task + meta if task else meta.lstrip())
        text = _inline_md([r[:3] for r in runs])
        if not text:
            return ""
        if kind == "quote":
            return "> " + text
        if kind == "bullet":
            return (bf.property(_P_PREFIX) or "- ") + text
        return text

    def to_markdown(self):
        """The notes as they are now, in the Markdown notes.md had (see the notes above this class)."""
        doc = self.document()
        entries = []
        b = doc.begin()
        while b.isValid():
            orig = b.blockFormat().property(_P_ORIG)
            entries.append((orig if isinstance(orig, int) else None, self.kind(b), self._block_md(b)))
            b = b.next()
        n = len(self._src)
        if ([e[0] for e in entries] == list(range(n)) and self._ranges
                and all(e[2] == self._src[i] for i, e in enumerate(entries))):
            return self._md                             # nothing changed
        tail = self._md.endswith("\n")
        if not self._ranges:
            return _assemble([(k, t) for _o, k, t in entries], tail)
        # Each block made from the notes stands where its lines were; a new block (or the second half of a split one)
        # follows the block before it; the lines no block was read from (blank ones, an empty section) stay.
        lead, groups, last = [], {}, -1
        for orig, kind, text in entries:
            if orig is not None and last < orig < n:
                last = orig
                groups[orig] = [(kind, text)]
            elif last < 0:
                lead.append((kind, text))
            else:
                groups[last].append((kind, text))
        items = list(lead)
        pos = 0
        for i, (s, e) in enumerate(self._ranges):
            items += [("gap", ln) for ln in self._lines[pos:s]]
            items += groups.get(i, [])
            pos = e + 1
        items += [("gap", ln) for ln in self._lines[pos:]]
        return _assemble(items, tail)

    # ── the look ──
    def _char_format(self, kind, done, role, bold, italic):
        fmt = QTextCharFormat()
        if kind == "head":
            font, tone = theme.font(18, 600, display=True), "ink"
        elif kind == "subhead":
            font, tone = theme.font(15, 600), "ink"
        elif role == "owner":
            font, tone = theme.font(14.5, 700), "ink"
        elif role == "due":
            font, tone = theme.font(12.5), "muted"
        else:
            font = theme.font(14.5, 700 if bold else 400)
            tone = "muted" if kind == "quote" or (kind == "task" and done) else "text"
        if italic and kind not in _HEAD_KINDS:
            font.setItalic(True)
        fmt.setFont(font)
        fmt.setForeground(theme.qcolor(tone))
        if kind == "task" and done and not role:
            fmt.setFontStrikeOut(True)
        if role:
            fmt.setProperty(_P_ROLE, role)
        if bold and kind not in _HEAD_KINDS:
            fmt.setProperty(_P_BOLD, True)
        return fmt

    def restyle(self, undoable=True):
        """Every block in its kind's look, after the place it has (the spacing above a block depends on the one before
        it); a theme switch draws the colours again. One undo step with whatever changed the blocks."""
        doc = self.document()
        c = QTextCursor(doc)
        if undoable:
            c.beginEditBlock()
        prev = None
        b = doc.begin()
        while b.isValid():
            kind = self.kind(b)
            bf = b.blockFormat()
            bf.setTopMargin(_gap(prev, kind))
            bf.setBottomMargin(4 if kind == "task" and not b.next().isValid() else 0)
            fixed = QTextBlockFormat.LineHeightTypes.FixedHeight.value
            if kind in ("para", "quote", "bullet"):
                bf.setLineHeight(NotesDoc.LINE, fixed)
            elif kind == "task":
                bf.setLineHeight(22, fixed)
            else:
                bf.setLineHeight(100, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            gutter = {"bullet": _BULLET_GUTTER, "task": _TASK_GUTTER + int(bf.property(_P_FACE) or 0)}.get(kind, 0)
            bf.setLeftMargin(gutter)
            bf.setTextIndent(0)
            bf.setIndent(0)
            c.setPosition(b.position())
            c.setBlockFormat(bf)
            done = bool(bf.property(_P_DONE))
            c.setBlockCharFormat(self._char_format(kind, done, None, False, False))
            it = b.begin()
            pieces = []
            while not it.atEnd():
                f = it.fragment()
                it += 1
                if f.isValid():
                    fmt = f.charFormat()
                    pieces.append((f.position(), f.length(), fmt.property(_P_ROLE) or None,
                                   bool(fmt.property(_P_BOLD)), bool(fmt.fontItalic())))
            for pos, length, role, bold, italic in pieces:
                c.setPosition(pos)
                c.setPosition(pos + length, QTextCursor.KeepAnchor)
                c.setCharFormat(self._char_format(kind, done, role, bold, italic))
            if kind == "task" and done:
                self._unstrike_gaps(c, b)
            prev = kind
            b = b.next()
        if undoable:
            c.endEditBlock()
        self._faces = {}
        self.viewport().update()

    def fit(self, *_):
        """As tall as the text: nothing scrolls inside (the page does)."""
        h = int(math.ceil(self.document().size().height())) + 2 * self.frameWidth() + 2
        if self.height() != h or self.minimumHeight() != h:
            self.setFixedHeight(h)
            self.resize(self.width(), h)
        if self.verticalScrollBar().value():
            self.verticalScrollBar().setValue(0)

    # ── where things are ──
    def _line_origin(self, block):
        """Where the block's first line starts, in the viewport."""
        lay = block.layout()
        pos = lay.position()
        if lay.lineCount():
            line = lay.lineAt(0)
            pos = pos + QPointF(line.x(), line.y())
        return pos - QPointF(self.horizontalScrollBar().value(), self.verticalScrollBar().value())

    def box_rect(self, block):
        """An action item's checkbox, in the viewport."""
        o = self._line_origin(block)
        face = int(block.blockFormat().property(_P_FACE) or 0)
        return QRectF(o.x() - _TASK_GUTTER - face, o.y() + (22 - _TASK_BOX) / 2.0, _TASK_BOX, _TASK_BOX)

    def _box_at(self, pos):
        b = self.document().begin()
        while b.isValid():
            if self.kind(b) == "task" and self.box_rect(b).adjusted(-4, -4, 4, 4).contains(QPointF(pos)):
                return b
            b = b.next()
        return None

    def place(self, index, rel=None, at_end=False):
        """Put the cursor in block ``index``: at ``rel`` (a point from the top left of the block's text as it was read),
        at its end, or at its start."""
        doc = self.document()
        if doc.blockCount() == 0:
            return
        b = doc.findBlockByNumber(index) if 0 <= index < doc.blockCount() else doc.lastBlock()
        c = QTextCursor(b)
        if at_end:
            c.movePosition(QTextCursor.EndOfBlock)
        elif rel is not None:
            lay = b.layout()
            r = lay.boundingRect()
            o = self._line_origin(b) + QPointF(self.horizontalScrollBar().value(), self.verticalScrollBar().value())
            y = min(max(o.y() + rel.y(), lay.position().y() + 1), lay.position().y() + r.height() - 1)
            hit = doc.documentLayout().hitTest(QPointF(o.x() + max(0, rel.x()), y), Qt.FuzzyHit)
            if hit >= 0:
                c.setPosition(min(max(hit, b.position()), b.position() + b.length() - 1))
        self.setTextCursor(c)

    def block_top(self, index):
        """The y of block ``index``'s first line in the editor (or 0)."""
        b = self.document().findBlockByNumber(index)
        return int(self._line_origin(b).y()) if b.isValid() else 0

    # ── editing ──
    def toggle_task(self, block, done=None):
        bf = block.blockFormat()
        done = (not bool(bf.property(_P_DONE))) if done is None else bool(done)
        c = QTextCursor(block)
        c.beginEditBlock()
        bf.setProperty(_P_DONE, done)
        c.setBlockFormat(bf)
        kind = self.kind(block)
        it = block.begin()
        pieces = []
        while not it.atEnd():
            f = it.fragment()
            it += 1
            if f.isValid():
                fmt = f.charFormat()
                pieces.append((f.position(), f.length(), fmt.property(_P_ROLE) or None,
                               bool(fmt.property(_P_BOLD)), bool(fmt.fontItalic())))
        for pos, length, role, bold, italic in pieces:
            c.setPosition(pos)
            c.setPosition(pos + length, QTextCursor.KeepAnchor)
            c.setCharFormat(self._char_format(kind, done, role, bold, italic))
        if kind == "task" and done:
            self._unstrike_gaps(c, block)
        c.endEditBlock()
        self.viewport().update()

    @staticmethod
    def _unstrike_gaps(c, block):
        """A ticked item is struck through its words only: not the room after the owner or before the due."""
        text, start = block.text(), block.position()
        spans = []
        it = block.begin()
        while not it.atEnd():
            f = it.fragment()
            it += 1
            if f.isValid() and not f.charFormat().property(_P_ROLE):
                a = f.position() - start
                if spans and spans[-1][1] == a:
                    spans[-1] = (spans[-1][0], a + f.length())
                else:
                    spans.append((a, a + f.length()))
        plain = QTextCharFormat()
        plain.setFontStrikeOut(False)
        for a, e in spans:
            seg = text[a:e]
            lead, trail = len(seg) - len(seg.lstrip()), len(seg) - len(seg.rstrip())
            for x, y in ((a, a + lead), (e - trail, e)):
                if y > x:
                    c.setPosition(start + x)
                    c.setPosition(start + y, QTextCursor.KeepAnchor)
                    c.mergeCharFormat(plain)

    def _set_kind(self, block, kind, cursor=None):
        """``block`` becomes a paragraph, a bullet... (its action item's parts are plain text then)."""
        bf = block.blockFormat()
        bf.setProperty(_P_KIND, kind)
        for p in (_P_DONE, _P_OWNER, _P_OWNER_SHOWN, _P_DUE, _P_DUE_SHOWN, _P_FACE):
            bf.clearProperty(p)
        c = cursor or QTextCursor(block)
        c.setPosition(block.position())
        c.setBlockFormat(bf)
        it = block.begin()
        pieces = []
        while not it.atEnd():
            f = it.fragment()
            it += 1
            if f.isValid() and f.charFormat().property(_P_ROLE):
                pieces.append((f.position(), f.length(), QTextCharFormat(f.charFormat())))
        for pos, length, fmt in pieces:             # an owner or a due is plain text in a paragraph
            fmt.clearProperty(_P_ROLE)
            c.setPosition(pos)
            c.setPosition(pos + length, QTextCursor.KeepAnchor)
            c.setCharFormat(fmt)
        c.setPosition(block.position())

    def _new_block(self, c, kind):
        """A fresh block of ``kind`` after the cursor's (nothing of the one before carried over)."""
        bf = QTextBlockFormat()
        bf.setProperty(_P_KIND, kind)
        prefix = c.block().blockFormat().property(_P_PREFIX)
        if kind == "bullet" and prefix:
            bf.setProperty(_P_PREFIX, prefix)
        c.insertBlock(bf, self._char_format(kind, False, None, False, False))

    def _enter(self):
        c = self.textCursor()
        c.beginEditBlock()
        if c.hasSelection():
            c.removeSelectedText()
        b = c.block()
        kind = self.kind(b)
        if kind in _LIST_KINDS and not b.text().strip():
            self._set_kind(b, "para", c)                # Enter on an empty item ends the list
        elif c.atBlockEnd():
            self._new_block(c, {"head": "para", "subhead": "para", "quote": "para"}.get(kind, kind))
        else:
            c.insertBlock()                             # split: both halves keep the kind
            bf = c.block().blockFormat()
            bf.clearProperty(_P_FACE)
            c.setBlockFormat(bf)
        self.restyle_in(c)
        c.endEditBlock()
        self.setTextCursor(c)
        self.ensureCursorVisible()

    def restyle_in(self, _cursor):
        """restyle() inside an edit the cursor has open (one undo step)."""
        self.restyle(undoable=False)

    def _toggle_inline(self, prop):
        c = self.textCursor()
        if prop == "bold":
            on = not bool(c.charFormat().property(_P_BOLD))
            kind = self.kind(c.block())
            if kind in _HEAD_KINDS:
                return
            fmt = QTextCharFormat()
            fmt.setProperty(_P_BOLD, on)
            fmt.setFontWeight(700 if on else 400)
        else:
            on = not c.charFormat().fontItalic()
            fmt = QTextCharFormat()
            fmt.setFontItalic(on)
        if c.hasSelection():
            c.mergeCharFormat(fmt)
        else:
            self.mergeCurrentCharFormat(fmt)

    def event(self, e):                                                 # noqa: N802 (Qt name)
        if e.type() == QEvent.ShortcutOverride and e.key() == Qt.Key_Escape:
            e.accept()                                  # Esc ends the editing, never a shortcut of the window
            return True
        return super().event(e)

    def keyPressEvent(self, e):                                         # noqa: N802 (Qt name)
        key, mods = e.key(), e.modifiers()
        if key == Qt.Key_Escape:
            e.accept()
            self.finished.emit()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter) and not (mods & (Qt.ControlModifier | Qt.AltModifier)):
            e.accept()
            self._enter()
            return
        if e.matches(QKeySequence.Bold):
            e.accept()
            self._toggle_inline("bold")
            return
        if e.matches(QKeySequence.Italic):
            e.accept()
            self._toggle_inline("italic")
            return
        c = self.textCursor()
        if (key == Qt.Key_Backspace and not c.hasSelection() and c.atBlockStart()
                and self.kind(c.block()) in _LIST_KINDS and not (mods & (Qt.ControlModifier | Qt.AltModifier))):
            e.accept()                                  # Backspace at an item's start: a paragraph again
            c.beginEditBlock()
            self._set_kind(c.block(), "para", c)
            self.restyle_in(c)
            c.endEditBlock()
            return
        joins = (c.hasSelection() and c.document().findBlock(c.selectionStart()).blockNumber()
                 != c.document().findBlock(c.selectionEnd()).blockNumber()) \
            or (key == Qt.Key_Backspace and c.atBlockStart()) or (key == Qt.Key_Delete and c.atBlockEnd())
        if not joins:
            super().keyPressEvent(e)
            return
        count = self.document().blockCount()
        c.beginEditBlock()                              # two blocks become one: one undo step with its new look
        super().keyPressEvent(e)
        if self.document().blockCount() != count:
            self.restyle(undoable=False)
        c.endEditBlock()

    def insertFromMimeData(self, source):                               # noqa: N802 (Qt name)
        """A paste (or a drop) is plain text: one line in the block the cursor is in, each other line a block of the same
        kind after it."""
        text = source.text() if source is not None and source.hasText() else ""
        if not text:
            return
        lines = text.replace("\r\n", "\n").replace("\r", "\n").replace(" ", "\n").replace(" ", "\n")
        lines = lines.split("\n")
        c = self.textCursor()
        c.beginEditBlock()
        if c.hasSelection():
            c.removeSelectedText()
        for k, line in enumerate(lines):
            if k:
                kind = self.kind(c.block())
                self._new_block(c, {"head": "para", "subhead": "para", "quote": "para"}.get(kind, kind))
            fmt = QTextCharFormat(c.charFormat())
            fmt.clearProperty(_P_ROLE)
            c.insertText(line.replace("\t", " "), fmt)
        self.restyle_in(c)
        c.endEditBlock()
        self.setTextCursor(c)
        self.ensureCursorVisible()

    def canInsertFromMimeData(self, source):                           # noqa: N802 (Qt name)
        return source is not None and source.hasText()

    def mousePressEvent(self, e):                                       # noqa: N802 (Qt name)
        if e.button() == Qt.LeftButton:
            b = self._box_at(e.position())
            if b is not None:
                e.accept()
                self.toggle_task(b)
                return
        super().mousePressEvent(e)

    def wheelEvent(self, e):                                            # noqa: N802 (Qt name)
        e.ignore()                                      # the page scrolls under the wheel, never the editor itself

    def mouseMoveEvent(self, e):                                        # noqa: N802 (Qt name)
        super().mouseMoveEvent(e)
        if not e.buttons():
            self.viewport().setCursor(Qt.PointingHandCursor if self._box_at(e.position()) is not None
                                      else Qt.IBeamCursor)

    def focusOutEvent(self, e):                                         # noqa: N802 (Qt name)
        super().focusOutEvent(e)
        if e.reason() not in (Qt.PopupFocusReason, Qt.ActiveWindowFocusReason):
            self.left.emit()                            # (the view looks at where the cursor went)

    # ── the parts drawn by hand: bullet dots, checkboxes, the owners' faces ──
    def _face(self, block):
        """The faces drawn before an action item that names a person, as a picture (None without one)."""
        if not block.blockFormat().property(_P_FACE):
            return None
        runs = self._runs(block)
        owner_text = " ".join("".join(r[0] for r in runs if r[3] == "owner").split())
        if not owner_text:
            return None
        bf = block.blockFormat()
        names = owner_names(bf.property(_P_OWNER) if owner_text == bf.property(_P_OWNER_SHOWN) else owner_text)
        key = (tuple(names), self.me)
        face = self._faces.get(key)
        if face is None:
            w = Faces(owner_faces(names, self.me), 22, me=self.me)       # (drawn once into a picture, in this look)
            face = None
            if w.width():
                dpr = max(1.0, self.devicePixelRatioF())
                face = QPixmap(int(math.ceil(w.width() * dpr)), int(math.ceil(w.height() * dpr)))
                face.setDevicePixelRatio(dpr)
                face.fill(Qt.transparent)
                w.render(face, QPoint(0, 0), QRegion(), QWidget.RenderFlag.DrawChildren)    # (no background)
            w.deleteLater()
            self._faces[key] = face
        return face

    def paintEvent(self, e):                                            # noqa: N802 (Qt name)
        super().paintEvent(e)
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.Antialiasing, True)
        top, bottom = e.rect().top() - 40, e.rect().bottom() + 40
        b = self.document().begin()
        while b.isValid():
            kind = self.kind(b)
            if kind in _LIST_KINDS:
                o = self._line_origin(b)
                if top <= o.y() <= bottom:
                    if kind == "bullet":
                        # (where the reading look's dot is, against the words: its label sits 3 px lower there)
                        p.drawPixmap(QPointF(o.x() - _BULLET_GUTTER, o.y() + NotesDoc.BULLET_TOP - 3),
                                     dot_pixmap("text2", 5))
                    else:
                        self._paint_box(p, b)
                        face = self._face(b)
                        if face is not None:
                            gutter = int(b.blockFormat().property(_P_FACE) or 0)
                            p.drawPixmap(QPointF(o.x() - gutter, o.y()), face)
            b = b.next()
        p.end()

    def _paint_box(self, p, block):
        """The QSS's QCheckBox::indicator, drawn by hand: 18 px, a 1.5 px border, 5 px corners; ticked, blue with
        assets/check.svg's white check in it."""
        r = self.box_rect(block)
        done = bool(block.blockFormat().property(_P_DONE))
        p.setPen(QPen(theme.qcolor("blue" if done else "line2"), 1.5))
        p.setBrush(theme.qcolor("blue" if done else "input"))
        p.drawRoundedRect(r.adjusted(0.75, 0.75, -0.75, -0.75), 4.25, 4.25)
        if done:
            inner = r.adjusted(1.5, 1.5, -1.5, -1.5)
            k = inner.width() / 24.0
            pen = QPen(theme.qcolor("on-accent"), 4 * k)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            points = ((20, 6), (9, 17), (4, 12))                  # (check.svg's polyline, in its 24 px box)
            p.drawPolyline(QPolygonF([QPointF(inner.x() + x * k, inner.y() + y * k) for x, y in points]))


class EditableTitle(ElidedTitle):
    """The meeting's name at the top of its page: a click edits it right there (``clicked``, with the global point);
    the I-beam cursor and a faint pen beside the name on hover say so."""

    clicked = Signal(object)

    def __init__(self, text="", role="title", parent=None):
        super().__init__(text, role, parent)
        self.setCursor(Qt.IBeamCursor)
        self._hover = False

    def enterEvent(self, e):                                            # noqa: N802 (Qt name)
        super().enterEvent(e)
        self._hover = True
        self.update()

    def leaveEvent(self, e):                                            # noqa: N802 (Qt name)
        super().leaveEvent(e)
        self._hover = False
        self.update()

    def mousePressEvent(self, e):                                       # noqa: N802 (Qt name)
        if e.button() == Qt.LeftButton:
            e.accept()
            self.clicked.emit(e.globalPosition().toPoint())
            return
        super().mousePressEvent(e)

    def paintEvent(self, e):                                            # noqa: N802 (Qt name)
        super().paintEvent(e)
        if not self._hover or not self.text():
            return
        r = self.contentsRect()
        x = r.left() + self.fontMetrics().horizontalAdvance(self.text()) + 10
        if x + 16 > r.right():
            return                                      # (a name that fills the line: the cursor says it is enough)
        p = QPainter(self)
        p.drawPixmap(QPointF(x, r.top() + (r.height() - 16) / 2.0), icons.pixmap("pen", 16, "faint"))
        p.end()


class TitleField(QLineEdit):
    """The meeting's name being edited (in the title's own font, where the title was): Esc gives up (``cancelled``)."""

    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("gusan", "titleEdit")
        self.setFrame(False)
        self.setAccessibleName("Meeting name")
        self.setMaxLength(200)
        self.setTextMargins(-2, 0, 0, 0)                # (QLineEdit's own 2 px: the name stays where it was)

    def event(self, e):                                                 # noqa: N802 (Qt name)
        if e.type() == QEvent.ShortcutOverride and e.key() == Qt.Key_Escape:
            e.accept()
            return True
        return super().event(e)

    def keyPressEvent(self, e):                                         # noqa: N802 (Qt name)
        if e.key() == Qt.Key_Escape:
            e.accept()
            self.cancelled.emit()
            return
        super().keyPressEvent(e)


class NotesView(QWidget):
    """One saved meeting: AI notes / Transcript / My notes, Copy, Export, Continue
    recording (Pro), and ⋯ (Rewrite notes, Rename, Show in folder, Delete).

    The AI notes are edited where they are read: a click in them shows a NotesEditor in their place (begin_edit),
    what is typed is saved on its own (like My notes: a short timer, notes.md written on the worker), and Esc, a click
    outside the notes card, another tab or another meeting ends it (end_edit) - saved first. The title is edited in
    place too (a click on it)."""

    _notion_settings = Signal(dict)     # settings a Notion send changed (from its worker thread)

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.page = page
        self.app = page.app
        self._notion_settings.connect(self._save_notion_settings)
        self.folder = None
        self.data = {}
        theme.on_change(self, self._on_theme)
        self._keep_view = None          # (tab, notes scroll, transcript scroll) a reload puts back
        self._bg = BgRunner(self)
        self._load_token = 0
        self._notes_save = QTimer(self)
        self._notes_save.setSingleShot(True)
        self._notes_save.setInterval(800)
        self._notes_save.timeout.connect(self._save_my_notes)
        self._editing = False           # the AI notes are being edited (NotesEditor shown in their place)
        self._edit_folder = None
        self._ai_last = ""              # the notes as last written while editing (nothing new: nothing written)
        self._ai_save = QTimer(self)
        self._ai_save.setSingleShot(True)
        self._ai_save.setInterval(800)
        self._ai_save.timeout.connect(self._save_ai_notes)
        self._ai_inflight = None        # threading.Event of the last edit handed to a worker (set once it is on disk)
        self._title_editing = False
        self._title_folder = None
        self._title_before = ""
        self._flash = QTimer(self)
        self._flash.setSingleShot(True)
        self._flash.setInterval(FLASH_MS)
        self._flash.timeout.connect(self._end_flash)
        self._note = QTimer(self)
        self._note.setSingleShot(True)
        self._note.setInterval(NOTE_MS)
        self._note.timeout.connect(self._end_note)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())
        root.addLayout(self._build_toolbar())
        # Narrow window: the chat is below the notes, out of sight - a link under the toolbar takes the reader to it.
        self._ask_row = QWidget(self)
        arow = QHBoxLayout(self._ask_row)
        arow.setContentsMargins(32, 0, 32, 10)
        self.ask_link = Button("Ask about this meeting", "link", "s", icon="chev_d", parent=self._ask_row)
        self.ask_link.setIcon(icons.icon("chev_d", 14, "blue-tx", sw=2))
        self.ask_link.setIconSize(QSize(14, 14))
        self.ask_link.setAccessibleName("Go to the questions about this meeting")
        self.ask_link.clicked.connect(self.show_chat)
        arow.addWidget(self.ask_link, 0, Qt.AlignLeft)
        arow.addStretch(1)
        self._ask_row.hide()
        root.addWidget(self._ask_row)
        # The notes and the column beside them sit in one box that stops growing at ARTICLE_MAX_W + CHAT_MAX_W: on a
        # big screen the two cards stay together on the title's left edge (the room left over is on the right), not
        # spread out with a gap between them.
        outer = QHBoxLayout()
        outer.setContentsMargins(32, 0, 32, 28)
        outer.setSpacing(0)
        self._cols = QWidget(self)
        body = QHBoxLayout(self._cols)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(24)
        self._body = body
        self._narrow = False            # the side column sits below the notes (see resizeEvent)
        self._copy_short = False        # Copy says just "Copy" while a long flash needs the room (_room_for_flash)
        self.article = white_card(16, "card", self)
        self.article.setAccessibleName("Meeting notes")
        self.article.setMinimumWidth(380)
        self.article.setMaximumWidth(ARTICLE_MAX_W)
        self.article.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        al = QVBoxLayout(self.article)
        al.setContentsMargins(1, 1, 1, 1)
        al.setSpacing(0)
        self.stack = QStackedWidget(self.article)
        al.addWidget(self.stack)
        self.notes_scroll = QScrollArea(self.stack)
        self.notes_scroll.setProperty("gusan", "scroll")
        self.notes_scroll.setWidgetResizable(True)
        self.notes_scroll.setFrameShape(QFrame.NoFrame)
        self.notes_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.notes_scroll.viewport().setAutoFillBackground(False)
        self.doc = NotesDoc()
        self.doc.task_toggled.connect(self._on_task)
        self.doc.edit_requested.connect(self.begin_edit)
        self.notes_edit = NotesEditor()
        self.doc.set_editor(self.notes_edit)
        self.notes_edit.textChanged.connect(self._on_ai_edit)
        self.notes_edit.finished.connect(self.end_edit)
        self.notes_edit.left.connect(self._edit_left)
        self.notes_edit.cursorPositionChanged.connect(self._keep_cursor_in_view)
        self.notes_scroll.setWidget(self.doc)
        self.stack.addWidget(self.notes_scroll)
        # "Editing · saved": a quiet line in the card's top right corner while the notes are edited (over the card,
        # so nothing under it moves)
        self.edit_hint = tlabel("Editing", 12, 400, "muted", parent=self.article)
        self.edit_hint.setProperty("gusan", "editHint")
        self.edit_hint.setTextFormat(Qt.PlainText)
        self.edit_hint.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.edit_hint.hide()
        self.article.installEventFilter(self)
        self.transcript = QTextBrowser(self.stack)
        self.transcript.setProperty("gusan", "bare")
        self.transcript.setAccessibleName("Transcript")
        self.transcript.setFont(theme.font(14.5))
        self.transcript.setOpenExternalLinks(False)
        self.transcript.setViewportMargins(32, 24, 24, 24)
        self.stack.addWidget(self.transcript)
        self.my_notes = QPlainTextEdit(self.stack)
        self.my_notes.setProperty("gusan", "bare")
        self.my_notes.setAccessibleName("My notes")
        self.my_notes.setFont(theme.font(14.5))
        self.my_notes.setPlaceholderText("Nothing written during this meeting.")
        self.my_notes.setViewportMargins(32, 24, 24, 24)
        self.my_notes.setTabChangesFocus(True)
        self.my_notes.textChanged.connect(self._on_my_notes)
        self._loading = False
        self.stack.addWidget(self.my_notes)
        body.addWidget(self.article, 1)

        side = QVBoxLayout()
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(16)
        from ui.pages import meeting_chat_ui            # (it imports this module: loaded here, not at the top)
        self.chat = meeting_chat_ui.ChatCard(self)      # "Ask about this meeting" fills the room above People
        side.addWidget(self.chat, 1)
        self.people_card = Card(self, pad=(18, 16), gap=12)
        self.people_card.setAccessibleName("People")
        self.people_card.add(label("People", "h3", self.people_card))
        self._people = QVBoxLayout()
        self._people.setSpacing(10)
        self.people_card.add(self._people)
        side.addWidget(self.people_card)
        self.audio_card = self._build_audio_card()
        side.addWidget(self.audio_card)
        sidew = QWidget(self)
        sidew.setLayout(side)
        sidew.setMinimumWidth(CHAT_MIN_W)
        sidew.setMaximumWidth(CHAT_MAX_W)
        self._side = sidew
        body.addWidget(sidew, 0)
        self._cols.setMaximumWidth(ARTICLE_MAX_W + 24 + CHAT_MAX_W)
        outer.addWidget(self._cols, 1000)
        outer.addStretch(1)
        self._outer = outer
        root.addLayout(outer, 1)
        meeting_speakers_ui.install(self)          # ⋯ › Identify speakers, and its line in the Transcript tab

    # ── the two columns ──
    def resizeEvent(self, e):                                       # noqa: N802 (Qt name)
        super().resizeEvent(e)
        self._fit_columns()

    def _fit_columns(self, force=False):
        """Wide: the notes, and the chat with People and the recording beside them. Narrow (the 960 px window
        and below): the notes on top and the column below them - and the toolbar's two longest buttons shorten,
        so it fits the viewport (it needs 849 px wide)."""
        w = self.width()
        narrow = w < NARROW_W or (self._narrow and w < WIDE_W)
        if narrow == self._narrow and not force:
            return
        self._narrow = narrow
        self._body.setDirection(QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight)
        self._ask_row.setVisible(narrow)
        self._outer.setStretch(1, 0 if narrow else 1)      # (narrow: the column takes every pixel)
        self._cols.setMaximumWidth(16777215 if narrow else ARTICLE_MAX_W + 24 + CHAT_MAX_W)
        self.article.setMaximumWidth(16777215 if narrow else ARTICLE_MAX_W)
        self.article.setMinimumHeight(460 if narrow else 0)
        self._side.setMaximumWidth(16777215 if narrow else CHAT_MAX_W)
        self._side.setMinimumWidth(0 if narrow else CHAT_MIN_W)
        if narrow:
            self.chat.setFixedHeight(CHAT_H_NARROW)
        else:
            self.chat.setMinimumHeight(CHAT_H)
            self.chat.setMaximumHeight(16777215)
        self._bar.setSpacing(4 if narrow else 8)           # (the narrowest window: every pixel of the toolbar counts)
        self._sync_copy()
        self.continue_btn.setText("Continue" if narrow else "Continue recording")

    COPY_LABELS = ("Copy AI notes", "Copy transcript", "Copy my notes")     # the toolbar's Copy, by the tab shown

    def _shown_tab(self):
        stack = getattr(self, "stack", None)
        i = stack.currentIndex() if stack is not None else 0
        return i if 0 <= i < len(self.COPY_LABELS) else 0

    def _copy_label(self):
        return "Copy" if (self._narrow or self._copy_short) else self.COPY_LABELS[self._shown_tab()]

    def _sync_copy(self, keep_copied=True):
        """The toolbar's Copy copies what the tab shows - the notes, the transcript or my notes - and says so; it is
        off while that tab has nothing to copy. ("Copied" stays up for its moment, but not on another tab.)"""
        i = self._shown_tab()
        if not (keep_copied and self._flash.isActive() and self.copy_btn.text() == "Copied"):
            self.copy_btn.setText(self._copy_label())
        self.copy_btn.setAccessibleName(self.COPY_LABELS[i])
        self.copy_btn.setToolTip(self.COPY_LABELS[i] if (self._narrow or self._copy_short) else "")
        d = self.data or {}
        if i == 1:
            has = bool((d.get("transcript") or "").strip())
        elif i == 2:
            has = bool(self.my_notes.toPlainText().strip())
        else:
            has = bool(getattr(self, "_has_notes", False))
        self.copy_btn.setEnabled(has)

    def show_chat(self):
        """Scroll the page to the questions about this meeting and put the cursor in the box (the narrow layout,
        where the chat sits below the notes)."""
        w = self.parentWidget()
        while w is not None and not isinstance(w, QScrollArea):
            w = w.parentWidget()
        if w is not None:
            w.ensureWidgetVisible(self.chat, 0, 16)
        self.chat.focus_input()

    # ── building ──
    def _build_header(self):
        w = QWidget(self)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(32, 24, 32, 20)
        lay.setSpacing(6)
        self.back_link = Button("Meetings", "link", "s", icon="chev_l", parent=w)
        self.back_link.setFont(theme.font(13, 600))
        self.back_link.setIcon(icons.icon("chev_l", 14, "blue-tx", sw=2))
        self.back_link.setIconSize(QSize(14, 14))
        self.back_link.setFixedHeight(20)
        self.back_link.setAccessibleName("Back to Meetings")
        self.back_link.clicked.connect(lambda: self.page.show_list())
        # The note at the end of this row (how a speaker pass ended) has room to spare there whatever the
        # window's width: the toolbar below is as wide as its buttons and a line beside them would push the
        # page wider than a window of 1200 pixels or less.
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(12)
        top.addWidget(self.back_link, 0, Qt.AlignLeft)
        top.addStretch(1)
        self.note_label = tlabel("", 12.5, 600, "ok")
        self.note_label.setTextFormat(Qt.PlainText)
        self.note_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.note_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.note_label.setMinimumWidth(0)
        self.note_label.hide()
        top.addWidget(self.note_label, 1000, Qt.AlignVCenter)
        lay.addLayout(top)
        # A long name (a calendar invite's) shows its beginning and ends in "…" - the whole name in the tooltip -
        # instead of widening the page past the window (the toolbar's right end went with it).
        self.title_label = EditableTitle("", "title", w)    # (plain text: a calendar invite's title is never markup)
        self.title_label.setFixedHeight(34)
        self.title_label.clicked.connect(self.begin_title_edit)
        lay.addWidget(self.title_label)
        # A click on the name edits it right there, in its own font: Enter or leaving the field saves, Esc gives up.
        self.title_edit = TitleField(w)
        self.title_edit.setFont(self.title_label.font())
        self.title_edit.setFixedHeight(34)
        self.title_edit.hide()
        self.title_edit.editingFinished.connect(self._commit_title)
        self.title_edit.cancelled.connect(self._end_title_edit)
        lay.addWidget(self.title_edit)
        self._meta = QHBoxLayout()
        self._meta.setSpacing(8)
        lay.addLayout(self._meta)
        w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        return w

    def _build_toolbar(self):
        bar = QHBoxLayout()
        bar.setContentsMargins(32, 0, 32, 16)
        bar.setSpacing(8)
        self._bar = bar
        self.tabs = Segmented(["AI notes", "Transcript", "My notes"], 0, "Meeting view", parent=self)
        self.tabs.changed.connect(self.stack_index)
        bar.addWidget(self.tabs, 0, Qt.AlignVCenter)
        # The conversation in the caption language (meeting_translation.py): Original | that language, on the
        # Transcript of a meeting recorded with captions in another language.
        self.tr_switch = Segmented(["Original", "Translated"], 0, "Transcript language", size="s", parent=self)
        self.tr_switch.changed.connect(self._on_tr_switch)
        self.tr_switch.hide()
        bar.addWidget(self.tr_switch, 0, Qt.AlignVCenter)
        bar.addStretch(1)
        # One line when it fits. A long sentence (the Notion errors) wraps into the room the
        # buttons leave, right-aligned against Copy: it is never cut off and never pushes
        # Export and the ⋯ out of the window. (The stretch is the label's, not the spacer's.)
        self.flash_label = tlabel("", 12.5, 600, "ok", wrap=True)
        self.flash_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.flash_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.flash_label.setMinimumWidth(FLASH_MIN_W)
        self.flash_label.hide()
        bar.addWidget(self.flash_label, 1000, Qt.AlignVCenter)
        self.copy_btn = Button("Copy AI notes", "primary", "m", icon="copy", parent=self)
        self.copy_btn.clicked.connect(self.copy_shown)
        bar.addWidget(self.copy_btn)
        chev = QLabel(self)
        chev.setPixmap(icons.pixmap("chev_d", 15, "muted"))
        self.export_btn = Button("Export", "secondary", "m", icon="export", parent=self, trail=chev)
        self.export_btn.setAccessibleName("Export")
        self.export_menu = make_menu(self)
        for key, ic, text, hint in (("word", "file", "Word", ".docx"), ("markdown", "text", "Markdown", ".md"),
                                    ("notion", "notion", "Notion", ""), ("audio", "volume", "Audio", ".mp3")):
            act = self.export_menu.addAction(icons.icon(ic, 16, "muted"), text + ("\t" + hint if hint else ""))
            act.setData(key)
        self.export_menu.triggered.connect(lambda a: self.export(a.data()))
        self.export_menu.aboutToHide.connect(lambda: theme.set_prop(self.export_btn, "open", False))
        self.export_btn.clicked.connect(self._show_export)
        bar.addWidget(self.export_btn)
        self.continue_btn = Button("Continue recording", "secondary", "m", parent=self, trail=ProTag("s"))
        self.continue_btn.setIcon(dot_icon("red", 8))
        self.continue_btn.setIconSize(QSize(8, 8))
        self.continue_btn.setAccessibleName("Continue recording, Pro feature")
        self.continue_btn.clicked.connect(self.continue_recording)
        bar.addWidget(self.continue_btn)
        self.more_btn = IconButton("more", "More", size=36, parent=self, framed=True)
        self.more_menu = make_menu(self)
        self.act_rewrite = self.more_menu.addAction(icons.icon("refresh", 16, "muted"), "Rewrite notes")
        self.act_rename = self.more_menu.addAction(icons.icon("pen", 16, "muted"), "Rename")
        self.act_folder = self.more_menu.addAction(icons.icon("file", 16, "muted"), "Show in folder")
        self.more_menu.addSeparator()
        self.act_delete = self.more_menu.addAction(icons.icon("trash", 16, "red-tx"), "Delete")
        self.act_rewrite.triggered.connect(self.rewrite_notes)
        self.act_rename.triggered.connect(self.rename)
        self.act_folder.triggered.connect(self.show_in_folder)
        self.act_delete.triggered.connect(self.delete)
        self.more_btn.clicked.connect(lambda: self.more_menu.popup(
            self.more_btn.mapToGlobal(self.more_btn.rect().bottomRight()) - _menu_offset(self.more_menu)))
        bar.addWidget(self.more_btn)
        return bar

    def _build_audio_card(self):
        card = Card(self, pad=(18, 16), gap=6)
        card.setAccessibleName("Recording")
        # Plays inside the app (ui/components/audio_player.py): play / pause,
        # seek on the waveform, the parts of a continued meeting one after another.
        self.audio_player = AudioPlayer(card)
        self.audio_player.failed.connect(lambda _text: self.flash("Couldn't play the recording.", "red"))
        card.add(self.audio_player)
        self.play_btn = self.audio_player.play_btn
        self.audio_start = self.audio_player.time_label
        self.audio_len = self.audio_player.total_label
        return card

    # ── loading ──
    def load(self, folder, item=None, keep_view=False):
        """Show the meeting in ``folder`` (read on a worker thread). My notes
        typed a moment ago are saved first, on the same worker, so a reload
        or another meeting never loses them. ``keep_view``: the same meeting read
        again while someone is looking at it (its speaker names arrived) - the tab
        and the scroll position stay where they are."""
        pending = self._take_pending_notes()
        same = str(folder) == self.folder
        # The AI notes being edited: what was typed is written first, on the same worker, before the meeting is read
        # again. Read again while it is open (its speaker names arrived) the editing goes on; anything else ends it.
        pending_ai = self._take_pending_ai()
        if self._editing and not (same and keep_view):
            self._stop_edit(rerender=False)
        if self._title_editing and not same:
            self._commit_title()
        inflight = self._ai_inflight
        if not same:
            self.audio_player.stop(release=True)     # another meeting: let go of this recording
            try:
                self.chat.unbind()                   # ... and of its chat (a running answer ends in its own folder)
            except Exception:
                logger.warning("The meeting chat could not be let go", exc_info=True)
            self._note.stop()
            self.note_label.hide()                   # (and what was said about the last one)
        # (only when what is on screen IS this meeting: a meeting still being opened has nothing
        # to keep, and the previous one's scroll position is not its own)
        shown = str((self.data or {}).get("folder") or "") == str(folder)
        self.folder = str(folder)
        self._keep_view = self._view_state() if (keep_view and same and shown) else None
        if self._keep_view is None:
            self.tabs.set_index(0)
            self.stack.setCurrentIndex(0)
        if item:
            self.title_label.setText(meeting_titles.display_title(item, me=self.page.me()))
        self._load_token += 1
        token = self._load_token
        folder = self.folder

        def work():
            if pending is not None:
                import meeting_store
                try:
                    meeting_store.save_my_notes(*pending)
                except Exception:
                    logger.warning("Saving My notes failed", exc_info=True)
            if pending_ai is not None:
                try:
                    pending_ai()
                except Exception:
                    logger.warning("Saving the edited notes failed", exc_info=True)
            if inflight is not None:
                inflight.wait(3.0)                  # (an edit saved a moment ago on another worker lands first)
            return read_meeting(folder)
        self._bg.run(work, lambda res, err, t=token: self._apply(t, res, err))

    def _take_pending_notes(self):
        """(folder, text) of a My notes save still waiting on its timer, or None."""
        if not self._notes_save.isActive() or not self.folder:
            return None
        self._notes_save.stop()
        return self.folder, self.my_notes.toPlainText()

    def reload(self, keep_view=False):
        if self.folder:
            self.load(self.folder, keep_view=keep_view)

    def _view_state(self):
        """Where the reader is: the tab and the two scroll positions."""
        try:
            return (self.stack.currentIndex(), self.notes_scroll.verticalScrollBar().value(),
                    self.transcript.verticalScrollBar().value())
        except Exception:
            return None

    def _restore_view(self, state):
        """Put the tab and the scroll positions back after a render (the text was set
        again, which jumps to the top); the scroll bars grow with the next layout pass."""
        if not state:
            return
        index, notes_y, transcript_y = state
        if self.stack.currentIndex() != index:
            self.stack_index(index)

        def put():
            try:
                self.notes_scroll.verticalScrollBar().setValue(notes_y)
                self.transcript.verticalScrollBar().setValue(transcript_y)
            except RuntimeError:
                pass                              # the window went away meanwhile
        put()
        QTimer.singleShot(0, put)

    def _on_theme(self):
        """The look changed: the notes and the transcript carry their colours in rich text - drawn again, the
        reader keeps the place."""
        if self.data.get("folder"):
            self.render_keeping_view()
        if self._editing:
            self.notes_edit.restyle()               # (the notes being edited carry their colours too)

    def render_keeping_view(self):
        """render() for a change that is not a new meeting (a banner came or went):
        whoever is reading keeps the place."""
        state = self._view_state()
        self.render()
        self._restore_view(state)

    def _apply(self, token, res, err):
        if token != self._load_token:
            return
        if err is not None or not res:
            self.data = {"folder": self.folder, "title": "Meeting", "notes": "", "transcript": "",
                         "my_notes": "", "meta": {}, "parts": []}
        else:
            self.data = res
        keep, self._keep_view = self._keep_view, None
        self.render()
        self._restore_view(keep)
        meta = self.data.get("meta") or {}
        if self.data.get("notes", "").strip() and meta.get("seen") is False:
            folder = self.folder

            def mark():
                import meeting_store
                return meeting_store.mark_seen(folder)
            self._bg.run(mark, lambda _r, _e: self.page.list_changed())

    def render(self):
        d = self.data
        meta = d.get("meta") or {}
        # the list's name for it ("Meeting with Anna" while it still has the app's "Meeting · Tue 14:30")
        title = meeting_titles.display_title({"title": d.get("title"), "attendees_list": d.get("people") or [],
                                              "source": meta.get("source")}, me=self.page.me())
        d["display_title"] = title                     # (the delete question says the same)
        self.title_label.setText(title)
        self.title_label.setAccessibleName(title)
        clear_layout(self._meta)
        people = d.get("people") or []
        parts = []
        when = fmt_when(d.get("started"), with_time=False)
        if when:
            parts.append(label(when, "muted"))
        if d.get("duration_sec"):
            parts.append(label(fmt_duration(d.get("duration_sec")), "muted"))
        if people:
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(8)
            h.addWidget(Faces(people, 22, me=self.page.me()), 0, Qt.AlignVCenter)
            names = label(", ".join(people), "muted")
            names.setTextFormat(Qt.PlainText)           # guest names come from an invite
            h.addWidget(names)
            parts.append(w)
        lang = lang_name(meta.get("language"))
        if lang:
            parts.append(label(lang, "muted"))
        notion_url = str(meta.get("notion_url") or "")
        if notion_url.startswith("https://"):
            link = Button("In Notion", "link", "s")
            link.setFont(theme.font(13.5, 600))
            link.setAccessibleName("Open this meeting in Notion")
            link.clicked.connect(lambda _=False, u=notion_url: QDesktopServices.openUrl(QUrl(u)))
            parts.append(link)
        for i, wdg in enumerate(parts):
            if isinstance(wdg, QLabel):
                wdg.setFont(theme.font(13.5))
            if i:
                self._meta.addWidget(tlabel("·", 13.5, 400, "faint"))
            self._meta.addWidget(wdg, 0, Qt.AlignVCenter)
        self._meta.addStretch(1)

        notes = d.get("notes") or ""
        if notes.strip() and not parse_notes(notes, sections=True):
            notes = ""              # nothing but empty sections ("None."): shown like no notes, the transcript is still here
        busy = self.page.is_active_folder(self.folder)
        # The AI notes can be edited when there are some and nothing is writing them. Being edited while they are
        # being written again (or are gone): what was typed is saved first, then the page shows what comes.
        editable = bool(notes.strip()) and not busy and self._is_folder(d.get("folder") or "")
        if self._editing and not (editable and self._is_folder(self._edit_folder)):
            self._stop_edit(rerender=False)
        banner = None
        has_transcript = bool((d.get("transcript") or "").strip())
        if busy:
            banner = meeting_speakers_ui.busy_banner(self)      # Writing notes… / Identifying speakers…
        elif meta.get("notes_pending") and has_transcript:
            # Gusan quit (or Windows logged off) mid-meeting: the next launch
            # writes them; until then one click does.
            banner = self._banner(
                "Notes not written yet." if not notes.strip() else "Notes not updated yet.",
                "Gusan closed before it could write them. The recording and transcript are saved.",
                "blue", "Write notes", self.rewrite_notes)
        elif not notes.strip():
            err = (meta.get("notes_error") or "").strip()
            if err and has_transcript:
                # A real failure (meta notes_error): amber, and try again.
                banner = self._banner("Notes couldn't be written.", err, "amber", "Write notes again",
                                      self.rewrite_notes)
            elif err:
                banner = self._banner("Nothing to show yet.", err, "amber")
            elif has_transcript:
                # D11: no notes and no error (e.g. Gusan quit while it was
                # transcribing): a calm line, nothing went wrong.
                banner = self._banner("No notes yet", "", "neutral", "Write notes", self.rewrite_notes)
            else:
                banner = self._banner("Nothing to show yet.", "This meeting has only its recording.", "neutral")
        if banner is None:
            # The notes are out; the people on the call are being told apart in the background.
            banner = meeting_speakers_ui.working_banner(self)
        notices = [n for n in (meta.get("notices") or []) if isinstance(n, str) and n.strip()]
        self.doc.me = self.page.me()
        blocks = None
        if not notes.strip() and has_transcript:
            # No notes: the saved transcript is still worth reading right here,
            # in readable paragraphs (D10).
            text2 = theme.qss_color("text2")
            labels, shown = self.speaker_view()
            blocks = [("head", "Transcript")] + [("html", transcript_row_html(row, text2, shown))
                                                 for row in transcript_rows(d["transcript"], labels)[:400]]
        self.doc.render(notes, banner=banner, notices=notices, blocks=blocks,
                        written_by=written_by_row(meta.get("notes_engine_label")) if notes.strip() else None,
                        editable=editable and blocks is None, editing=self._editing)
        for task in self.doc.tasks:
            task.box.setEnabled(not busy)       # the notes are being rewritten: nothing to tick yet
        self.sync_translation()                     # (draws the transcript: as spoken, or in the caption language)
        mine = d.get("my_notes") or ""
        if self.my_notes.toPlainText() != mine:      # never jump the caret of someone typing
            self._loading = True
            try:
                self.my_notes.setPlainText(mine)
            finally:
                self._loading = False
        self._render_people(people)
        audio = d.get("parts") or []
        self.audio_card.setVisible(bool(audio))
        self.audio_player.set_parts(audio, d.get("duration_sec") or 0)     # the same parts: keeps playing
        self._has_notes = bool(notes.strip())
        self._sync_copy()
        self.sync_actions()
        try:
            self.chat.bind(self.folder, d, busy, self._transcript_final(busy))
        except Exception:                                  # the page must finish drawing whatever the chat's gate says
            logger.warning("The meeting chat could not be set up", exc_info=True)
        meeting_speakers_ui.after_render(self)

    def _transcript_final(self, busy):
        """False while a Stop still has to write this meeting's final transcript.txt (the plain one that lands
        earlier has no speaker labels): the chat waits for it."""
        if not busy:
            return True
        s = self.page.session()
        fn = getattr(s, "transcript_final", None)
        if not callable(fn):
            return True
        try:
            return bool(fn(self.folder))
        except Exception:
            return True

    def _render_people(self, people):
        """The People card: the meeting's speakers - the voices its transcript tells apart, with how much each spoke and
        a rename (meeting_people_ui) - then everybody the meeting has, the user's own row ("You") last when the people
        do not already hold them (and the speakers do not show them). A name read off the call's screen (meta
        ``attendees_screen``) has a quiet remove control."""
        clear_layout(self._people)
        me = self.page.me()
        shown = meeting_people_ui.add_speakers(self, self._people)        # (the speakers, when there are any)
        rows = [p for p in people if str(p).strip() and not meeting_people_ui.is_a_speaker(p, shown)]
        if me and not shown.get("you") and not any(p.split()[0].lower() == me.lower() for p in rows):
            rows.append(me)
        from people_from_screen import first_key
        screen = {first_key(n) for n in ((self.data or {}).get("screen_people") or [])}
        if rows and shown.get("any"):                    # both parts: each says what it is (one alone needs no word)
            self._people.insertWidget(0, meeting_people_ui.section_title(meeting_people_ui.SECTION_SPEAKERS,
                                                                         self.people_card))
            self._people.addWidget(meeting_people_ui.section_title(meeting_people_ui.SECTION_ATTENDEES,
                                                                   self.people_card))
        for name in rows:
            row = PersonRow(name, me=me, removable=first_key(name) in screen, parent=self.people_card)
            row.remove_requested.connect(self._remove_person)
            self._people.addWidget(row)
        self.people_card.setVisible(bool(rows) or bool(shown.get("any")))

    def _remove_person(self, name):
        """The x on a person read off the screen: it leaves the meeting's people for good - the notes written again
        and a continued meeting do not bring it back. The page reads the meeting again to show it."""
        folder = self.folder
        if not folder or not str(name).strip():
            return
        session = self.page.session()
        forget = getattr(session, "forget_person", None)
        try:
            if callable(forget):
                done = forget(name, folder)
            else:
                import meeting_store
                done = meeting_store.forget_person(folder, name) is not None
        except Exception:
            logger.warning("Could not take a person off the People card", exc_info=True)
            return
        if done:
            self.reload(keep_view=True)

    def _banner(self, title, text, tone="amber", button=None, slot=None, progress=None):
        """A calm banner at the top of the notes. ``progress``: None = no bar, -1 = a bar that just moves
        (not known how long), 0..1 = a bar filled that far. The frame keeps its ``title_label``,
        ``text_label`` (None without text), ``bar`` (None without progress) and ``button`` (when it has
        one), so a banner that is on the page can be updated in place."""
        fr = QFrame()
        fr.setProperty("gusan", "banner")
        fr.setProperty("tone", tone)
        fr.setAccessibleName(title)
        h = QHBoxLayout(fr)
        h.setContentsMargins(14, 12, 14, 12)
        h.setSpacing(12)
        ic = {"amber": ("alert", "amber-tx"), "red": ("alert", "red-tx"), "blue": ("clock", "blue-tx"),
              "neutral": ("text", "muted")}[tone]
        h.addWidget(icon_label(ic[0], 18, ic[1]), 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        # (plain text: a title or a line can come from outside - a notes error - and is never markup)
        fr.title_label = tlabel(title, 13.5, 600, "ink", wrap=True)
        fr.title_label.setTextFormat(Qt.PlainText)
        col.addWidget(fr.title_label)
        fr.text_label = None
        if text:
            fr.text_label = tlabel(text, 12.5, 400, "text2", wrap=True)
            fr.text_label.setTextFormat(Qt.PlainText)
            col.addWidget(fr.text_label)
        fr.bar = None
        if progress is not None:
            fr.bar = QProgressBar(fr)
            fr.bar.setTextVisible(False)
            fr.bar.setFixedHeight(6)
            fr.bar.setAccessibleName("Progress")
            if progress < 0:
                fr.bar.setRange(0, 0)
            else:
                fr.bar.setRange(0, 1000)
                fr.bar.setValue(int(max(0.0, min(1.0, progress)) * 1000))
            col.addSpacing(5)
            col.addWidget(fr.bar)
        h.addLayout(col, 1)
        if button:
            b = Button(button, "secondary", "s", parent=fr)
            b.clicked.connect(slot)
            h.addWidget(b, 0, Qt.AlignVCenter)
            fr.button = b
        self.banner = fr
        return fr

    def sync_actions(self):
        """Pro tags stay; actions follow the session (nothing while it records/writes)."""
        d = self.data or {}
        busy_here = self.page.is_active_folder(self.folder)
        s = self.page.session()
        session_busy = bool(s is not None and getattr(s, "is_busy", False))
        if self._editing and busy_here:
            self._stop_edit()                       # the notes are being written again: what was typed is saved first
        self.continue_btn.setEnabled(not session_busy)
        has_transcript = bool((d.get("transcript") or "").strip())
        self.act_rewrite.setEnabled(has_transcript and not session_busy)
        self.act_delete.setEnabled(not busy_here)
        self.export_btn.setEnabled(bool(self.folder))
        if self.audio_player.is_playing and s is not None and getattr(s, "phase", "") == "recording":
            # A meeting records (from here, the tray, the calendar...): the
            # playback would be captured with the call's sound.
            self.audio_player.pause()

    def stack_index(self, i):
        if i != 0 and self._editing:
            self.end_edit()                         # another tab: the notes being edited are saved and read again
        self.stack.setCurrentIndex(i)
        if self.tabs.index() != i:
            self.tabs.set_index(i)
        self._place_tr_switch()
        self._sync_copy(keep_copied=False)

    # ── the conversation in the caption language ──
    def sync_translation(self):
        """Read this meeting's translation.json (None: it was not recorded with captions in another language) and
        draw the Transcript - as spoken, or in that language when the switch says so."""
        import meeting_translation
        folder = self.folder or ""
        if getattr(self, "_tr_folder", None) != folder:      # another meeting: as spoken again
            self._tr_folder, self._tr_on, self._tr_asked = folder, False, False
            self.tr_switch.set_index(0)
        self._tr = meeting_translation.load(folder) if folder else None
        if self._tr is not None:
            name = meeting_translation.language_name(self._tr["language"])
            button = self.tr_switch.buttons()[1]
            button.setText(name)
            button.setAccessibleName(name)
        elif getattr(self, "_tr_on", False):
            self._tr_on = False
            self.tr_switch.set_index(0)
        self._place_tr_switch()
        self._draw_transcript()
        self._fill_translation()

    def shows_translation(self):
        return bool(getattr(self, "_tr_on", False) and getattr(self, "_tr", None) is not None)

    def _place_tr_switch(self):
        self.tr_switch.setVisible(getattr(self, "_tr", None) is not None and self.stack.currentIndex() == 1)

    def _on_tr_switch(self, idx):
        self._tr_on = bool(idx) and getattr(self, "_tr", None) is not None
        self._draw_transcript()
        self._fill_translation()

    def _draw_transcript(self):
        self.transcript.setHtml(self.transcript_markup(self._tr["lines"] if self.shows_translation() else None))

    def speaker_view(self):
        """(labels, shown) of the meeting shown: its speakers' labels as transcript.txt writes them, and how the page
        writes each ("You" is the user's first name with "(You)")."""
        smap = meeting_people_ui.speaker_map_of(self.data)
        return list(smap.raw_labels), smap.shown(self.page.me())

    def transcript_markup(self, translated=None):
        """The Transcript tab's rich text for the meeting shown (transcript_html with its speakers)."""
        labels, shown = self.speaker_view()
        return transcript_html((self.data or {}).get("transcript") or "", translated, labels, shown)

    def _fill_translation(self):
        """Shown in the caption language with paragraphs still as spoken (the transcript was rewritten with the
        speakers' names since, or the translation is still on its way): ask for the rest, once a meeting opened."""
        if not self.shows_translation() or getattr(self, "_tr_asked", False):
            return
        import meeting_translation
        text = (self.data or {}).get("transcript") or ""
        if all(p in self._tr["lines"] for p in meeting_translation.paragraphs(text, self.speaker_view()[0])):
            return
        self._tr_asked = True
        try:
            s = self.page.session(create=True)
            if s is not None and callable(getattr(s, "translate_meeting", None)):
                s.translate_meeting(self.folder)
        except Exception:
            logger.debug("translation not asked for", exc_info=True)

    # ── actions ──
    def flash(self, text, tone="ok", ms=None):
        """A short line by the toolbar; ``ms`` keeps a long one (an error to read) up longer."""
        self.flash_label.setText(text)
        set_tone(self.flash_label, tone)
        self.flash_label.show()
        self._flash.start(ms or FLASH_MS)
        self._room_for_flash()

    def _room_for_flash(self):
        """A long sentence (a Notion error) beside the whole "Copy AI notes" would need a third line: Copy says just "Copy"
        while it is up (its tooltip still says what it copies), so the toolbar row never grows."""
        if self._copy_short or self._narrow or not self.isVisible():
            return
        lb = self.flash_label
        try:
            self.layout().activate()
            if lb.heightForWidth(lb.width()) > self.copy_btn.height():
                self._copy_short = True
                self._sync_copy()
        except RuntimeError:
            pass

    def note(self, text, tone="ok", ms=None):
        """A short line at the top right of the page (plain text, one line, never wider than the room it
        has): how a speaker pass ended. Hidden again after ``ms`` and when another meeting opens."""
        self.note_label.setText(text)
        self.note_label.setToolTip(text)
        set_tone(self.note_label, tone)
        self.note_label.show()
        self._note.start(ms or NOTE_MS)

    def _end_note(self):
        self.note_label.hide()
        self.note_label.setText("")

    def _end_flash(self):
        self.flash_label.hide()
        self._copy_short = False
        self.copy_btn.setText(self._copy_label())
        self.copy_btn.setToolTip(self.COPY_LABELS[self._shown_tab()] if self._narrow else "")
        self._flash.setInterval(FLASH_MS)       # the next "Copied" is short again

    def copy_notes(self):
        # D9: HTML (Word, Outlook, Gmail, Docs, Notion, Slack, Teams get real
        # headings, lists and bold) + nice plain text ("☐ Fix drift (David · by Wed)").
        self._flush_ai()                            # (the notes as they are being edited)
        notes = (self.data.get("notes") or "").strip()
        if not notes:
            return
        ok = bool(rich_clipboard.copy_rich(rich_text.clean_notes(notes)))
        self._copied(ok, "notes", "Couldn't copy the notes.")

    def copy_transcript(self):
        """The Transcript tab's Copy: what the tab shows (as spoken, or in the caption language when the switch says
        so), the speakers' names bold where the paste takes formatting."""
        labels, shown = self.speaker_view()
        translated = self._tr["lines"] if self.shows_translation() else None
        plain, html = transcript_clip((self.data or {}).get("transcript") or "", translated, labels, shown)
        if not plain:
            return
        self._copied(bool(rich_clipboard.set_rich(plain, html)), "transcript", "Couldn't copy the transcript.")

    def copy_my_notes(self):
        text = self.my_notes.toPlainText().strip()
        if not text:
            return
        html = "".join("<p>%s</p>" % html_mod.escape(p).replace("\n", "<br>") for p in text.split("\n\n"))
        self._copied(bool(rich_clipboard.set_rich(text, html)), "my_notes", "Couldn't copy your notes.")

    def copy_shown(self):
        """The toolbar's Copy: the tab shown's text."""
        (self.copy_notes, self.copy_transcript, self.copy_my_notes)[self._shown_tab()]()

    def _copied(self, ok, what, failed):
        if ok:
            self.copy_btn.setText("Copied")
            self._flash.start(FLASH_MS)
        else:
            self.flash(failed, "red")
        self.page.track("meeting_exported", {"target": "clipboard", "ok": ok, "what": what})

    def _show_export(self):
        theme.set_prop(self.export_btn, "open", True)
        self.export_menu.popup(self.export_btn.mapToGlobal(self.export_btn.rect().bottomLeft()))

    def export(self, kind):
        if kind != "notion":
            self._flush_ai()                        # (the notes as they are being edited; Notion saves them itself)
        d = self.data or {}
        if not self.folder:
            return
        title = d.get("title") or "Meeting"
        from docx_export import safe_filename
        # The Save dialog is a window of its own that a screen share can see: while this window is hidden from the
        # share (after a Live Assistant Stop) it is not offered the meeting's name.
        hidden = bool(getattr(self.window(), "hidden_from_share", False))
        stem = safe_filename("" if hidden else title, "Meeting notes")
        docs = os.path.join(os.path.expanduser("~"), "Documents")
        base = docs if os.path.isdir(docs) else os.path.expanduser("~")
        if kind == "word":
            path, _ = QFileDialog.getSaveFileName(self, "Save as Word", os.path.join(base, stem + ".docx"),
                                                  "Word document (*.docx)")
            if not path:
                return
            if not path.lower().endswith(".docx"):
                path += ".docx"
            paras = word_paragraphs(d.get("notes") or "", d.get("transcript") or "", self.speaker_view()[0])
            meta_line = self._meta_line()

            def work():
                import docx_export
                return docx_export.save_docx(path, title, paras, meta_line=meta_line, include_timestamps=False)
            self._bg.run(work, lambda r, e: self._exported("word", path, e))
        elif kind == "markdown":
            path, _ = QFileDialog.getSaveFileName(self, "Save as Markdown", os.path.join(base, stem + ".md"),
                                                  "Markdown (*.md)")
            if not path:
                return
            if not path.lower().endswith(".md"):
                path += ".md"
            text = "# %s\n\n%s\n\n%s\n" % (title, self._meta_line(), rich_text.clean_notes(d.get("notes") or "").strip())

            def work():
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                return path
            self._bg.run(work, lambda r, e: self._exported("markdown", path, e))
        elif kind == "notion":
            self.send_to_notion()
        elif kind == "audio":
            parts = list(d.get("parts") or [])
            if not parts:
                self.flash("No recording saved for this meeting.", "amber")
                return
            path, chosen = QFileDialog.getSaveFileName(self, "Save recording", os.path.join(base, stem + ".mp3"),
                                                       "MP3 audio (*.mp3);;WAV audio (*.wav)")
            if not path:
                return
            if "wav" in (chosen or "").lower() and not path.lower().endswith(".wav"):
                path += ".wav"
            elif not path.lower().endswith((".mp3", ".wav")):
                path += ".mp3"

            def work():
                import audio_export
                return audio_export.export_recording(parts, path)
            # export_recording returns None when nothing was written: not "Saved".
            self._bg.run(work, lambda r, e: self._exported("audio", path, e or (None if r else OSError(path))))

    def _meta_line(self):
        d = self.data or {}
        bits = [fmt_when(d.get("started")), fmt_duration(d.get("duration_sec")) if d.get("duration_sec") else "",
                ", ".join(d.get("people") or [])]
        return " · ".join(b for b in bits if b)

    def _exported(self, target, path, err):
        self.page.track("meeting_exported", {"target": target, "ok": err is None})
        if err is not None:
            self.flash("Couldn't save the file.", "red")
        else:
            self.flash("Saved " + os.path.basename(path))

    def send_to_notion(self):
        d = self.data or {}
        if not ((d.get("notes") or "").strip() or (d.get("transcript") or "").strip()):
            self.flash("Nothing to send yet.", "amber")
            return
        import notion_export
        cfg = getattr(self.app, "cfg", None) or {}
        if not notion_export.is_connected(cfg) or cfg.get("notion_reconnect"):
            # Connect first; the sheet ends in "Send this meeting" and the same click goes on.
            if not self.page.connect_notion(then=NOTION_THEN):
                return
            cfg = getattr(self.app, "cfg", None) or {}
        if cfg.get("privacy_mode") and not mini_prompt.ask(
                self, privacy_prompt.TITLE, "Send this meeting to Notion anyway?", "Send", "Not now",
                icon="incognito"):
            return
        folder, mode = self.folder, notion_export.connection_mode(cfg) or "own"
        self.flash("Sending to Notion…", "muted")
        pending_ai = self._take_pending_ai()        # the notes being edited: on disk before they are read for Notion
        inflight = self._ai_inflight

        def work():
            if pending_ai is not None:
                pending_ai()
            if inflight is not None:
                inflight.wait(3.0)                  # (an edit saved a moment ago on another worker)
            import notion_sync
            # persist runs on this worker: the signal hops to the GUI thread
            return notion_sync.send_meeting(folder, dict(cfg), auto=False, persist=self._notion_settings.emit)

        def done(res, err):
            res = res or {}
            ok = err is None and bool(res.get("ok"))
            props = {"target": "notion", "ok": ok, "auto": False, "mode": mode}
            code = str(res.get("code") or "other")
            if not ok:
                props["reason"] = code if code in NOTION_REASONS else "other"
            self.page.track("meeting_exported", props)
            if ok:
                self.flash("Sent to Notion")
                url = str(res.get("url") or "")
                if url.startswith("https://"):
                    QDesktopServices.openUrl(QUrl(url))
                if self.folder == folder:
                    self.reload()               # the meta row gets its "In Notion" link
            elif code == "busy":
                self.flash("Already sending this meeting.", "muted")
            else:
                self.flash(res.get("sentence") or "Couldn't send to Notion.", "red", FLASH_ERROR_MS)
        self._bg.run(work, done)

    def _save_notion_settings(self, updates):
        """A Notion send changed the connection (a fresh token, "connect again")."""
        self.page.set_settings(dict(updates))

    def continue_recording(self):
        if not self.folder:
            return
        if not self.page.ensure_consent():
            return
        s = self.page.session(create=True)
        if s is None:
            self.flash("The recorder isn't ready yet.", "red")
            return
        self.audio_player.pause()          # never record the playback into the next part
        try:
            ok, _code, msg = s.continue_meeting(self.folder)
        except Exception as e:
            ok, msg = False, str(e)
        if ok:
            self.page.show_live()
        else:
            self.flash(msg or "Couldn't continue this meeting.", "red")

    def rewrite_notes(self):
        if not self.folder:
            return
        if self._editing:
            self.end_edit()                         # what was typed is saved first
        if self.notes_edited() and not mini_prompt.confirm(
                self, "Replace your edits?", "New notes replace the changes you made to these.", "Rewrite", "Cancel"):
            return
        s = self.page.session(create=True)
        if s is None:
            self.flash("Notes can't be written right now.", "red")
            return
        try:
            ok = s.retry_notes(None, folder=self.folder)
        except Exception:
            logger.warning("Rewrite notes failed", exc_info=True)
            ok = False
        if ok:
            self.render()
        else:
            self.flash("Notes can't be rewritten right now.", "amber")

    def rename(self):
        if not self.folder:
            return
        current = (self.data or {}).get("title") or ""
        text = mini_prompt.ask_text(self, "Rename meeting", "Name", text=current, ok_label="Save")
        if text is None:
            return
        self.apply_rename(text)

    def apply_rename(self, text, folder=None):
        """Save ``text`` as the meeting's name (``folder``: the meeting it was typed for; the one shown by default)."""
        folder = folder or self.folder
        if not folder:
            return

        def work():
            import meeting_store
            return meeting_store.set_title(folder, text)

        def done(ok, err):
            if ok and err is None:
                if self._is_folder(folder):
                    self.data["title"] = " ".join(str(text or "").split()) or "Untitled Meeting"
                    self.data["display_title"] = meeting_titles.display_title(
                        {"title": self.data["title"], "attendees_list": self.data.get("people") or [],
                         "source": (self.data.get("meta") or {}).get("source")}, me=self.page.me())
                    self.title_label.setText(self.data["display_title"])
                self.page.list_changed()
            else:
                self.flash("Couldn't rename this meeting.", "red")
                if self._is_folder(folder) and not self._title_editing:
                    self.title_label.setText((self.data or {}).get("display_title") or self.title_label.text())
        self._bg.run(work, done)

    # ── the title, edited in place ──
    def begin_title_edit(self, gpos=None):
        """A click on the meeting's name: an edit field in its place, same font, the cursor where the click was."""
        if not self.folder or self._title_editing:
            return
        self._title_editing = True
        self._title_folder = self.folder
        self._title_before = self.title_label.text()
        e = self.title_edit
        e.setText(self._title_before)
        e.setGeometry(self.title_label.geometry())
        self.title_label.hide()
        e.show()
        e.setFocus(Qt.MouseFocusReason)
        if gpos is not None:
            e.setCursorPosition(0)                  # (the name is shown from its first letter)
            e.setCursorPosition(e.cursorPositionAt(e.mapFromGlobal(gpos)))
        else:
            e.selectAll()

    def _commit_title(self):
        """Enter, or the field left: a new name is saved (apply_rename); the same name or none, nothing."""
        if not self._title_editing:
            return
        text = " ".join(self.title_edit.text().split())
        folder, before = self._title_folder, " ".join(self._title_before.split())
        self._end_title_edit()
        if not text or text == before or not folder:
            return
        if self._is_folder(folder):
            self.title_label.setText(text)          # (at once; apply_rename says the list's name for it)
        self.apply_rename(text, folder)

    def _end_title_edit(self):
        if not self._title_editing:
            return
        self._title_editing = False                 # (first: letting go of the focus finishes the field again)
        if self.title_edit.hasFocus():
            self.title_edit.clearFocus()            # (not handed to the next control, as hiding it would)
        self.title_edit.hide()
        self.title_label.show()

    def show_in_folder(self):
        if self.folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder))

    def delete(self):
        if not self.folder or self.page.is_active_folder(self.folder):
            return
        from ui.pages import meeting_delete
        # The same question as in the list (the title may come from a calendar invite: shown as
        # plain text). Red Delete, Cancel is what Enter presses.
        if meeting_delete.confirm_delete(self, [dict(self.data or {}, dir=self.folder)]):
            self.apply_delete()

    def apply_delete(self):
        """Delete the open meeting - the same way the list does: its folder moves to the trash and
        "Deleted 1 meeting. Undo" floats over the page for ten seconds (meeting_delete.MeetingDeleter,
        meeting_trash.py). ("Delete everything" in Settings, meeting_store.delete_all_meetings, is the
        one that removes for good.)"""
        folder = self.folder
        if not folder:
            return
        meeting = dict(self.data or {}, dir=folder)
        # A loaded recording holds its file open: Windows would refuse the move.
        self.audio_player.stop(release=True)
        self.chat.release()                          # nothing more is written into a folder that is going away
        s = self.page.session()
        deleter = self.page.list_view.meetings.deleter

        def work():
            # The names that come after the notes read the call's sound from this folder
            # (and would go on for minutes): they stop first, off the window's thread.
            stop = getattr(s, "stop_speaker_pass", None)
            if callable(stop):
                try:
                    stop(folder)
                except Exception:
                    logger.debug("stopping the speaker pass before a delete failed", exc_info=True)
            return True

        def done(_ok, _err):
            # The move itself is the deleter's (a worker thread, the row dims "Deleting…" and leaves, the
            # bar says Deleted - Undo, a failure is said in plain words, the count goes to telemetry).
            if deleter.delete([meeting], "notes", names_stopped=True):
                self.folder = None
                self.audio_player.set_parts([])
                self.page.show_list(refresh=True)
            else:
                self.render_keeping_view()           # it stays: its chat (let go of above) comes back
        self._bg.run(work, done)

    def _is_folder(self, folder):
        try:
            return bool(self.folder) and (os.path.normcase(os.path.abspath(str(self.folder)))
                                          == os.path.normcase(os.path.abspath(str(folder))))
        except Exception:
            return False

    def release_folder(self, folder):
        """The list is about to move ``folder`` to the trash. When this view has its recording loaded,
        let go of the file first (Windows will not move a folder that has a file open)."""
        if self._is_folder(folder):
            self.audio_player.stop(release=True)
            self.chat.release()

    def forget_folder(self, folder):
        """``folder`` left the library (the list deleted it): this view no longer shows it."""
        if self._is_folder(folder):
            self.folder = None
            self.audio_player.set_parts([])
            self.chat.release()

    def play(self):
        """Play or pause the recording, right here."""
        self.audio_player.toggle()

    def _on_task(self, line_index, done):
        if not self.folder:
            return
        edited = self.notes_edited()                # (notes the person edited stay theirs with a box ticked)
        notes = toggle_task_line(self.data.get("notes") or "", line_index, done)
        self.data["notes"] = notes
        folder, path = self.folder, os.path.join(self.folder, "notes.md")
        version = next_version()
        mark = _notes_hash(notes) if edited else None
        if mark:
            self.data.setdefault("meta", {})["notes_edited"] = mark

        def work():
            if write_latest(path, notes, version):
                import meeting_store
                if not (mark and meeting_store.update_meta(folder, notes_edited=mark) is not None):
                    meeting_store.changed(folder)   # (the cloud copy for AI assistants follows)
            return True
        self._bg.run(work, None)

    # ── the AI notes, edited in place ──
    def notes_edited(self):
        """The notes shown are ones the person changed (meta ``notes_edited`` is their fingerprint), not the ones
        Gusan wrote."""
        d = self.data or {}
        mark = (d.get("meta") or {}).get("notes_edited")
        return bool(mark) and mark == _notes_hash(d.get("notes") or "")

    def is_editing(self):
        return self._editing

    def _can_edit(self):
        d = self.data or {}
        return (bool(self.folder) and self._is_folder(d.get("folder") or "") and self._shown_tab() == 0
                and bool(self.doc.editable) and bool((d.get("notes") or "").strip())
                and not self.page.is_active_folder(self.folder))

    def begin_edit(self, index=0, widget=None, gpos=None):
        """Edit the AI notes right where they are: the editor takes the notes' place, in their look, with the cursor
        where the click was (``index``: the block clicked, ``widget``: what in it, ``gpos``: the global point)."""
        if self._editing or not self._can_edit():
            return False
        doc, ed = self.doc, self.notes_edit
        blocks = list(doc.blocks)
        text_widget = None
        at_end = False
        if 0 <= index < len(blocks):
            top, text, _kind = blocks[index]
            if widget is not None and text is not None and widget is text:
                text_widget = text
            elif isinstance(top, ActionItem) and widget is top.due_label:
                at_end = True
        anchor = text_widget or (blocks[index][0] if 0 <= index < len(blocks) else None)
        before_y = anchor.mapTo(doc.body, QPoint(0, 0)).y() if anchor is not None else None
        width = doc.body.width()
        self._edit_loading = True
        try:
            ed.load(self.data.get("notes") or "", me=self.page.me())
            ed.document().setTextWidth(max(1, width))
            ed.fit()
        finally:
            self._edit_loading = False
        self._editing = True
        self._edit_folder = self.folder
        self._ai_last = ed.to_markdown()
        doc.body.hide()
        ed.setGeometry(doc.body.geometry().x(), doc.body.geometry().y(), width, ed.height())
        ed.show()
        rel = text_widget.mapFromGlobal(gpos) if (text_widget is not None and gpos is not None) else None
        ed.place(index, rel=QPointF(rel) if rel is not None else None, at_end=at_end)
        ed.setFocus(Qt.MouseFocusReason)
        QApplication.instance().installEventFilter(self)
        self._hint("Editing")
        if before_y is not None and 0 <= index < len(blocks):
            # the line clicked stays where it was on the screen (the two looks match, but not to the pixel)
            delta = ed.block_top(index) - (before_y + (4 if blocks[index][2] == "task" and text_widget is None else 0))
            if delta:
                bar = self.notes_scroll.verticalScrollBar()
                QTimer.singleShot(0, lambda v=bar.value() + delta: bar.setValue(v))
        return True

    def end_edit(self):
        """Esc, a click outside the notes card, another tab: the notes are saved and read again."""
        self._stop_edit()

    def _stop_edit(self, rerender=True):
        if not self._editing:
            return
        job = self._take_pending_ai()
        self._editing = False
        self._edit_folder = None
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self.edit_hint.hide()
        if self.notes_edit.hasFocus():
            self.notes_edit.clearFocus()            # (not handed to the next control, as hiding it would)
        self.notes_edit.hide()
        if job is not None:
            self._bg.run(job, None)
        if rerender:
            self.render_keeping_view()

    def _edit_left(self):
        """The editor lost the cursor (Tab, a click elsewhere): editing ends unless it went somewhere in the notes card
        (looked at once the focus has settled)."""
        def check():
            if not self._editing:
                return
            fw = QApplication.focusWidget()
            if fw is self.notes_edit or (fw is not None and self.article.isAncestorOf(fw)):
                return
            if fw is None or fw.window() is self.window():
                self.end_edit()
        QTimer.singleShot(0, check)

    def _on_ai_edit(self):
        if not self._editing or getattr(self, "_edit_loading", False):
            return
        self._hint("Editing")
        self._ai_save.start()

    def _take_pending_ai(self):
        """The AI notes typed since the last save, as a job that writes them (for a worker), or None. The page has
        them at once (Copy, Export, the chat read ``data``)."""
        self._ai_save.stop()
        if not self._editing or not self._edit_folder:
            return None
        md = self.notes_edit.to_markdown()
        if md == self._ai_last:
            return None
        self._ai_last = md
        folder = self._edit_folder
        mark = _notes_hash(md)
        if self._is_folder(folder):
            self.data["notes"] = md
            self.data.setdefault("meta", {})["notes_edited"] = mark
            self._has_notes = bool(md.strip())
            self._sync_copy()
        path = os.path.join(folder, "notes.md")
        version = next_version()
        done = threading.Event()
        self._ai_inflight = done

        def job():
            try:
                if write_latest(path, md, version):
                    import meeting_store
                    # (meta.json written through meeting_store also tells the cloud copy for AI assistants)
                    if meeting_store.update_meta(folder, notes_edited=mark) is None:
                        meeting_store.changed(folder)
                return True
            finally:
                done.set()
        return job

    def _save_ai_notes(self):
        job = self._take_pending_ai()
        if job is not None:
            self._bg.run(job, lambda _r, err: self._hint("Editing · saved" if err is None else "Editing · not saved"))
        else:
            self._hint("Editing · saved")

    def _flush_ai(self):
        """Save what is being typed now (Copy and Export read the notes the page has)."""
        job = self._take_pending_ai()
        if job is not None:
            self._bg.run(job, None)

    def _hint(self, text):
        if not self._editing:
            self.edit_hint.hide()
            return
        self.edit_hint.setText(text)
        self.edit_hint.adjustSize()
        self._place_hint()
        self.edit_hint.show()
        self.edit_hint.raise_()

    def _place_hint(self):
        h = self.edit_hint
        h.move(max(0, self.article.width() - h.width() - 14), 7)

    def _keep_cursor_in_view(self):
        """Typing at the bottom of a long note: the page scrolls with the cursor (the editor itself never scrolls)."""
        if not self._editing:
            return

        def show():
            try:
                if not self._editing:
                    return
                r = self.notes_edit.cursorRect()
                p = self.notes_edit.viewport().mapTo(self.doc, r.center())
                self.notes_scroll.ensureVisible(p.x(), p.y(), 0, r.height() + 12)
            except RuntimeError:
                pass
        QTimer.singleShot(0, show)

    def eventFilter(self, obj, ev):                                    # noqa: N802 (Qt name)
        t = ev.type()
        if obj is self.article and t == QEvent.Resize:
            self._place_hint()
        elif (self._editing and t == QEvent.MouseButtonPress and isinstance(obj, QWidget)
              and obj.window() is self.window() and obj is not self.article
              and not self.article.isAncestorOf(obj)):
            self.end_edit()                         # a click outside the notes card (a menu or another window: not)
        return False

    def _on_my_notes(self):
        if self._shown_tab() == 2:
            self._sync_copy()                       # (Copy my notes turns on with the first letter)
        if self._loading or not self.folder:
            return
        self.data["my_notes"] = self.my_notes.toPlainText()
        self._notes_save.start()

    def _save_my_notes(self):
        folder, text = self.folder, self.my_notes.toPlainText()
        if not folder:
            return

        def work():
            import meeting_store
            return meeting_store.save_my_notes(folder, text)
        self._bg.run(work, None)

    def hideEvent(self, e):
        super().hideEvent(e)
        if self._notes_save.isActive():
            self._notes_save.stop()
            self._save_my_notes()
        if self._editing:
            # Minimized: what was typed is saved, the editing goes on. Leaving the page or closing the window: it ends.
            if e.spontaneous():
                self._flush_ai()
            else:
                self._stop_edit()
        if self._title_editing and not e.spontaneous():
            self._commit_title()
        if not e.spontaneous():
            # Leaving the page or closing the window to the tray stops the
            # sound and lets go of the file (Settings › Delete all meetings).
            # Minimizing (a spontaneous hide) keeps it playing.
            self.audio_player.stop(release=True)


def _menu_offset(menu):
    from PySide6.QtCore import QPoint
    return QPoint(menu.sizeHint().width(), -6)


def read_meeting(folder):
    """Everything the notes view shows, read off the GUI thread."""
    import meeting_speakers
    import meeting_store
    meta = meeting_store.load_meta(folder)
    notes = meeting_store.load_notes(folder)
    transcript = meeting_store.load_transcript(folder)
    my_notes = meeting_store.load_my_notes(folder)
    parts = [str(p) for p in meeting_store.audio_parts(folder)]
    people = meta.get("attendees_list")
    if not (isinstance(people, list) and all(isinstance(p, str) for p in people)):
        people = meeting_store.split_attendees(meta.get("attendees") or "")
    started = meta.get("started") or meeting_store.folder_timestamp(os.path.basename(str(folder).rstrip("\\/")))
    duration = 0
    try:
        duration = max(0, int(meta.get("duration_sec") or 0))
    except (TypeError, ValueError):
        duration = 0
    if not duration and parts:
        try:
            import audio_export
            duration = int(audio_export.duration_seconds(parts) or 0)
        except Exception:
            duration = 0
    # The recording ends before the transcript does (a meeting past the ~2-hour cap):
    # the Transcript tab never suggests Identify speakers then (meeting_speakers_ui).
    cut_short = bool(parts) and meeting_store.recording_cut_short(meta, meeting_store.part_seconds(parts))
    # Can the speaker pass still tell the people on the call apart from what the meeting kept (its
    # segments and the call's sound)? Two small files read here, off the window's thread: the page
    # offers "Identify speakers" for a meeting that still says "Them" only when it can.
    can_name_call = bool(meeting_speakers.refinable(folder)) if "Them:" in transcript else False
    # "title" is the stored one (the rename box, exports); render() shows the list's name for it.
    title = str(meta.get("title") or "Untitled Meeting")
    import speaker_map
    return {"folder": str(folder), "meta": meta, "title": title,
            "notes": notes, "transcript": transcript, "my_notes": my_notes, "parts": parts,
            "people": list(people), "screen_people": meeting_store.screen_people(meta),
            "started": started, "duration_sec": duration,
            "recording_cut_short": cut_short, "can_name_call": can_name_call,
            "transcript_file": meeting_store.has_transcript_file(folder),    # (else only the live pieces are there)
            "speaker_map": speaker_map.from_text(transcript, meta)}          # who spoke: ids, names, shares


_SPK_RE = rich_text.SPEAKER_RE          # "Speaker 1: …", "You: …", "Anna: …"


def transcript_rows(text, labels=None):
    """The saved transcript as readable paragraphs (D10), done when it is
    shown, so old meetings read well too: [(label, body, marker)]. A long line
    (a whole meeting is often one line) is packed by sentences up to ~550
    characters (rich_text.transcript_paragraphs); ``label`` is the speaker on
    the first paragraph of a turn ("" on the rest); ``marker`` is True for a
    '— Resumed at 11:20 —' line. ``labels``: the meeting's speaker labels
    (speaker_map - a renamed speaker's name is a label whatever it looks like)."""
    import meeting_translation
    return meeting_translation.rows(text, labels)   # (one reading of the transcript: its translation is kept by these rows)


def transcript_row_html(row, label_color=None, shown=None):
    """One transcript_rows() row as rich text: the speaker bold, a marker in italics. ``shown``: {label: how the
    page writes it} ("You" -> "Aram (You)")."""
    label, body, marker = row
    if marker:
        return "<i>%s</i>" % html_mod.escape(body)
    if label:
        style = " style='color:%s'" % label_color if label_color else ""
        label = (shown or {}).get(label) or label
        return "<b%s>%s</b>&nbsp; %s" % (style, html_mod.escape(label), html_mod.escape(body))
    return html_mod.escape(body)


def transcript_html(text, translated=None, labels=None, shown=None):
    """The saved transcript: speaker names bold, readable paragraphs (D10). ``translated`` ({paragraph as spoken:
    its translation}, meeting_translation): each paragraph in that language, as spoken where it has none.
    ``labels`` / ``shown``: the meeting's speakers (transcript_rows, transcript_row_html)."""
    ink, muted, text2 = theme.qss_color("ink"), theme.qss_color("muted"), theme.qss_color("text2")
    rows = []
    for row in transcript_rows(text, labels):
        if translated and not row[2]:
            row = (row[0], translated.get(row[1]) or row[1], row[2])
        if row[2]:
            rows.append("<p style='color:%s; font-style:italic; margin:0 0 10px 0; line-height:23px'>%s</p>"
                        % (muted, html_mod.escape(row[1])))
        else:
            rows.append("<p style='margin:0 0 10px 0; line-height:23px; color:%s'>%s</p>"
                        % (ink, transcript_row_html(row, text2, shown)))
    if not rows:
        rows.append("<p style='color:%s'>No transcript for this meeting.</p>" % muted)
    return "<div>%s</div>" % "".join(rows)


def transcript_clip(text, translated=None, labels=None, shown=None):
    """The transcript as the Transcript tab's Copy puts it on the clipboard: (plain, html). Plain: paragraphs a
    blank line apart, "Anna: ..." where a turn starts; HTML: the same with the name bold. ``translated`` /
    ``labels`` / ``shown`` as in transcript_html, but the user is their first name without "(You)" (it is pasted
    for others to read)."""
    plain, html = [], []
    for label, body, marker in transcript_rows(text, labels):
        if translated and not marker:
            body = translated.get(body) or body
        if marker:
            plain.append(body)
            html.append("<p><i>%s</i></p>" % html_mod.escape(body))
        elif label:
            name = (shown or {}).get(label) or label
            if name.endswith(" (You)"):
                name = name[:-len(" (You)")]
            plain.append("%s: %s" % (name, body))
            html.append("<p><b>%s</b>: %s</p>" % (html_mod.escape(name), html_mod.escape(body)))
        else:
            plain.append(body)
            html.append("<p>%s</p>" % html_mod.escape(body))
    return "\n\n".join(plain), "".join(html)


def word_paragraphs(notes, transcript="", labels=None):
    """The Word export's paragraphs (docx_export.build_docx): the notes as
    styled blocks (bold headings, • / ☐ items, **bold** runs), then
    "Transcript" and its readable paragraphs with the speaker in bold."""
    import docx_export
    paras = docx_export.notes_paragraphs(notes or "")
    rows = transcript_rows(transcript, labels)
    if rows:
        paras.append({"style": "heading", "text": "Transcript"})
        for label, body, marker in rows:
            if marker:
                paras.append({"style": "marker", "text": body})
            else:
                paras.append({"start": 0, "speaker": None, "label": label, "text": body})
    return paras
