"""The saved meeting's AI notes and its name, edited where they are read (ui/pages/meeting_views.py: NotesEditor,
NotesView.begin_edit / end_edit, EditableTitle / TitleField), offscreen.

A click in the notes puts the cursor there; what is typed is saved on its own into notes.md in the Markdown it had
(every block nobody changed keeps its own lines, the action items keep their owner and due), the boxes still tick
after an edit, and Esc, a click outside the notes, another tab, another meeting or a reload save it first. The notes
can't be edited while they are being written, and "Rewrite notes" asks before it replaces edited ones. The name:
a click edits it, Enter or leaving saves, Esc gives up, an empty name is never saved."""
import json

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import rich_text
from tests_qt.test_page_meetings import (NOTES, FakeSession, _meeting, _open, _wait_for,  # noqa: F401 (fixtures)
                                         meetings_root, shell)


@pytest.fixture(autouse=True)
def _inline_bg(monkeypatch):
    from ui.pages import meeting_views
    monkeypatch.setattr(meeting_views, "SYNC_BG", True)


def _shown(shell, meetings_root, notes=NOTES, session=None, name="20261008_143000", title="Budget"):
    folder = _meeting(meetings_root, name, title, notes=notes)
    extra = {"meeting_session": session} if session is not None else {}
    win, app = shell("pro", **extra)
    win.resize(1180, 820)
    win.show()
    page = _open(win, meeting=str(folder))
    QApplication.processEvents()
    return win, page, page.notes_view, folder


def _notes(folder):
    return (folder / "notes.md").read_text(encoding="utf-8")


def _meta(folder):
    return json.loads((folder / "meta.json").read_text(encoding="utf-8"))


def _click_text(nv, text):
    """A click on the notes' block that reads ``text`` (in its text, a little in from its start)."""
    for _top, lb, kind in nv.doc.blocks:
        if lb is not None and text in (lb.text() or ""):
            QTest.mouseClick(lb, Qt.LeftButton, Qt.NoModifier, QPoint(6, 8))
            QApplication.processEvents()
            return kind
    raise AssertionError("no block reads %r" % text)


def _end_of(ed, text):
    """The editor's cursor at the end of the block that reads ``text``."""
    b = ed.document().begin()
    while b.isValid():
        if text in b.text():
            c = QTextCursor(b)
            c.movePosition(QTextCursor.EndOfBlock)
            ed.setTextCursor(c)
            return b
        b = b.next()
    raise AssertionError("no block reads %r" % text)


def _edit_bullet(nv, folder):
    """Click the Decisions bullet, add " Confirmed." at its end."""
    assert _click_text(nv, "Launch on 14 October.") == "bullet"
    assert nv.is_editing()
    ed = nv.notes_edit
    _end_of(ed, "Launch on 14 October.")
    QTest.keyClicks(ed, " Confirmed.")
    return NOTES.replace("- Launch on 14 October.", "- Launch on 14 October. Confirmed.")


# ── the labels ───────────────────────────────────────────────────────────────
def test_the_tab_and_its_copy_say_ai_notes(shell, meetings_root):
    _win, _page, nv, _folder = _shown(shell, meetings_root)
    assert [b.text() for b in nv.tabs.buttons()] == ["AI notes", "Transcript", "My notes"]
    assert nv.COPY_LABELS[0] == "Copy AI notes"
    assert nv.copy_btn.accessibleName() == "Copy AI notes"
    assert nv.notes_edit.accessibleName() == "AI notes"
    assert nv.title_edit.accessibleName() == "Meeting name"


# ── editing the AI notes ─────────────────────────────────────────────────────
def test_a_click_edits_the_notes_and_they_save_on_their_own(shell, meetings_root):
    _win, _page, nv, folder = _shown(shell, meetings_root)
    assert nv.doc.editable and not nv.is_editing()
    expected = _edit_bullet(nv, folder)
    assert nv.notes_edit.isVisible() and not nv.doc.body.isVisible()
    assert nv.edit_hint.isVisible() and nv.edit_hint.text() == "Editing"
    assert nv._ai_save.isActive()                                       # the short timer, as My notes
    assert _wait_for(lambda: _notes(folder) == expected, 4.0)
    assert nv.edit_hint.text() == "Editing · saved"
    assert nv.is_editing()                                              # saving never ends the editing
    # the same structure: every block nobody touched is still there, word for word
    assert [k for k, _d in rich_text.parse_notes(_notes(folder), sections=True)] == \
        [k for k, _d in rich_text.parse_notes(NOTES, sections=True)]
    assert _meta(folder).get("notes_edited")                            # (Rewrite notes asks for these)
    assert nv.data["notes"] == expected                                 # Copy / Export / the chat read these


def test_the_notes_never_show_a_markdown_mark_while_edited(shell, meetings_root):
    _win, _page, nv, _folder = _shown(shell, meetings_root)
    _click_text(nv, "Live Assistant launches")
    text = nv.notes_edit.toPlainText()
    for mark in ("##", "- [ ]", "(Owner:", "Due:", "**"):
        assert mark not in text
    assert "Summary" in text and "Fix speaker-label drift" in text and "by Wed" in text


def test_esc_saves_and_shows_the_notes_again(shell, meetings_root):
    _win, _page, nv, folder = _shown(shell, meetings_root)
    expected = _edit_bullet(nv, folder)
    QTest.keyClick(nv.notes_edit, Qt.Key_Escape)
    assert not nv.is_editing()
    assert _notes(folder) == expected                                   # saved at once, not after the timer
    assert not nv.notes_edit.isVisible() and nv.doc.body.isVisible() and not nv.edit_hint.isVisible()
    assert any(lb is not None and "Confirmed." in lb.text() for _t, lb, _k in nv.doc.blocks)


@pytest.mark.parametrize("how", ["outside", "tab", "reload", "another meeting", "page hidden"])
def test_leaving_the_notes_saves_what_was_typed(shell, meetings_root, how):
    win, page, nv, folder = _shown(shell, meetings_root)
    other = _meeting(meetings_root, "20261009_100000", "Other")
    expected = _edit_bullet(nv, folder)
    assert nv._ai_save.isActive()                                       # nothing written yet
    if how == "outside":
        QTest.mouseClick(nv.people_card, Qt.LeftButton, Qt.NoModifier, QPoint(10, 10))
    elif how == "tab":
        nv.tabs.set_index(1, emit=True)
    elif how == "reload":
        page.open_notes(str(folder))
    elif how == "another meeting":
        page.open_notes(str(other))
    else:
        win.open("settings")
    QApplication.processEvents()
    assert not nv.is_editing()
    assert _notes(folder) == expected
    assert _notes(other) == NOTES                                       # (never written into the next meeting)


def test_the_cursor_lands_where_the_click_was(shell, meetings_root):
    _win, _page, nv, _folder = _shown(shell, meetings_root)
    lb = next(lb for _t, lb, _k in nv.doc.blocks if lb is not None and "Launch on 14 October." in lb.text())
    x = lb.fontMetrics().horizontalAdvance("Launch on 14 ") + 1      # just after "14 "
    QTest.mouseClick(lb, Qt.LeftButton, Qt.NoModifier, QPoint(x, 11))
    c = nv.notes_edit.textCursor()
    assert c.block().text() == "Launch on 14 October."
    assert abs(c.positionInBlock() - len("Launch on 14 ")) <= 1


def test_the_wheel_is_the_pages_while_the_notes_are_edited(shell, meetings_root):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QWheelEvent
    long_notes = NOTES + "\n## Discussion\n" + "\n".join("- Point number %d about the launch." % i for i in range(60)) + "\n"
    _win, _page, nv, _folder = _shown(shell, meetings_root, notes=long_notes)
    _click_text(nv, "Launch on 14 October.")
    bar = nv.notes_scroll.verticalScrollBar()
    assert bar.maximum() > 0
    before = bar.value()
    vp = nv.notes_edit.viewport()
    pos = QPointF(vp.width() / 2, 20)
    ev = QWheelEvent(pos, vp.mapToGlobal(pos), QPoint(0, 0), QPoint(0, -240), Qt.NoButton, Qt.NoModifier,
                     Qt.NoScrollPhase, False)
    QApplication.sendEvent(vp, ev)
    # The editor never scrolls itself: it lets the wheel go, and Qt hands a real (spontaneous) wheel event on to the
    # notes' scroll area (a sent one, as here, is not handed on).
    assert not ev.isAccepted() and nv.notes_edit.verticalScrollBar().value() == 0
    assert bar.value() == before and nv.is_editing()


def test_a_theme_switch_keeps_the_editing(shell, meetings_root):
    from ui import theme
    _win, _page, nv, folder = _shown(shell, meetings_root)
    expected = _edit_bullet(nv, folder)
    before = theme.scheme()
    try:
        theme.switch("light" if before == "dark" else "dark")
        QApplication.processEvents()
        assert nv.is_editing() and nv.notes_edit.isVisible() and "Confirmed." in nv.notes_edit.toPlainText()
        assert not nv.notes_edit.grab().isNull()                        # the boxes, dots and faces drawn in this look
    finally:
        theme.switch(before)
    QTest.keyClick(nv.notes_edit, Qt.Key_Escape)
    assert _notes(folder) == expected


def test_a_click_inside_the_notes_card_keeps_editing(shell, meetings_root):
    _win, _page, nv, folder = _shown(shell, meetings_root)
    _edit_bullet(nv, folder)
    ed = nv.notes_edit
    b = _end_of(ed, "Smart Actions on by default?")
    r = ed.cursorRect()
    QTest.mouseClick(ed.viewport(), Qt.LeftButton, Qt.NoModifier, r.center())
    assert nv.is_editing() and ed.textCursor().block().blockNumber() == b.blockNumber()


def test_the_boxes_tick_after_an_edit(shell, meetings_root):
    _win, _page, nv, folder = _shown(shell, meetings_root)
    expected = _edit_bullet(nv, folder)
    QTest.keyClick(nv.notes_edit, Qt.Key_Escape)
    nv.doc.tasks[0].box.click()                                         # read again, the first box ticked
    ticked = expected.replace("- [ ] Fix speaker-label drift", "- [x] Fix speaker-label drift")
    assert _notes(folder) == ticked
    assert nv.notes_edited()                                            # still the person's notes
    # ... and ticked while they are edited: a click on the second box
    _click_text(nv, "Launch on 14 October.")
    ed = nv.notes_edit
    b = _end_of(ed, "Confirm the date with marketing")
    QTest.mouseClick(ed.viewport(), Qt.LeftButton, Qt.NoModifier, ed.box_rect(b).center().toPoint())
    QTest.keyClick(ed, Qt.Key_Escape)
    both = ticked.replace("- [ ] Confirm the date", "- [x] Confirm the date")
    assert _notes(folder) == both
    assert [t.box.isChecked() for t in nv.doc.tasks] == [True, True]


def test_an_action_item_keeps_its_owner_and_due_when_its_words_change(shell, meetings_root):
    _win, _page, nv, folder = _shown(shell, meetings_root)
    _click_text(nv, "Launch on 14 October.")
    ed = nv.notes_edit
    b = _end_of(ed, "Fix speaker-label drift")
    c = QTextCursor(b)
    c.movePosition(QTextCursor.StartOfBlock)
    text = b.text()
    c.setPosition(b.position() + text.index("drift") + len("drift"))
    ed.setTextCursor(c)
    QTest.keyClicks(ed, " in long calls")
    QTest.keyClick(ed, Qt.Key_Escape)
    assert "- [ ] Fix speaker-label drift in long calls (Owner: David, Due: Wed)\n" in _notes(folder)


def test_new_lines_and_bold_are_real_formatting(shell, meetings_root):
    _win, _page, nv, folder = _shown(shell, meetings_root)
    _click_text(nv, "Launch on 14 October.")
    ed = nv.notes_edit
    _end_of(ed, "Launch on 14 October.")
    QTest.keyClick(ed, Qt.Key_Return)                                   # a new bullet under it
    assert ed.kind(ed.textCursor().block()) == "bullet"
    QTest.keyClicks(ed, "Budget ")
    QTest.keyClick(ed, Qt.Key_B, Qt.ControlModifier)
    QTest.keyClicks(ed, "approved")
    QTest.keyClick(ed, Qt.Key_B, Qt.ControlModifier)
    _end_of(ed, "Live Assistant launches on 14 October.")
    QTest.keyClick(ed, Qt.Key_Return)                                   # after a paragraph: a paragraph
    QTest.keyClicks(ed, "Everyone agreed.")
    QTest.keyClick(ed, Qt.Key_Escape)
    md = _notes(folder)
    assert "- Launch on 14 October.\n- Budget **approved**\n" in md
    assert "Live Assistant launches on 14 October.\n\nEveryone agreed.\n\n## Decisions" in md
    kinds = [k for k, _d in rich_text.parse_notes(md, sections=True)]
    assert kinds.count("bullet") == 3 and kinds.count("task") == 2 and kinds.count("head") == 4


def test_notes_nobody_changed_are_written_back_as_they_were():
    """What the reader hides (a section with nothing in it) and the notes' own marks stay, block by block."""
    from ui.pages.meeting_views import NotesEditor
    md = ("## Summary\nTalked about the launch.\n\n## Decisions\nNone.\n\n## Action items\n"
          "* [ ] Ship it (Owner: Anna)\n1. First step\n\n> A quote\n")
    ed = NotesEditor()
    ed.load(md)
    assert ed.to_markdown() == md
    _end_of(ed, "Talked about the launch.")
    ed.textCursor().insertText(" Twice.")
    assert ed.to_markdown() == md.replace("launch.", "launch. Twice.")
    ed.deleteLater()


def test_the_notes_cant_be_edited_while_they_are_written(shell, meetings_root):
    session = FakeSession("processing")
    session._rewrite_only = True
    win, page, nv, folder = _shown(shell, meetings_root, session=session)
    session.meeting_dir = str(folder)
    nv.render()
    assert not nv.doc.editable
    _click_text(nv, "Launch on 14 October.")
    assert not nv.is_editing() and not nv.begin_edit(0)
    # Being edited when a rewrite starts: what was typed is saved, and the page shows what comes.
    session.phase, session.meeting_dir = "idle", None
    nv.render()
    expected = _edit_bullet(nv, folder)
    session.phase, session.meeting_dir = "processing", str(folder)
    nv.render_keeping_view()                                            # e.g. the "Writing notes…" banner's tick
    assert not nv.is_editing()
    assert _notes(folder) == expected


def test_new_speaker_names_keep_the_editing_going(shell, meetings_root):
    _win, _page, nv, folder = _shown(shell, meetings_root)
    expected = _edit_bullet(nv, folder)
    nv.reload(keep_view=True)                                           # the speaker pass ended meanwhile
    assert nv.is_editing() and "Confirmed." in nv.notes_edit.toPlainText()
    assert _notes(folder) == expected                                   # (written before it was read again)
    QTest.keyClicks(nv.notes_edit, "!")
    QTest.keyClick(nv.notes_edit, Qt.Key_Escape)
    assert _notes(folder) == expected.replace("Confirmed.", "Confirmed.!")


def test_rewrite_asks_before_it_replaces_edited_notes(shell, meetings_root, monkeypatch):
    from ui.components import mini_prompt
    session = FakeSession("idle")
    _win, _page, nv, folder = _shown(shell, meetings_root, session=session)
    asked = []
    answer = [False]
    monkeypatch.setattr(mini_prompt, "confirm", lambda *a, **k: asked.append(a[1]) or answer[0])
    nv.rewrite_notes()                                                  # Gusan's own notes: no question
    assert asked == [] and session.calls[-1][0] == "retry_notes"
    session.calls.clear()
    _edit_bullet(nv, folder)
    nv.rewrite_notes()                                                  # (ends the editing, saved first)
    assert not nv.is_editing() and "Confirmed." in _notes(folder)
    assert asked == ["Replace your edits?"] and session.calls == []     # Cancel: the edits stay
    answer[0] = True
    nv.rewrite_notes()
    assert asked == ["Replace your edits?"] * 2 and session.calls[-1][0] == "retry_notes"


# ── the meeting's name ───────────────────────────────────────────────────────
def _click_title(nv):
    QTest.mouseClick(nv.title_label, Qt.LeftButton, Qt.NoModifier, QPoint(12, 17))
    QApplication.processEvents()
    assert nv.title_edit.isVisible() and not nv.title_label.isVisible()
    assert nv.title_edit.text() == "Budget" and nv.title_edit.font().pointSizeF() == nv.title_label.font().pointSizeF()


def test_a_click_on_the_name_edits_it_and_enter_saves(shell, meetings_root):
    _win, page, nv, folder = _shown(shell, meetings_root)
    _click_title(nv)
    nv.title_edit.selectAll()
    QTest.keyClicks(nv.title_edit, "Budget  review ")
    QTest.keyClick(nv.title_edit, Qt.Key_Return)
    assert not nv.title_edit.isVisible() and nv.title_label.isVisible()
    assert nv.title_label.text() == "Budget review"
    assert _meta(folder)["title"] == "Budget review"


def test_esc_or_an_empty_name_changes_nothing(shell, meetings_root):
    _win, _page, nv, folder = _shown(shell, meetings_root)
    _click_title(nv)
    nv.title_edit.selectAll()
    QTest.keyClicks(nv.title_edit, "Something else")
    QTest.keyClick(nv.title_edit, Qt.Key_Escape)
    assert not nv.title_edit.isVisible() and nv.title_label.text() == "Budget"
    _click_title(nv)
    nv.title_edit.selectAll()
    QTest.keyClick(nv.title_edit, Qt.Key_Backspace)
    QTest.keyClick(nv.title_edit, Qt.Key_Return)
    assert not nv.title_edit.isVisible() and nv.title_label.text() == "Budget"
    assert _meta(folder)["title"] == "Budget"


def test_leaving_the_name_saves_it(shell, meetings_root):
    _win, page, nv, folder = _shown(shell, meetings_root)
    other = _meeting(meetings_root, "20261009_100000", "Other")
    _click_title(nv)
    nv.title_edit.selectAll()
    QTest.keyClicks(nv.title_edit, "Budget plan")
    page.open_notes(str(other))                                         # another meeting: this one keeps its new name
    QApplication.processEvents()
    assert _meta(folder)["title"] == "Budget plan" and _meta(other)["title"] == "Other"
    assert not nv.title_edit.isVisible()


def test_more_rename_still_renames(shell, meetings_root, monkeypatch):
    from ui.components import mini_prompt
    _win, _page, nv, folder = _shown(shell, meetings_root)
    monkeypatch.setattr(mini_prompt, "ask_text", lambda *a, **k: "Planning")
    nv.act_rename.trigger()
    assert nv.title_label.text() == "Planning" and _meta(folder)["title"] == "Planning"
