"""The dictation bar (the pill) drawn as a picture: onboarding's desktop (ui/onboarding_v2.py), the Smart Actions
page's "How it works" (ui/pages/smart_demo.py) and the installer's art (installer/make_wizard_art.py, through
onboarding_v2). The live bar itself is ui/overlay.py. No widgets here: painter calls only."""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen

from ui import theme
from ui.components import icons

PILL_WAVE = (4, 7, 11, 15, 19, 22, 20, 17, 21, 16, 12, 9, 6, 4, 3)

# The welcome's pictures (a little desktop with a mail window and the dictation bar, the pressed keys
# of Try it, an envelope) in each look: (r, g, b[, alpha]). Light: the 2.0 mockup's colours, the
# dictation bar's light glass (ui/overlay.py _PALETTES["light"]). Dark: the same scenes at night - the
# bar's smoked glass, the desktop and the envelope in the dark surfaces' greys.
ART = {
    "light": {
        "pill_tint": (250, 250, 252, 240), "pill_ink": (15, 23, 42), "pill_rec": (233, 21, 45),
        "pill_done": (22, 163, 74), "pill_hair": (15, 23, 42, 38), "pill_edge": (255, 255, 255, 230),
        "pill_shadow": (15, 23, 42, 56),
        "lit_fill": (239, 246, 255), "lit_edge": (147, 197, 253),
        "env_flap": (211, 222, 236), "env_back": (219, 228, 240), "env_front": (238, 243, 249),
        "letter": (255, 255, 255),
        "app_a": (203, 213, 225), "app_b": (214, 222, 232),
        "desk": (255, 255, 255, 107), "taskbar": (255, 255, 255, 184),
    },
    "dark": {
        "pill_tint": (38, 43, 53, 245), "pill_ink": (255, 255, 255), "pill_rec": (255, 66, 69),
        "pill_done": (48, 209, 88), "pill_hair": (255, 255, 255, 34), "pill_edge": (255, 255, 255, 40),
        "pill_shadow": (0, 0, 0, 120),
        "lit_fill": (29, 45, 74), "lit_edge": (59, 116, 240),
        "env_flap": (44, 52, 65), "env_back": (34, 41, 52), "env_front": (27, 33, 42),
        "letter": (41, 48, 60),
        "app_a": (58, 66, 80), "app_b": (70, 79, 94),
        "desk": (255, 255, 255, 10), "taskbar": (255, 255, 255, 18),
    },
}

def art(key, alpha=None):
    """One of the pictures' colours (ART) in the active look; ``alpha`` 0..1 replaces its own."""
    v = ART["dark" if theme.is_dark() else "light"][key]
    c = QColor(*v)
    if alpha is not None:
        c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def ink(alpha):
    """The dictation bar's glyph colour at ``alpha`` (0..1)."""
    return art("pill_ink", alpha)



def paint_pill(p, rect, state, t=0.0, animate=False):
    """The dictation bar (light glass), as gusan_ds.pill draws it:
    recording (red dot, wave, ↵ esc), transcribing (spinner), pasted (green check)."""
    h = rect.height()
    r = h / 2.0
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(QPen(art("pill_hair"), 1))
    p.setBrush(art("pill_tint"))
    body = rect.adjusted(0.5, 0.5, -0.5, -0.5)
    p.drawRoundedRect(body, r - 0.5, r - 0.5)
    p.setPen(QPen(art("pill_edge"), 1))
    p.drawLine(QPointF(body.left() + r, body.top() + 1.0), QPointF(body.right() - r, body.top() + 1.0))
    cy = rect.center().y()
    x = rect.left() + 13.0
    p.setPen(Qt.NoPen)
    if state == "recording":
        rec = art("pill_rec")
        halo = QColor(rec)
        halo.setAlpha(51)
        p.setBrush(halo)
        p.drawEllipse(QPointF(x + 5, cy), 9, 9)
        glow = QColor(rec)
        glow.setAlpha(60)
        p.setBrush(glow)
        p.drawEllipse(QPointF(x + 5, cy), 7, 7)
        p.setBrush(rec)
        p.drawEllipse(QPointF(x + 5, cy), 5, 5)
        x += 10 + 10
        for i, v in enumerate(PILL_WAVE):
            k = 1.0
            if animate:
                k = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(t * (5.0 + (i % 4)) + i * 0.9))
            hh = max(3.0, v * k)
            p.setBrush(ink(0.55 + 0.45 * v / 22.0))
            p.drawRoundedRect(QRectF(x, cy - hh / 2.0, 3, hh), 1.5, 1.5)
            x += 6
        f = theme.font(10, 600)
        p.setFont(f)
        fm = QFontMetricsF(f)
        right = rect.right() - 16.0
        for text, minw in (("esc", 25), ("↵", 19)):
            w = max(minw, fm.horizontalAdvance(text) + 8)
            box = QRectF(right - w, cy - 8, w, 16)
            p.setPen(QPen(ink(0.235), 1))
            p.setBrush(ink(0.055))
            p.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
            p.setPen(ink(0.84))
            p.drawText(box, Qt.AlignCenter, text)
            right -= w + 6
    elif state == "transcribing":
        box = QRectF(x, cy - 8.5, 17, 17)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(ink(0.16), 2.0))
        p.drawEllipse(box.adjusted(1.6, 1.6, -1.6, -1.6))
        pen = QPen(ink(0.94), 2.0)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        start = int((90 - (t * 360.0 * 1.2) % 360) * 16)
        p.drawArc(box.adjusted(1.6, 1.6, -1.6, -1.6), start, -70 * 16)
        p.setFont(theme.font(13, 600))
        p.setPen(ink(0.94))
        p.drawText(QRectF(x + 27, rect.top(), rect.width(), h), Qt.AlignVCenter | Qt.AlignLeft, "Transcribing")
    elif state == "pasted":
        p.setBrush(art("pill_done"))
        p.drawEllipse(QRectF(x, cy - 9, 18, 18))
        p.drawPixmap(QRectF(x + 3, cy - 6, 12, 12).toRect(), icons.pixmap("check", 12, "on-accent", sw=2.6))
        p.setFont(theme.font(13, 600))
        p.setPen(ink(0.94))
        p.drawText(QRectF(x + 28, rect.top(), rect.width(), h), Qt.AlignVCenter | Qt.AlignLeft, "Pasted to cursor")


def pill_width(state):
    if state == "recording":
        return 204
    if state == "transcribing":
        return int(13 + 17 + 10 + QFontMetricsF(theme.font(13, 600)).horizontalAdvance("Transcribing") + 17)
    if state == "pasted":
        return int(13 + 18 + 10 + QFontMetricsF(theme.font(13, 600)).horizontalAdvance("Pasted to cursor") + 17)
    return 0
