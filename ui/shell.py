"""Gusan main window: sidebar + one page at a time.

    win = MainWindow(main_app)          # cheap: no page is built yet
    win.open("settings", section="speech")
    win.current_route()                 # "settings"

Pages are built the first time they open, from a factory given to
register_page(), else the module ui/pages/<route>.py (its create(main_app)).
A few seconds after the window first shows, the pages of Home's tiles are built
quietly one at a time (PREBUILD), so their first open is as quick as the next
ones (founder 2026-11-14: "why is it taking time to go to those pages").
A page that fails to build (or has no module) shows an error card with Try
again and Copy details; the rest of the window keeps working. See
ui/pages/__init__.py for the optional page hooks (on_open, on_setting_changed,
refresh_account).

Closing the window only hides it: the tray app keeps running.

Hidden from screen shares (hide_from_share): when the Live Assistant is private and a Stop brings this window to
the front (AppController.open_meeting_after_live_stop), the window is kept out of screen shares and recordings
(ui/glass.py) BEFORE it is shown, so not one frame of the notes or the chat reaches a share. A slim bar says so and
has "Show" (one press lets a share see it again). It stays on while the window is open - going to another page
does not lift it, that would show more, not less - and is lifted when the window is closed to the tray, when the
Live Assistant's "Hide from screen share" is turned off, or by Show. The themed prompts opened over this window
(Rename, Delete, Clear chat ...) are windows of their own and are kept out too (ui/components/mini_prompt.py asks
this window); the system's Save dialog is not - it is not offered the meeting's name. Menus and tooltips are not
kept out (a known gap).
"""

import logging
import os
import traceback

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMainWindow, QScrollArea, QSizePolicy,
                               QStackedWidget, QVBoxLayout, QWidget)

import account_actions
from app_info import APP_NAME
from ui import glass, theme
from ui.components import Button, Card, IconTile, PageHeader, Sidebar, icons, label

logger = logging.getLogger("transcribe")

ROUTES = ("home", "dictation", "smart_actions", "meetings", "live_assistant", "audio_to_text",
          "settings", "account", "invite")

# Pages that moved: the old route opens its new place. The Dictionary is a
# section of Settings (ui/pages/settings.py), not a page of its own.
ROUTE_ALIASES = {"dictionary": ("settings", {"section": "dictionary"})}
# Built ahead of their first open, in the order of Home's tiles (a page takes 0.4-1 s to build: that was the wait
# on the first click after every start).
PREBUILD = ("dictation", "smart_actions", "meetings", "live_assistant", "audio_to_text")
PREBUILD_START_MS = 8000        # after the window first shows: once the start's own work is done (the speech model
                                # loads at 2.5 s, the update check and the sign-in run then - 2026-11-16 audit: built
                                # at 2.5 s, the pages added stutters to the busiest seconds of the start)
PREBUILD_STEP_MS = 1200         # between two pages, so the window answers in between
PREBUILD_BUSY_MS = 3000         # a take is being recorded: look again later (the pill must not stutter)


def prebuild_enabled():
    """Off under the test suites (Qt's offscreen platform) and with GUSAN_NO_PREBUILD set."""
    return not os.environ.get("GUSAN_NO_PREBUILD") and not os.environ.get("QT_QPA_PLATFORM", "").startswith("offscreen")

TITLES = {
    "home": "Welcome",
    "dictation": "Dictation",
    "smart_actions": "Smart Actions",
    "meetings": "Meetings",
    "live_assistant": "Live Assistant",
    "audio_to_text": "Convert audio to text",
    "settings": "Settings",
    "account": "Account & plan",
    "invite": "Invite friends",
}

DEFAULT_SIZE = (1280, 820)
MIN_SIZE = (960, 600)

_REGISTRY = {}


def register_page(route, factory):
    """Use ``factory(main_app) -> QWidget`` for ``route`` (overrides ui/pages/<route>.py)."""
    if route not in ROUTES:
        raise ValueError("unknown route %r" % route)
    _REGISTRY[route] = factory


def unregister_page(route):
    _REGISTRY.pop(route, None)


def _import_page_module(route):
    """ui/pages/<route>.py, or None when it doesn't exist. Plain import
    statements (not importlib strings) so PyInstaller bundles every page."""
    try:
        if route == "home":
            import ui.pages.home as mod
        elif route == "dictation":
            import ui.pages.dictation as mod
        elif route == "smart_actions":
            import ui.pages.smart_actions as mod
        elif route == "meetings":
            import ui.pages.meetings as mod
        elif route == "live_assistant":
            import ui.pages.live_assistant as mod
        elif route == "audio_to_text":
            import ui.pages.audio_to_text as mod
        elif route == "settings":
            import ui.pages.settings as mod
        elif route == "account":
            import ui.pages.account as mod
        elif route == "invite":
            import ui.pages.invite as mod
        else:
            return None
    except ModuleNotFoundError as e:
        if e.name in ("ui.pages." + route, "ui.pages"):
            return None                     # no such page module: error card
        raise                               # the page imports something missing: error card
    return mod


class PageMissing(RuntimeError):
    """``route`` has no ui/pages/<route>.py with a create(main_app)."""


def page_factory(route):
    """The factory that builds ``route``: registered, else the page module's
    create(). A route without one gets a factory that raises PageMissing, so
    the window shows its error card for it."""
    if route in _REGISTRY:
        return _REGISTRY[route]
    mod = _import_page_module(route)
    create = getattr(mod, "create", None) if mod is not None else None
    if callable(create):
        return create

    def missing(main_app, _r=route):
        raise PageMissing("no page module with create() for %r" % _r)
    return missing


def account_state(main_app):
    """(tier, first name) for the sidebar: tier is 'pro' | 'free' | 'guest'.

    A guest is always (``"guest"``, GUEST_NAME): whatever profile the session
    still holds (a super admin previewing Guest is signed in underneath) never
    reaches the sidebar, the Settings link or the greeting."""
    tier = account_actions.app_tier(main_app)
    if tier == "guest":
        return tier, account_actions.GUEST_NAME
    return tier, account_actions.first_name(main_app) or "Account"


def _call(main_app, method, *args, **kwargs):
    fn = getattr(main_app, method, None)
    if not callable(fn):
        logger.debug("main_app has no %s()", method)
        return None
    try:
        return fn(*args, **kwargs)
    except Exception:
        logger.warning("%s() failed", method, exc_info=True)
        return None


class ErrorPage(QWidget):
    """'This page couldn't open.' with Try again and Copy details."""

    def __init__(self, route, details, on_retry, parent=None):
        super().__init__(parent)
        self.route = route
        self.details = details
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(PageHeader(TITLES.get(route, route), parent=self))
        body = QVBoxLayout()
        body.setContentsMargins(32, 0, 32, 28)
        card = Card(self)
        row = QHBoxLayout()
        row.setSpacing(14)
        row.addWidget(IconTile("alert", color="red-tx", bg="red-sub", parent=card), 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(label("This page couldn't open.", "h3", card))
        col.addWidget(label("Try again. If it keeps happening, send us the details.", "muted", card, wrap=True))
        row.addLayout(col, 1)
        self.retry_button = Button("Try again", "primary", "s", parent=card)
        self.retry_button.clicked.connect(lambda _=False: on_retry())
        self.copy_button = Button("Copy details", "secondary", "s", icon="copy", parent=card)
        self.copy_button.clicked.connect(self._copy)
        row.addWidget(self.copy_button, 0, Qt.AlignVCenter)
        row.addWidget(self.retry_button, 0, Qt.AlignVCenter)
        card.add(row)
        body.addWidget(card)
        body.addStretch(1)
        lay.addLayout(body, 1)

    def _copy(self):
        try:
            QGuiApplication.clipboard().setText(self.details)
            self.copy_button.setText("Copied")
        except Exception:
            logger.debug("copy failed", exc_info=True)


SHARE_BAR_TEXT = "Hidden on screen share while the Live Assistant is private."
SHARE_BAR_TIP = ("Gusan hides this window from screen shares while the Live Assistant is private. "
                 "Your own screenshots and recordings of it stay blank too. Press Show to let a share see it.")


class MainWindow(QMainWindow):
    share_hidden_changed = Signal(bool)      # the window went out of / came back into screen shares

    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.app = main_app
        self._pages = {}            # route -> page widget
        self._holders = {}          # route -> the widget in the stack (scroll area or page)
        self._route = None
        self._share_hidden = False
        self.setWindowTitle(APP_NAME)
        theme.apply(self)
        from ui.components import avatars
        avatars.set_choice((getattr(main_app, "cfg", None) or {}).get("avatar"))     # every avatar shows their pick
        self.setMinimumSize(*MIN_SIZE)
        self.resize(*DEFAULT_SIZE)

        root = QWidget(self)
        root.setProperty("gusan", "root")
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.sidebar = Sidebar(root)
        self.sidebar.navigate.connect(self._on_sidebar)
        self.sidebar.upgrade.connect(self._on_upgrade)
        self.sidebar.sign_in.connect(self._on_sign_in)
        self.sidebar.account.connect(lambda: self.open("account"))
        h.addWidget(self.sidebar)
        self.stack = QStackedWidget(root)
        self.stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        column = QWidget(root)
        col = QVBoxLayout(column)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self._share_bar = self._build_share_bar(column)
        col.addWidget(self._share_bar)
        col.addWidget(self.stack, 1)
        h.addWidget(column, 1)
        self.setCentralWidget(root)
        # Invite friends: the sidebar entry's dots follow the program's state (ui/invite_hub.py; its cache is read
        # on a worker, the server is asked a few seconds after a sign-in is known).
        self.invites = None
        try:
            from ui import invite_hub
            self.invites = invite_hub.hub(main_app)
            if self.invites is not None:
                self.invites.attach_window(self)
                self.invites.changed.connect(self._sync_invite)
        except Exception:
            logger.warning("Invite friends unavailable", exc_info=True)
        self.refresh_account()

    def _build_share_bar(self, parent):
        bar = QFrame(parent)
        bar.setObjectName("shareBar")
        theme.sheet(bar, "QFrame#shareBar { background: @ok-sub; border: none; border-bottom: 1px solid @ok-line; }")
        bar.setAccessibleName("Hidden on screen share")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(32, 6, 24, 6)
        lay.setSpacing(8)
        ic = QLabel(bar)
        ic.setPixmap(icons.pixmap("incognito", 15, "ok-tx", sw=2))
        ic.setFixedSize(15, 15)
        lay.addWidget(ic)
        text = label(SHARE_BAR_TEXT, "muted", bar)
        theme.sheet(text, "color: @ok-tx; background: transparent;")
        text.setToolTip(theme.plain_tip(SHARE_BAR_TIP))
        lay.addWidget(text)
        lay.addStretch(1)
        self.share_show_btn = Button("Show", "link", "s", parent=bar)
        self.share_show_btn.setAccessibleName("Show this window on screen share")
        self.share_show_btn.setToolTip(theme.plain_tip(SHARE_BAR_TIP))
        self.share_show_btn.clicked.connect(lambda: self.hide_from_share(False))
        lay.addWidget(self.share_show_btn)
        bar.hide()
        return bar

    # ── screen share ──
    @property
    def hidden_from_share(self):
        """True while the OS keeps this window out of screen shares and recordings (hide_from_share)."""
        return self._share_hidden

    def hide_from_share(self, on=True):
        """Keep this window out of screen shares and recordings (``on``) or let them see it again. Returns whether
        it is hidden now: True only when the OS confirmed it (ui/glass.py - Windows 10 2004+; never claimed
        otherwise). Called BEFORE the window is shown (its native window is made here, hidden), so nothing
        of it ever reaches a share. Never persisted: a restart is always normal."""
        hidden = False
        if on:
            try:
                self.winId()                         # the native window, before it is shown
                hidden = bool(glass.exclude_from_capture(self, True))
            except Exception:
                logger.debug("hiding the window from screen share failed", exc_info=True)
        elif self._share_hidden:
            try:
                glass.exclude_from_capture(self, False)
            except Exception:
                logger.debug("showing the window to screen share failed", exc_info=True)
        if hidden != self._share_hidden:
            self._share_hidden = hidden
            self._share_bar.setVisible(hidden)
            self.share_hidden_changed.emit(hidden)
        return hidden

    # ── routing ──
    def current_route(self):
        return self._route

    def page(self, route):
        """The built page widget for ``route`` (None until it has opened once)."""
        return self._pages.get(route)

    def pages(self):
        return dict(self._pages)

    def open(self, route, **opts):
        """Show ``route`` (building it the first time) and return its page."""
        alias = ROUTE_ALIASES.get(route)
        if alias is not None:
            route, extra = alias
            opts = dict(extra, **opts)
        if route not in ROUTES:
            logger.warning("Unknown page %r - opening home", route)
            route = "home"
        if route not in self._pages:
            self._build(route)
        page = self._pages[route]
        self.stack.setCurrentWidget(self._holders[route])
        changed = route != self._route
        self._route = route
        self.sidebar.set_active(route)
        hook = getattr(page, "on_open", None)
        if callable(hook):
            try:
                hook(**opts)
            except Exception:
                logger.warning("%s.on_open failed", route, exc_info=True)
        if changed:
            _call(self.app, "track", "settings_tab_opened", {"tab": route})
        return page

    def _on_sidebar(self, route):
        """A sidebar click. On the page already shown it first takes that page back to its start, like a tab bar (a
        meeting open on Meetings -> the list of meetings): the page's on_reselect()."""
        if route == self._route:
            hook = getattr(self._pages.get(route), "on_reselect", None)
            if callable(hook):
                try:
                    hook()
                except Exception:
                    logger.warning("%s.on_reselect failed", route, exc_info=True)
        return self.open(route)

    def reload(self, route):
        """Throw away ``route``'s page and build it again (the error card's Try again)."""
        holder = self._holders.pop(route, None)
        self._pages.pop(route, None)
        if holder is not None:
            self.stack.removeWidget(holder)
            holder.deleteLater()
        if self._route == route:
            self._route = None
            return self.open(route)
        return None

    def _build(self, route):
        try:
            page = page_factory(route)(self.app)
            if not isinstance(page, QWidget):
                raise TypeError("page factory for %r returned %r, not a QWidget" % (route, page))
        except Exception:
            details = "Gusan page: %s\n\n%s" % (route, traceback.format_exc())
            logger.error("Page %s failed to build:\n%s", route, details)
            page = ErrorPage(route, details, lambda r=route: self.reload(r))
        if page.property("gusan") is None:
            page.setProperty("gusan", "page")
        if getattr(page, "wants_scroll", True):
            holder = QScrollArea()
            holder.setProperty("gusan", "scroll")
            holder.setWidgetResizable(True)
            holder.setFrameShape(QScrollArea.NoFrame)
            holder.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            holder.viewport().setAutoFillBackground(False)
            holder.setWidget(page)
        else:
            holder = page
        self.stack.addWidget(holder)
        self._pages[route] = page
        self._holders[route] = holder

    # ── account / settings fan-out ──
    def refresh_account(self):
        """Plan badge + name in the sidebar, then every built page's refresh_account()."""
        try:
            tier, name = account_state(self.app)
            badge = ""
            if tier == "pro":
                try:
                    badge = account_actions.invite_badge(getattr(self.app, "auth", None))
                except Exception:
                    badge = ""
            self.sidebar.set_account(tier, name, badge)
        except Exception:
            logger.warning("Sidebar account refresh failed", exc_info=True)
        if self.invites is not None:
            try:
                self.invites.on_auth_changed()          # a new account: its own invite state (cheap otherwise)
            except Exception:
                logger.debug("invite refresh failed", exc_info=True)
            self._sync_invite()
        for route, page in list(self._pages.items()):
            hook = getattr(page, "refresh_account", None)
            if callable(hook):
                try:
                    hook()
                except Exception:
                    logger.warning("%s.refresh_account failed", route, exc_info=True)

    def _sync_invite(self):
        """The sidebar's invite entry: three progress dots, or READY when a free month is waiting."""
        hub = self.invites
        if hub is None:
            return
        try:
            st = hub.sidebar_state()
            self.sidebar.set_invite(st["counted"], st["progress"], st["ready"], st["known"], st["visible"])
        except RuntimeError:
            pass                                        # the window is going away
        except Exception:
            logger.debug("invite sidebar sync failed", exc_info=True)

    def on_setting_changed(self, key):
        """AppController.sig_setting_changed lands here; every built page hears it."""
        if key == "avatar":
            from ui.components import avatars
            avatars.set_choice((getattr(self.app, "cfg", None) or {}).get("avatar"))
        if key == "live_assist_private" and self._share_hidden:
            cfg = getattr(self.app, "cfg", None) or {}
            if not cfg.get("live_assist_private", True):
                self.hide_from_share(False)          # the user turned "Hide from screen share" off
        for route, page in list(self._pages.items()):
            hook = getattr(page, "on_setting_changed", None)
            if callable(hook):
                try:
                    hook(key)
                except Exception:
                    logger.warning("%s.on_setting_changed(%s) failed", route, key, exc_info=True)

    def _on_upgrade(self):
        _call(self.app, "_pro_upsell")

    def _on_sign_in(self):
        """A guest's "Sign in / Sign up": the sign-in sheet (signed in already: Account & plan)."""
        _call(self.app, "show_auth_gate")

    # ── window ──
    def showEvent(self, event):
        super().showEvent(event)
        try:
            from ui.winfit import settle_on_screen
            settle_on_screen(self)
        except Exception:
            logger.debug("fit on screen failed", exc_info=True)
        if self.invites is not None:
            try:
                self.invites.refresh_if_stale()          # a worker; at most every 30 min
            except Exception:
                logger.debug("invite refresh failed", exc_info=True)
        if not getattr(self, "_prebuild_started", False) and prebuild_enabled():
            self._prebuild_started = True
            QTimer.singleShot(PREBUILD_START_MS, self._prebuild_next)

    # ── pages built ahead of their first open ──
    def _prebuild_busy(self):
        """A dictation or Smart Action is being recorded: building a page now would freeze the pill for a moment."""
        app = self.app
        try:
            if getattr(app, "is_rec", False) is True:
                return True
            return getattr(getattr(app, "recorder", None), "recording", False) is True
        except Exception:
            return False

    def _prebuild_next(self):
        """Build the next page of PREBUILD nobody opened yet (hidden, like a first open would build it) and come
        back for the one after. Never while a take is recorded, never once the app quits."""
        if getattr(self.app, "_quitting", False) is True:
            return
        route = next((r for r in PREBUILD if r in ROUTES and r not in self._pages), None)
        if route is None:
            return
        if self._prebuild_busy():
            QTimer.singleShot(PREBUILD_BUSY_MS, self._prebuild_next)
            return
        self._build(route)
        QTimer.singleShot(PREBUILD_STEP_MS, self._prebuild_next)

    def closeEvent(self, event):
        # The app lives in the tray: closing the window only hides it - but
        # not while the app quits (AppController.quit_app). Qt then closes
        # every window and stops at the first that refuses: a refusal here
        # left another open window (the Live Assistant card) up, and Qt
        # cancelled the quit.
        if getattr(self.app, "_quitting", False) is True:
            event.accept()
            return
        event.ignore()
        self.hide_from_share(False)                  # shown again from the tray it is a normal window
        self.hide()
