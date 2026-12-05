"""The Meetings page's "AI assistants" card (Gusan 2.1.12; mockup docs/mcp/ai-assistants-card-mockup.png, approved
2026-11-28): use your meetings in Claude, ChatGPT and other assistants through the Gusan connector.

  Use in Claude, ChatGPT and more   [switch]   off: what it does, audio stays here
                                                 on: "42 meetings shared · audio stays here" / "Copying 12 of 42…"
  Connector address (on)            https://gusan.aibuben.xyz/mcp   [Copy]  How to connect
  Claude / ChatGPT / … (on)         Connected 28 Nov                Disconnect

Turning it on asks first ("Share your meetings with AI assistants?"); turning it off asks ("Stop sharing with AI
assistants?") and removes the cloud copy and every assistant's access (meeting_cloud.CloudCopy.turn_off). The setting
is per account (meeting_cloud.SETTING); a guest sees the switch off with "Sign in to use it". The copy itself runs in
the app (AppController.cloud_copy); this card shows its status (app.sig_cloud_copy) and the assistants connected
(Supabase OAuth grants, read on a worker).
"""
import logging
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

import meeting_cloud
from ui import theme
from ui.components import Button, SettingRow, SettingsRail, Toggle, label, mini_prompt
from ui.pages.meeting_views import BgRunner

logger = logging.getLogger("transcribe")

TITLE = "AI assistants"
ROW = "Use in Claude, ChatGPT and more"
HINT_OFF = "They can search and read your notes and transcripts. Audio stays here."
HINT_GUEST = "Sign in to use it."
ADDRESS_HINT = "Paste it in your assistant's Connectors settings."
ON_TITLE = "Share your meetings with AI assistants?"
ON_BODY = ("Gusan keeps a copy of your meetings' notes and transcripts in Gusan Cloud, so the assistants you "
           "connect can read them. Only you can see it.")
ON_DETAIL = "Audio never leaves your computer. Turn it off any time to remove the copy."
OFF_TITLE = "Stop sharing with AI assistants?"
OFF_BODY = ("Your meetings are removed from Gusan Cloud and Claude, ChatGPT and other assistants are disconnected. "
            "Your meetings stay on this computer.")


def status_text(status):
    """The switch's line while it is on, from meeting_cloud's status."""
    status = status or {}
    state = status.get("state")
    total, done, shared = (int(status.get(k) or 0) for k in ("total", "done", "shared"))
    if state == "paused":
        return "Paused while Privacy mode is on"
    if state == "copying" and total and done < total:
        return "Copying %d of %d…" % (done, total)
    if state == "offline" and status.get("error") == "signed_out":
        return "Sign in again to keep it up to date"
    if state == "offline":
        return "Waiting for the internet · audio stays here"
    if shared or state == "ready":
        return "%d meeting%s shared · audio stays here" % (shared, "" if shared == 1 else "s")
    return "Getting your meetings ready…"


def connected_on(since):
    """'Connected 28 Nov' from a grant's ISO date ('Connected' when it can't be read)."""
    try:
        when = datetime.fromisoformat(str(since).replace("Z", "+00:00"))
        return "Connected %d %s" % (when.day, when.strftime("%b"))
    except (TypeError, ValueError):
        return "Connected"


def _link(text, muted=False, parent=None):
    b = Button(text, "link", "s", parent=parent)
    if muted:
        b.setProperty("tone", "muted")
    b.setFont(theme.font(12.5, 600))
    b.setFixedHeight(22)
    return b


class AiAssistantsCard(SettingsRail):
    def __init__(self, page, parent=None):
        super().__init__(TITLE, icon="sparkle", parent=parent)
        self.page = page
        self._bg = BgRunner(self)
        self._status = {}
        self._grants = []
        self._grant_rows = []
        self.toggle = Toggle("Use your meetings in AI assistants", False)
        self.toggle.toggled.connect(self._on_toggle)
        self.row = self.add_row(SettingRow(ROW, self.toggle, hint=HINT_OFF))
        # the address, on its own line (it does not fit beside a label in this rail)
        addr = QWidget()
        av = QVBoxLayout(addr)
        av.setContentsMargins(0, 0, 0, 0)
        av.setSpacing(8)
        self.address = label(meeting_cloud.ADDRESS, "body", addr)
        self.address.setFont(theme.font(13, 600))
        self.address.setTextInteractionFlags(Qt.TextSelectableByMouse)
        av.addWidget(self.address)
        al = QHBoxLayout()
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(12)
        self.copy_btn = Button("Copy", "secondary", "s", icon="copy", parent=addr)
        self.copy_btn.setAccessibleName("Copy the connector address")
        self.copy_btn.clicked.connect(self._copy)
        al.addWidget(self.copy_btn)
        self.how = _link("How to connect", parent=addr)
        self.how.setAccessibleName("How to connect an AI assistant")
        self.how.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(meeting_cloud.HELP_URL)))
        al.addWidget(self.how)
        al.addStretch(1)
        av.addLayout(al)
        self.address_row = self.add_row(SettingRow("Connector address", addr, stacked=True, hint=ADDRESS_HINT))
        self._copied = QTimer(self)
        self._copied.setSingleShot(True)
        self._copied.setInterval(1600)
        self._copied.timeout.connect(lambda: self.copy_btn.setText("Copy"))
        sig = getattr(getattr(page, "app", None), "sig_cloud_copy", None)
        if sig is not None:
            try:
                sig.connect(self.set_status)
            except Exception:
                logger.debug("cloud copy status not followed", exc_info=True)
        copy = self._copy_service()
        if copy is not None:
            self._status = dict(getattr(copy, "status", {}) or {})
        self.sync()

    # ── state ──
    def _app(self):
        return getattr(self.page, "app", None)

    def _auth(self):
        return getattr(self._app(), "auth", None)

    def _cfg(self):
        try:
            return self.page.cfg()
        except Exception:
            return {}

    def _copy_service(self):
        return getattr(self._app(), "cloud_copy", None)

    def is_on(self):
        return meeting_cloud.enabled(self._cfg(), self._auth())

    def signed_in(self):
        return bool(getattr(self._auth(), "is_authenticated", False) and getattr(self._auth(), "user_id", None))

    def sync(self):
        """Draw the card from the setting, the copy's status and the assistants connected."""
        on = self.is_on()
        signed_in = self.signed_in()
        self.toggle.blockSignals(True)
        self.toggle.setChecked(on)
        self.toggle.blockSignals(False)
        self.toggle.setEnabled(signed_in)
        if not signed_in:
            self.row.set_hint(HINT_GUEST)
        else:
            self.row.set_hint(status_text(self._status) if on else HINT_OFF)
        self.address_row.setVisible(on)
        for r in self._grant_rows:
            r.setVisible(on)
        self._fix_last()

    def _fix_last(self):
        rows = [self.row, self.address_row] + self._grant_rows
        shown = [r for r in rows if not r.isHidden()]
        for r in rows:
            r.set_last(bool(shown) and r is shown[-1])

    def set_status(self, status):
        self._status = dict(status or {})
        if self.is_on() and self.signed_in():
            self.row.set_hint(status_text(self._status))

    def on_open(self):
        self.sync()
        if self.is_on():
            self.refresh_grants()

    # ── the switch ──
    def _on_toggle(self, on):
        if on:
            if not mini_prompt.ask(self.window(), ON_TITLE, ON_BODY, "Turn on", "Cancel", icon="sparkle",
                                   detail=ON_DETAIL):
                self.sync()
                return
            self.page.set_setting(meeting_cloud.SETTING, meeting_cloud.setting_value(self._cfg(), self._auth(), True))
            self.sync()
            self.refresh_grants()
            return
        if not mini_prompt.confirm(self.window(), OFF_TITLE, OFF_BODY, "Stop sharing", "Cancel", icon="trash"):
            self.sync()
            return
        self.page.set_setting(meeting_cloud.SETTING, meeting_cloud.setting_value(self._cfg(), self._auth(), False))
        self._set_grants([])
        self.sync()
        copy = self._copy_service()
        if copy is not None:
            self._bg.run(copy.turn_off, None)

    # ── the address ──
    def _copy(self):
        QGuiApplication.clipboard().setText(meeting_cloud.ADDRESS)
        self.copy_btn.setText("Copied")
        self._copied.start()

    # ── the assistants connected ──
    def refresh_grants(self):
        copy = self._copy_service()
        if copy is None or not self.signed_in():
            return

        def work():
            return copy.api.grants()
        self._bg.run(work, lambda grants, err: self._set_grants(grants) if err is None else None)

    def _set_grants(self, grants):
        for r in self._grant_rows:
            if r in self._rows:
                self._rows.remove(r)
            r.hide()
            r.setParent(None)
            r.deleteLater()
        self._grant_rows = []
        self._grants = list(grants or [])
        for g in self._grants:
            unlink = _link("Disconnect", muted=True)
            unlink.setAccessibleName("Disconnect %s" % g["name"])
            unlink.clicked.connect(lambda _=False, cid=g["client_id"]: self._disconnect(cid))
            row = self.add_row(SettingRow(g["name"], unlink, hint=connected_on(g.get("since"))))
            self._grant_rows.append(row)
        self.sync()

    def grant_rows(self):
        return list(self._grant_rows)

    def _disconnect(self, client_id):
        copy = self._copy_service()
        if copy is None:
            return
        self._set_grants([g for g in self._grants if g["client_id"] != client_id])

        def work():
            copy.api.revoke(client_id)
            return copy.api.grants()
        self._bg.run(work, lambda grants, err: self._set_grants(grants) if err is None else self.refresh_grants())
