"""The Meetings page's AI assistants card (ui/pages/ai_assistants_card.py): off at first, turning it on and off asks
first, the address with Copy, the assistants connected with Disconnect, a guest can't turn it on."""
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from tests_qt.conftest import make_stub_app


class FakeApi:
    def __init__(self):
        self.grants_list = [{"client_id": "c1", "name": "Claude", "since": "2026-11-28T10:00:00Z"},
                            {"client_id": "c2", "name": "ChatGPT", "since": "2026-11-27T10:00:00Z"}]
        self.revoked = []

    def grants(self):
        return list(self.grants_list)

    def revoke(self, cid):
        self.revoked.append(cid)
        self.grants_list = [g for g in self.grants_list if g["client_id"] != cid]


class FakeCopy:
    def __init__(self):
        self.api = FakeApi()
        self.status = {}
        self.turned_off = 0

    def turn_off(self):
        self.turned_off += 1
        return True


class Page:
    def __init__(self, app):
        self.app = app
        self.tracked = []

    def cfg(self):
        return self.app.cfg

    def set_setting(self, key, value):
        self.app.cfg[key] = value
        return True

    def track(self, event, props=None):
        self.tracked.append((event, props))


@pytest.fixture(autouse=True)
def _inline(monkeypatch):
    from ui.pages import meeting_views
    monkeypatch.setattr(meeting_views, "SYNC_BG", True)


def _card(qapp, tier="pro"):
    from ui.pages.ai_assistants_card import AiAssistantsCard
    app = make_stub_app(tier)
    app.auth.user_id = "u1" if tier != "guest" else None
    app.cloud_copy = FakeCopy()
    page = Page(app)
    card = AiAssistantsCard(page)
    card.show()
    QApplication.processEvents()
    return card, page, app


def test_off_at_first_and_turning_it_on_asks(qapp, monkeypatch):
    from ui.components import mini_prompt
    card, page, app = _card(qapp, "free")
    assert not card.toggle.isChecked() and card.toggle.isEnabled()
    assert card.row.hint_label.text().startswith("They can search and read")
    assert card.address_row.isHidden()
    asked = []
    monkeypatch.setattr(mini_prompt, "ask", lambda *a, **k: asked.append(a[1]) or False)
    card.toggle.click()
    assert asked == ["Share your meetings with AI assistants?"]
    assert not card.toggle.isChecked() and not app.cfg.get("ai_share")      # Cancel: nothing changed
    monkeypatch.setattr(mini_prompt, "ask", lambda *a, **k: True)
    card.toggle.click()
    assert app.cfg["ai_share"] == {"u1": True}
    assert card.toggle.isChecked() and not card.address_row.isHidden()
    assert [r.label.text() for r in card.grant_rows()] == ["Claude", "ChatGPT"]
    assert card.grant_rows()[0].hint_label.text() == "Connected 28 Nov"


def test_the_address_copies_and_the_status_shows(qapp, monkeypatch):
    card, page, app = _card(qapp)
    app.cfg["ai_share"] = {"u1": True}
    card.on_open()
    card.copy_btn.click()
    assert QGuiApplication.clipboard().text() == "https://gusan.aibuben.xyz/mcp"
    assert card.copy_btn.text() == "Copied"
    card.set_status({"state": "copying", "total": 42, "done": 12})
    assert card.row.hint_label.text() == "Copying 12 of 42…"
    card.set_status({"state": "ready", "total": 42, "done": 42, "shared": 42})
    assert card.row.hint_label.text() == "42 meetings shared · audio stays here"
    card.set_status({"state": "paused"})
    assert card.row.hint_label.text() == "Paused while Privacy mode is on"


def test_disconnect_one_assistant(qapp):
    card, page, app = _card(qapp)
    app.cfg["ai_share"] = {"u1": True}
    card.on_open()
    card.grant_rows()[0].control.click()
    assert app.cloud_copy.api.revoked == ["c1"]
    assert [r.label.text() for r in card.grant_rows()] == ["ChatGPT"]


def test_turning_it_off_asks_then_removes_everything(qapp, monkeypatch):
    from ui.components import mini_prompt
    card, page, app = _card(qapp)
    app.cfg["ai_share"] = {"u1": True}
    card.on_open()
    asked = []
    monkeypatch.setattr(mini_prompt, "confirm", lambda *a, **k: asked.append(a[1]) or False)
    card.toggle.click()
    assert asked == ["Stop sharing with AI assistants?"] and card.toggle.isChecked()
    assert app.cloud_copy.turned_off == 0
    monkeypatch.setattr(mini_prompt, "confirm", lambda *a, **k: True)
    card.toggle.click()
    assert app.cfg["ai_share"] == {} and not card.toggle.isChecked()
    assert app.cloud_copy.turned_off == 1
    assert card.address_row.isHidden() and card.grant_rows() == []


def test_a_guest_cannot_turn_it_on(qapp):
    card, _page, _app = _card(qapp, "guest")
    assert not card.toggle.isEnabled()
    assert card.row.hint_label.text() == "Sign in to use it."
