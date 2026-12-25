"""The managed Smart Actions proxy with the fast DeepSeek switched on (supabase/functions/smart-action): it leads Smart
Actions, Live Assistant answers and meeting notes, and decides - while the answer is already being written - whether a
request needs the web. The real source runs under Node, as in tests/test_smart_action_routes.py."""
import datetime
import json
import re
import subprocess

import pytest

import action_api
import smart_prompt
from tests.test_smart_action_routes import (FULL_ENV, HARNESS, SOURCE, STUB_ANTHROPIC, STUB_SUPABASE, _node_can_strip_types)

FAST_TOKEN = "wk-fast.ws-fast-0001"
ENV = dict(FULL_ENV, **{"DEEPSEEK_FAST_URL": "https://fast.test", "DEEPSEEK_4.1_FLASH_LLM_FAST": FAST_TOKEN, "Linkup_web": "linkup-key-0001"})
PAGES = {"results": [{"type": "text", "name": "Example", "url": "https://example.com/news", "content": "facts"}]}


def live(question, heard="Them: hello there"):
    return "Conversation (latest part):\n" + heard + ("\n\nUser's question: " + question if question else "")


def smart(said, **kw):
    return dict(body=dict(mode="smart_auto", stream=True, max_tokens=1000, messages=action_api.build_messages(said, "smart_auto"), web_query=said, **kw))


def asks(mode, content, question="", **kw):
    return dict(body=dict(mode=mode, stream=True, max_tokens=1000, messages=[{"role": "system", "content": "Answer."}, {"role": "user", "content": content}],
                          web_query=question, **kw))


def said(decision, **fast):
    return {"fast": [dict(decision=decision, **fast)], "linkup": [{}]}


TODAY = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=1)).date().isoformat()    # (east of London, late in the evening)
SELECTION = "<selected_text>\nDoctolib\n</selected_text>\n<instruction>Who is their CEO?</instruction>"
REQUESTS = {
    "smart": smart("Write to Anna."),
    "smart_whole": dict(body=dict(smart("Write to Anna.")["body"], stream=False)),
    "live": asks("live_assist", live("What now?")),
    "notes": dict(body=dict(mode="meeting_notes", stream=True, max_tokens=5000, messages=[{"role": "user", "content": "transcript"}])),
    "title": dict(body=dict(mode="meeting_notes", stream=False, max_tokens=160, messages=[{"role": "user", "content": "notes"}])),
    "interpret": dict(body=dict(mode="interpret", text="hello", target_lang="fr")),
    "recap": dict(body=dict(stream=False, max_tokens=200, messages=[{"role": "user", "content": "recap"}])),
    "down": dict(smart("Write to Anna."), behave={"fast": [{"status": 503}]}),
    "picked": smart("Write to Anna.", model="openai"),
    "no_need": dict(smart("Tell Anna the web team is online today.", web_search=True), behave=said("NO")),
    "need": dict(smart("Write a post about last night's match.", web_search=True), behave=said("WEB: match result 23 December")),
    "need_picked": dict(smart("Write a post about last night's match.", web_search=True, model="openai"), behave=said("WEB: match result")),
    "off": smart("Write a post about last night's match.", web_search=False),
    "asked": dict(smart("Search the web for Acme prices", web_search=True), behave=said("NO")),
    "search_down": dict(smart("Write a post about last night's match.", web_search=True), behave={"fast": [{"decision": "WEB: match"}], "linkup": [{"status": 500}]}),
    "check_late": dict(smart("Write a post about last night's match.", web_search=True), behave={"fast": [{"check_stall": True}]}),
    "check_late_words": dict(smart("What is the current price of gold?", web_search=True), behave={"fast": [{"check_stall": True}], "linkup": [{}]}),
    "check_odd": dict(smart("Write to Anna.", web_search=True), behave=said("Sure! Here is")),
    "selection": dict(asks("smart_auto", SELECTION, SELECTION, web_search=True), behave=said("WEB: Doctolib CEO")),
    "live_no_words": dict(asks("live_assist", live("", "Them: what is the Bank of England base rate now?"), web_search=True), behave=said("WEB: Bank of England base rate")),
    "chat_plain": asks("meeting_chat", "Notes: price stays\n<question>\nWhat did we decide?\n</question>"),
    "dated": smart("Say we meet next Friday.", today=TODAY),
    "wrong_clock": smart("Say we meet next Friday.", today="2019-01-01"),
    "chat": dict(asks("meeting_chat", "Notes: price stays\n<question>\nWhat did we decide?\n</question>", "What did we decide?", web_search=True), behave=said("NO")),
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    node = _node_can_strip_types()
    if not node:
        pytest.skip("needs Node 22.6 or later")
    d = tmp_path_factory.mktemp("fast")
    src = SOURCE.read_text(encoding="utf-8")
    src = re.sub(r'from "https://esm\.sh/@supabase/supabase-js@2"', 'from "./stub_supabase.mjs"', src)
    src = re.sub(r'from "npm:@anthropic-ai/sdk@[\d.]+"', 'from "./stub_anthropic.mjs"', src)
    (d / "proxy.mts").write_text(src, encoding="utf-8")
    (d / "stub_supabase.mjs").write_text(STUB_SUPABASE.replace('name === "use_smart_action_quota"', '/quota/.test(name)'), encoding="utf-8")
    (d / "stub_anthropic.mjs").write_text(STUB_ANTHROPIC, encoding="utf-8")
    harness = HARNESS.replace('"live.test": "live",', '"live.test": "live", "fast.test": "fast", "api.linkup.so": "linkup",')
    harness = harness.replace("    if (r.stall) {", "    const isCheck = host === \"fast\" && body?.max_tokens === 60;\n    if (r.stall || (r.check_stall && isCheck)) {")
    harness = harness.replace('    const text = r.empty', '''    if (host === "linkup") return new Response(JSON.stringify(%s));
    if (isCheck) return new Response(JSON.stringify({ choices: [{ message: { content: r.decision ?? "NO" } }] }));
    const text = r.empty''' % json.dumps(PAGES))
    harness = harness.replace('family: res.headers.get("X-Answer-Family"),', 'family: res.headers.get("X-Answer-Family"), sources: decodeURIComponent(res.headers.get("X-Web-Sources") ?? "[]"),')
    (d / "harness.mjs").write_text('import process from "node:process";\n' + harness, encoding="utf-8")
    (d / "scenarios.json").write_text(json.dumps([{"id": k, "env": ENV, "requests": [v]} for k, v in REQUESTS.items()]), encoding="utf-8")
    out = subprocess.run([node, "--experimental-strip-types", "--no-warnings", str(d / "harness.mjs"), d.as_uri(), str(d / "scenarios.json")],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return {k: v[0] for k, v in json.loads(out.stdout).items()}


def order(r):
    """The engines asked for an answer, in order (not the check, not the search)."""
    return [c["host"] for c in r["calls"] if c["host"] != "linkup" and not is_check(c)]


def is_check(c):
    return c["host"] == "fast" and (c["body"] or {}).get("max_tokens") == 60


def check(r):
    return next((c for c in r["calls"] if is_check(c)), None)


def search(r):
    return next((c["body"] for c in r["calls"] if c["host"] == "linkup"), None)


def test_it_leads_smart_actions_live_answers_and_notes(ran):
    for k in ("smart", "smart_whole", "live", "notes"):
        r = ran[k]
        assert r["status"] == 200 and order(r) == ["fast"], k
        c = r["calls"][0]
        assert c["url"] == "https://fast.test/v1/chat/completions" and c["auth"] == "Bearer " + FAST_TOKEN
        assert c["body"]["model"].endswith("-Fast") and c["body"]["chat_template_kwargs"] == {"thinking": False, "enable_thinking": False}
        assert r["family"] == "deepseek"
    assert ran["smart"]["calls"][0]["body"]["temperature"] == 0.1 and ran["notes"]["calls"][0]["body"]["temperature"] == 0
    assert ran["smart"]["calls"][0]["budget"] == 4000


def test_a_title_stays_with_the_model_that_keeps_it_short(ran):
    assert order(ran["title"]) == ["openai"] and ran["title"]["calls"][0]["body"]["model"] == "gpt-5.4-mini"


def test_the_interpreter_and_the_recap_are_left_as_they_were(ran):
    assert order(ran["interpret"]) == ["live"] and order(ran["recap"]) == ["mistral"]


def test_when_it_is_down_the_next_engine_answers(ran):
    assert order(ran["down"]) == ["fast", "openai"] and "openai words" in ran["down"]["text"]


def test_the_persons_own_pick_still_leads(ran):
    assert order(ran["picked"]) == ["openai"]
    assert order(ran["need_picked"]) == ["openai", "openai"] and check(ran["need_picked"])


def test_no_search_when_none_is_needed_and_nothing_is_waited_for(ran):
    r = ran["no_need"]
    assert search(r) is None and order(r) == ["fast"] and r["sources"] == "[]" and "fast words" in r["text"]
    # The answer is asked for before the check has come back: it is not what the person waits for.
    assert not is_check(r["calls"][0]) and is_check(r["calls"][1]) or is_check(r["calls"][0]) and len(r["calls"]) == 2


def test_a_search_when_one_is_needed_though_nobody_said_search(ran):
    r = ran["need"]
    assert search(r)["q"] == "match result 23 December"
    last = r["calls"][-1]["body"]["messages"][-1]["content"]
    assert "example.com/news" in last and "last night's match" in last
    assert json.loads(r["sources"]) == [{"title": "Example", "url": "https://example.com/news"}]


def test_switched_off_means_no_check_and_no_search(ran):
    assert check(ran["off"]) is None and search(ran["off"]) is None


def test_a_search_asked_for_in_so_many_words_needs_no_check(ran):
    assert check(ran["asked"]) is None and search(ran["asked"])["q"] == "Acme prices"


def test_a_failed_search_gives_the_answer_already_written(ran):
    r = ran["search_down"]
    assert order(r) == ["fast"] and "fast words" in r["text"] and r["sources"] == "[]"


def test_a_check_that_is_late_or_odd_never_holds_the_answer(ran):
    for k in ("check_late", "check_odd"):
        assert ran[k]["status"] == 200 and search(ran[k]) is None and "fast words" in ran[k]["text"], k
    assert "gold" in search(ran["check_late_words"])["q"]


def test_the_check_reads_what_the_request_is_about(ran):
    asked = lambda k: check(ran[k])["body"]["messages"][-1]["content"]
    assert "<selected>\nDoctolib\n</selected>" in asked("selection") and "<request>\nWho is their CEO?\n</request>" in asked("selection")
    assert search(ran["selection"])["q"] == "Doctolib CEO"
    assert "Bank of England" in asked("live_no_words") and "(no words" in asked("live_no_words") and search(ran["live_no_words"])
    assert "<meeting>\nNotes: price stays\n</meeting>" in asked("chat") and search(ran["chat"]) is None
    assert re.search(r"Today is \w+,? \d+ \w+ 20\d\d", check(ran["chat"])["body"]["messages"][0]["content"])


def test_the_key_never_leaves_the_server(ran):
    for r in ran.values():
        assert FAST_TOKEN not in r["text"] and not any(FAST_TOKEN in line for line in r["logs"])


def day_said(r):
    return re.search(r"Today is \w+,? (\d+) \w+ (\d{4})", json.dumps(next(c for c in r["calls"] if c["host"] != "linkup" and not is_check(c))["body"]["messages"]))


def test_a_question_about_a_meeting_goes_to_it_first(ran):
    assert [c["host"] for c in ran["chat_plain"]["calls"]] == ["fast"]


def test_the_answer_knows_what_day_it_is(ran):
    now = datetime.datetime.now(datetime.timezone.utc)
    assert day_said(ran["smart"]).groups() == (str(now.day), str(now.year))
    assert day_said(ran["live"]) and day_said(ran["chat_plain"])
    assert day_said(ran["dated"]).group(1) == str(int(TODAY[-2:]))              # the person's own day
    assert day_said(ran["wrong_clock"]).groups() == (str(now.day), str(now.year))
    assert "Today is" not in json.dumps(ran["notes"]["calls"]) and "Today is" not in json.dumps(ran["interpret"]["calls"])
