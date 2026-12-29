"""Every language picker of the app is built from one table (speech_langs.NAMES)."""
import live_context
import main
import speech_langs as sl
from ui.pages import dictation, home, live_assistant, meeting_views, transcript_view


def test_every_picker_offers_every_language():
    names = list(sl.NAMES.items())
    for rows in (dictation.LANGUAGES, live_assistant.CALL_LANGS, meeting_views.LANGS, transcript_view.LANGUAGES,
                 home.LANG_NAMES.items(), main.LANG_NAMES.items()):
        rows = list(rows)
        assert [c for c, _n in rows[:2]] == ["auto", "multi"]
        assert rows[2:] == names
    assert list(live_assistant.ANSWER_LANGS) == [("", "Same as the call")] + names
    assert list(dictation.MIX_LANGUAGES) == names
    for code, name in names:
        assert live_context._LANG_NAMES[code] == name
