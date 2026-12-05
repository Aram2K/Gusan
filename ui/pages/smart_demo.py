"""How a Smart Action works, played: the Smart Actions page's "How it works" (Gusan 2.1.12; founder 2026-11-28:
"animation of how it works just like the website ... not too much info"; mockup docs/redesign/
smart-actions-how-it-works.gif, approved the same day).

One stage instead of six example cards: a small app window, the Gusan pill under it and, at the top, the step you
are on ("1/3  Press Alt + S and say it") with the shortcut's keys lighting up when they are pressed. Each example
plays: you press the shortcut, what you say appears word by word, you press again, the pill transcribes and
writes, and the result lands in the window. Then the next example (``scene_changed``); one the person picks plays
again and again (``set_scene(i, held=True)``). Everything is painted; nothing is recorded. The clock runs only while
the stage is on screen.
"""
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ui import theme
from ui.components import icons
from ui.components.controls import keycap_labels
from ui.components.pill_art import art, ink, paint_pill, pill_width

FRAME_MS = 33
WORD_S = 0.19            # one spoken word appears every WORD_S seconds
HEADER_H = 46
PILL_H = 40
SAID_H = 44             # the line of what you say, between the window and the pill


class Scene:
    def __init__(self, key, chip, icon, app, say, task, result, final, select=None, to=None, done="Pasted",
                 answer=False):
        self.key, self.chip, self.icon, self.app = key, chip, icon, app
        self.say, self.task, self.result, self.final = say, task, result, final
        self.select, self.to, self.done, self.answer = select, to, done, answer
        self.words = say.split(" ")
        t = 0.7
        self.sel0 = t
        if select:
            t += 1.6
        self.press1 = t
        t += 0.45
        self.say0 = t
        t += len(self.words) * WORD_S + 0.55
        self.press2 = t
        t += 0.3
        self.write0 = t + 0.8                  # transcribing, then writing
        t = self.write0 + 1.3
        self.paste = t
        self.end = t + 3.2

    def steps(self, keys):
        out = ["Select the text"] if self.select else []
        if not keys:
            return out + ["Press your shortcut and say it", "Press it again", self.final]
        return out + ["Press %s and say it" % keys, "Press %s again" % keys, self.final]

    def step_at(self, t):
        i = 0 if t < self.press1 else 1 if t < self.press2 else 2 if t < self.paste else 3
        return i if self.select else max(0, i - 1)


SCENES = (
    Scene("email", "Email", "mail", "Mail", "Email Anna: the demo moves to Thursday, ask if the deck is ready",
          "Writing an email", (("p", "Hi Anna,"), ("p", "The demo moves to Thursday. Is the deck ready?"),
                               ("p", "Best, {first}")),
          "It's written where you type", to="Anna"),
    Scene("todo", "To-do", "list", "Notes", "To-do: call David, book the room, send the slides",
          "Making a list", (("check", "Call David"), ("check", "Book the room"), ("check", "Send the slides")),
          "It's written where you type"),
    Scene("translate", "Translate", "translate", "Messages", "Translate to Spanish: see you tomorrow at ten",
          "Translating", (("big", "Nos vemos mañana a las diez."),), "It's written where you type"),
    Scene("polish", "Polish", "pen", "Docs", "Clean this up: so um we need the, like, numbers by Monday",
          "Polishing", (("big", "We need the numbers by Monday."),), "It's written where you type"),
    Scene("selection", "Selection", "text", "Docs", "Make it shorter", "Shortening",
          (("big", "We ship the new version in two weeks."),), "Changed in place", done="Replaced",
          select="Our team is planning to ship the new version of the app at some point over the next two weeks."),
    Scene("web", "Web search", "globe", "Notes", "What AI events are in Paris next week?", "Searching the web",
          (), "The answer, with its sources", done="Answer copied", answer=True),
)


def _clamp(v):
    return 0.0 if v < 0 else 1.0 if v > 1 else v


def _ease(k):
    k = _clamp(k)
    return 1.0 - (1.0 - k) ** 3


def _wrap(text, fm, width):
    lines, cur = [], ""
    for w in text.split(" "):
        test = (cur + " " + w).strip()
        if cur and fm.horizontalAdvance(test) > width:
            lines.append(cur)
            cur = w
        else:
            cur = test
    if cur:
        lines.append(cur)
    return lines


def _shade(alpha255):
    """A soft shadow's colour (the pill's shadow in the active look) at ``alpha255`` (0-255)."""
    return art("pill_shadow", max(0, min(255, alpha255)) / 255.0)


def _alpha(c, a):
    c = QColor(c)
    c.setAlphaF(c.alphaF() * a)
    return c


class SmartDemo(QWidget):
    """The stage. ``scene_changed(i)`` when it moves on by itself (the chips follow); set_scene(i, held=True) when the
    person picks one (it then plays that one again and again)."""

    scene_changed = Signal(int)

    def __init__(self, hotkey="alt+s", first_name="", parent=None):
        super().__init__(parent)
        self.keys, self.keys_text = [], ""
        self.set_hotkey(hotkey)
        self.first = first_name
        self.i = 0
        self.held = False
        self._t0 = time.monotonic()
        self._fixed = None                     # a time to draw at (the mockup's frames)
        self.setMinimumHeight(330)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAccessibleName("How Smart Actions work: %s" % SCENES[0].chip)
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self._tick)

    def set_hotkey(self, hotkey):
        """The Smart Actions shortcut the steps and the keys show ("" none set: "Press your shortcut")."""
        self.keys = keycap_labels(hotkey) if hotkey else []
        self.keys_text = " + ".join(self.keys)
        self.update()

    def set_first_name(self, name):
        self.first = name or ""
        self.update()

    def scene(self):
        return SCENES[self.i]

    # ── the clock ──
    def showEvent(self, e):
        super().showEvent(e)
        self._t0 = time.monotonic()
        self._timer.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._timer.stop()

    def set_scene(self, i, held=False):
        self.i = i % len(SCENES)
        self.held = held
        self._t0 = time.monotonic()
        self.setAccessibleName("How Smart Actions work: %s" % SCENES[self.i].chip)
        self.update()

    def at(self, i, t):
        self.i, self._fixed = i, t
        self.update()

    def _time(self):
        return self._fixed if self._fixed is not None else time.monotonic() - self._t0

    def _tick(self):
        if self._time() > SCENES[self.i].end:
            if self.held:
                self.set_scene(self.i, held=True)
            else:
                self.set_scene(self.i + 1)
                self.scene_changed.emit(self.i)
        self.update()

    # ── drawing ──
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        s = SCENES[self.i]
        t = self._time()
        w, h = float(self.width()), float(self.height())
        outer = QPainterPath()
        outer.addRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 16, 16)
        p.fillPath(outer, theme.qcolor("surface"))
        p.save()
        p.setClipPath(outer)
        p.fillRect(QRectF(0, HEADER_H, w, h - HEADER_H), art("desk"))
        p.fillRect(QRectF(0, HEADER_H, w, 1), theme.qcolor("line"))
        self._paint_header(p, s, t, w)
        win = QRectF(0, 0, min(470.0, w - 64), h - HEADER_H - 18 - SAID_H - PILL_H - 16)
        win.moveTo((w - win.width()) / 2.0, HEADER_H + 18)
        self._paint_window(p, s, t, win)
        self._paint_said(p, s, t, win)
        self._paint_pill(p, s, t, w, h)
        if s.answer:
            self._paint_answer(p, s, t, w, h)
        p.restore()
        p.setPen(QPen(theme.qcolor("line"), 1))
        p.setBrush(Qt.NoBrush)
        p.drawPath(outer)
        p.end()

    def _paint_header(self, p, s, t, w):
        steps = s.steps(self.keys_text)
        at = s.step_at(t)
        x, cy = 18.0, HEADER_H / 2.0
        p.setPen(Qt.NoPen)
        for i in range(len(steps)):
            dw = 16.0 if i == at else 6.0
            p.setBrush(theme.qcolor("blue") if i <= at else theme.qcolor("line2"))
            if i < at:
                p.setBrush(_alpha(theme.qcolor("blue"), 0.4))
            p.drawRoundedRect(QRectF(x, cy - 3, dw, 6), 3, 3)
            x += dw + 5
        x += 8
        f = theme.font(13, 700)
        p.setFont(f)
        num = "%d/%d" % (at + 1, len(steps))
        p.setPen(theme.qcolor("blue-tx"))
        p.drawText(QRectF(x, 0, 60, HEADER_H), Qt.AlignVCenter | Qt.AlignLeft, num)
        x += QFontMetricsF(f).horizontalAdvance(num) + 8
        p.setPen(theme.qcolor("ink"))
        p.drawText(QRectF(x, 0, w - x - 140, HEADER_H), Qt.AlignVCenter | Qt.AlignLeft, steps[at])
        # The shortcut's keys, lit while they are pressed.
        if not self.keys:
            return
        lit = any(0 <= t - k < 0.42 for k in (s.press1, s.press2))
        kf = theme.font(11.5, 700)
        fm = QFontMetricsF(kf)
        widths = [max(24.0, fm.horizontalAdvance(k) + 14) for k in self.keys]
        total = sum(widths) + 16 * (len(widths) - 1)
        x = w - 18 - total
        down = 1.5 if lit else 0.0
        for i, (k, kw) in enumerate(zip(self.keys, widths)):
            box = QRectF(x, cy - 12 + down, kw, 24)
            p.setPen(Qt.NoPen)
            if not lit:
                p.setBrush(theme.qcolor("line2"))
                p.drawRoundedRect(box.translated(0, 2), 6, 6)
            p.setBrush(theme.qcolor("blue") if lit else theme.qcolor("surface"))
            p.setPen(QPen(theme.qcolor("blue") if lit else theme.qcolor("line2"), 1))
            p.drawRoundedRect(box, 6, 6)
            p.setFont(kf)
            p.setPen(theme.qcolor("on-accent") if lit else theme.qcolor("text"))
            p.drawText(box, Qt.AlignCenter, k)
            x += kw
            if i < len(self.keys) - 1:
                p.setPen(theme.qcolor("muted"))
                p.drawText(QRectF(x, cy - 12, 16, 24), Qt.AlignCenter, "+")
                x += 16

    def _paint_window(self, p, s, t, r):
        path = QPainterPath()
        path.addRoundedRect(r, 12, 12)
        # (a soft shadow)
        for i in range(6, 0, -1):
            c = _shade(int(5 * (7 - i) / 2))
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(r.adjusted(-i, -i + 5, i, i + 5), 12 + i, 12 + i)
        p.fillPath(path, theme.qcolor("surface"))
        p.save()
        p.setClipPath(path)
        bar = QRectF(r.left(), r.top(), r.width(), 30)
        p.fillRect(bar, theme.qcolor("bg"))
        p.fillRect(QRectF(r.left(), bar.bottom(), r.width(), 1), theme.qcolor("line"))
        p.setPen(Qt.NoPen)
        for j in range(3):
            p.setBrush(theme.qcolor("line2"))
            p.drawEllipse(QPointF(r.left() + 16 + j * 13, bar.center().y()), 4, 4)
        p.setFont(theme.font(11.5, 600))
        p.setPen(theme.qcolor("muted"))
        p.drawText(bar.adjusted(64, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, s.app)
        y = bar.bottom() + 1
        left = r.left() + 18
        width = r.width() - 36
        if s.to:
            p.setFont(theme.font(12.5))
            p.setPen(theme.qcolor("muted"))
            p.drawText(QRectF(left, y, 40, 32), Qt.AlignVCenter | Qt.AlignLeft, "To")
            p.setFont(theme.font(12.5, 600))
            p.setPen(theme.qcolor("text"))
            p.drawText(QRectF(left + 34, y, 200, 32), Qt.AlignVCenter | Qt.AlignLeft, s.to)
            p.fillRect(QRectF(r.left(), y + 32, r.width(), 1), theme.qcolor("line"))
            y += 33
        y += 12
        landed = t >= s.paste
        k = _ease((t - s.paste) / 0.35)
        if s.select and not landed:
            self._paint_selection(p, s, t, QRectF(left, y, width, r.bottom() - y))
        elif landed and s.result:
            self._paint_result(p, s, t, k, QRectF(left, y, width, r.bottom() - y))
        if not landed and not s.select:
            # the caret where the result will go
            if (t % 1.0) < 0.55:
                p.fillRect(QRectF(left, y + 2, 2, 18), theme.qcolor("blue"))
        p.restore()
        p.setPen(QPen(theme.qcolor("line"), 1))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

    def _paint_selection(self, p, s, t, r):
        f = theme.font(13.5)
        fm = QFontMetricsF(f)
        p.setFont(f)
        lines = _wrap(s.select, fm, r.width())
        frac = _clamp((t - s.sel0 - 0.2) / 1.2)
        total = sum(len(ln) for ln in lines)
        shown = int(round(frac * total))
        lh = 23.0
        y = r.top()
        for ln in lines:
            n = max(0, min(len(ln), shown))
            if n:
                sel_w = fm.horizontalAdvance(ln[:n])
                p.fillRect(QRectF(r.left() - 1, y + 1, sel_w + 2, lh - 2), _alpha(theme.qcolor("blue"), 0.25))
            shown -= len(ln) + 1
            p.setPen(theme.qcolor("text"))
            p.drawText(QRectF(r.left(), y, r.width(), lh), Qt.AlignVCenter | Qt.AlignLeft, ln)
            y += lh

    def _paint_result(self, p, s, t, k, r):
        glow = 1.0 - _clamp((t - s.paste - 0.5) / 1.3)
        y = r.top() + 6 * (1 - k)
        items = []
        for kind, text in s.result:
            text = text.replace("{first}", self.first) if self.first else text.replace(" {first}", "")
            big = kind == "big"
            f = theme.font(14.5 if big else 13.5, 500 if big else 400)
            fm = QFontMetricsF(f)
            indent = 24.0 if kind == "check" else 0.0
            lines = _wrap(text, fm, r.width() - indent)
            items.append((kind, f, lines, indent))
        top = y
        lh = 23.0
        for kind, f, lines, indent in items:
            y += lh * len(lines) + (6 if kind == "p" else 4)
        if glow > 0:
            p.setPen(Qt.NoPen)
            p.setBrush(_alpha(theme.qcolor("blue"), 0.16 * glow))
            p.drawRoundedRect(QRectF(r.left() - 8, top - 4, r.width() + 16, y - top + 2), 8, 8)
        y = top
        for kind, f, lines, indent in items:
            p.setFont(f)
            if kind == "check":
                p.setPen(QPen(_alpha(theme.qcolor("line2"), k), 1.4))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(QRectF(r.left() + 1, y + 4.5, 14, 14), 4, 4)
            for ln in lines:
                p.setPen(_alpha(theme.qcolor("text"), k))
                p.drawText(QRectF(r.left() + indent, y, r.width() - indent, lh), Qt.AlignVCenter | Qt.AlignLeft, ln)
                y += lh
            y += 6 if kind == "p" else 4

    def _paint_said(self, p, s, t, win):
        """What you say, word by word, on one line under the window (the newest words; the start slides off)."""
        if t < s.say0 or t > s.paste + 0.6:
            return
        fade = 1.0 - _clamp((t - s.paste) / 0.6)
        n = min(len(s.words), int((t - s.say0) / WORD_S) + 1)
        text = "“%s%s" % (" ".join(s.words[:n]), "”" if n == len(s.words) else "")
        f = theme.font(13, 500)
        f.setItalic(True)
        fm = QFontMetricsF(f)
        room = win.width() - 40
        if fm.horizontalAdvance(text) > room:
            text = fm.elidedText(text, Qt.ElideLeft, room)
        tw = fm.horizontalAdvance(text)
        x = (self.width() - tw) / 2.0 + 11
        cy = win.bottom() + SAID_H / 2.0
        p.drawPixmap(QRectF(x - 22, cy - 7.5, 15, 15).toRect(),
                     icons.pixmap("mic", 15, "blue-tx"))
        p.setFont(f)
        p.setPen(_alpha(theme.qcolor("text2"), fade))
        p.drawText(QRectF(x, cy - 11, tw + 4, 22), Qt.AlignVCenter | Qt.AlignLeft, text)

    def _paint_pill(self, p, s, t, w, h):
        if t < s.press1:
            return
        if t < s.press2:
            state = "recording"
        elif t < s.write0:
            state = "transcribing"
        elif t < s.paste:
            state = "writing"
        else:
            state = "done"
        a = _ease((t - s.press1) / 0.2) * (1.0 - _clamp((t - (s.end - 0.5)) / 0.4))
        if a <= 0:
            return
        if state in ("recording", "transcribing"):
            pw = pill_width(state)
        else:
            text = s.task if state == "writing" else s.done
            pw = 13 + 18 + 10 + QFontMetricsF(theme.font(13, 600)).horizontalAdvance(text) + 18
        r = QRectF((w - pw) / 2.0, h - 16 - PILL_H, pw, PILL_H)
        p.save()
        p.setOpacity(a)
        # its shadow
        for i in range(5, 0, -1):
            p.setPen(Qt.NoPen)
            p.setBrush(_shade(int(6 * (6 - i) / 2)))
            p.drawRoundedRect(r.adjusted(-i, -i + 5, i, i + 5), 20 + i, 20 + i)
        if state in ("recording", "transcribing"):
            paint_pill(p, r, state, t, True)
        else:
            paint_pill(p, r, "blank", t, False)
            cy = r.center().y()
            x = r.left() + 13
            if state == "writing":
                box = QRectF(x, cy - 9, 18, 18)
                p.drawPixmap(box.adjusted(2, 2, -2, -2).toRect(), icons.pixmap(s.icon, 14, "blue-tx", sw=2))
                pen = QPen(_alpha(theme.qcolor("blue"), 0.9), 2.0)
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                start = int((90 - (t * 360.0 * 1.1) % 360) * 16)
                p.drawArc(box.adjusted(-3, -3, 3, 3), start, -90 * 16)
            else:
                p.setPen(Qt.NoPen)
                p.setBrush(art("pill_done"))
                p.drawEllipse(QRectF(x, cy - 9, 18, 18))
                p.drawPixmap(QRectF(x + 3, cy - 6, 12, 12).toRect(), icons.pixmap("check", 12, "on-accent", sw=2.6))
            p.setFont(theme.font(13, 600))
            p.setPen(ink(0.94))
            p.drawText(QRectF(x + 28, r.top(), r.width(), PILL_H), Qt.AlignVCenter | Qt.AlignLeft,
                       s.task if state == "writing" else s.done)
        p.restore()

    def _paint_answer(self, p, s, t, w, h):
        """Search the web: the answer card over the window, with its sources."""
        if t < s.paste:
            return
        k = _ease((t - s.paste) / 0.35) * (1.0 - _clamp((t - (s.end - 0.5)) / 0.4))
        cw, ch = min(330.0, w - 80), 132.0
        r = QRectF((w - cw) / 2.0, h - 16 - PILL_H - 14 - ch + 10 * (1 - k), cw, ch)
        p.save()
        p.setOpacity(k)
        for i in range(6, 0, -1):
            p.setPen(Qt.NoPen)
            p.setBrush(_shade(int(6 * (7 - i) / 2)))
            p.drawRoundedRect(r.adjusted(-i, -i + 6, i, i + 6), 14 + i, 14 + i)
        p.setBrush(theme.qcolor("surface"))
        p.setPen(QPen(theme.qcolor("line"), 1))
        p.drawRoundedRect(r, 14, 14)
        p.drawPixmap(QRectF(r.left() + 14, r.top() + 13, 15, 15).toRect(), icons.pixmap("globe", 15, "blue-tx"))
        p.setFont(theme.font(12.5, 700))
        p.setPen(theme.qcolor("ink"))
        p.drawText(QRectF(r.left() + 36, r.top() + 8, cw - 50, 24), Qt.AlignVCenter | Qt.AlignLeft,
                   "AI events in Paris next week")
        y = r.top() + 42
        for frac in (0.92, 0.78, 0.55):
            p.setPen(Qt.NoPen)
            p.setBrush(theme.qcolor("line"))
            p.drawRoundedRect(QRectF(r.left() + 14, y, (cw - 28) * frac, 8), 4, 4)
            y += 16
        y += 6
        x = r.left() + 14
        p.setFont(theme.font(11, 600))
        for i in range(3):
            chip = QRectF(x, y, 58, 22)
            p.setPen(QPen(theme.qcolor("line2"), 1))
            p.setBrush(theme.qcolor("bg"))
            p.drawRoundedRect(chip, 11, 11)
            p.setPen(theme.qcolor("text2"))
            p.drawText(chip, Qt.AlignCenter, "Source %d" % (i + 1))
            x += 64
        p.restore()
