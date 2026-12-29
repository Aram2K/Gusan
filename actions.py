import logging
import re

import action_api
import local_llm
import notes_prompt
import smart_prompt
import vocabulary

logger = logging.getLogger("transcribe")


ACTION_TRANSCRIBE_ONLY = "transcribe_only"
ACTION_SMART_AUTO = "smart_auto"
ACTION_WRITE_EMAIL = "write_email"
ACTION_MAKE_TODO = "make_todo_list"
ACTION_TRANSLATE = "translate"
ACTION_SUMMARIZE = "summarize"
ACTION_MEETING_NOTES = "meeting_notes"
ACTION_LIVE_ASSIST = "live_assist"       # real-time copilot (ui/live_assist.py)
ACTION_LIVE_RECAP = "live_recap"         # rolling "so far" summary during a call
RECAP_EARLIER = "NOTES OF THE EARLIER PARTS:"         # the live recap of a longer meeting: notes, then the latest talk
RECAP_LATEST = "TRANSCRIPT OF THE LATEST PART:"
ACTION_LIVE_RULE = "live_rule"           # the Live Assistant's standing instruction run on every piece of the talk
ACTION_MEETING_CHAT = "meeting_chat"     # "Ask about this meeting" (meeting_chat.py): free-form questions on one meeting
ACTION_LIVE_PEOPLE = "live_people"       # the names of the people on the call, read off the Live Assistant's screenshot
ACTION_MEETING_TITLE = "meeting_title"   # a 3-7 word name for a meeting, from its finished notes (meeting_titles.py)
ACTION_SMART_SELECTION = "smart_selection"  # a Smart Action on the text selected on screen (smart_prompt.selection_input)

RULE_BASED_ID = "rule_based"
API_OPENAI_ID = "api_openai_compatible"
API_GEMINI_ID = "api_gemini"
API_ANTHROPIC_ID = "api_anthropic"
API_CEREBRAS_ID = "api_cerebras"
API_MISTRAL_ID = "api_mistral"
API_MANAGED_ID = "managed"  # Pro: runs through the server (the founder's keys)

ACTION_MODES = {
    ACTION_TRANSCRIBE_ONLY: {
        "label": "Transcribe only",
        "description": "Paste exactly what was transcribed.",
    },
    ACTION_WRITE_EMAIL: {
        "label": "Write email",
        "description": "Turn the transcription into an email draft.",
    },
    ACTION_MAKE_TODO: {
        "label": "Make todo list",
        "description": "Extract a checklist from the transcription.",
    },
    ACTION_TRANSLATE: {
        "label": "Translate",
        "description": "Translate with a local language pack, local LLM, or your own action API.",
    },
}

ACTION_MODELS = {
    API_MANAGED_ID: {
        "label": "Gusan Cloud (Pro)",
        "description": "Pro: high-quality cloud AI with no API key or setup - we handle it.",
        "available": True,
        "kind": "managed",
    },
    RULE_BASED_ID: {
        "label": "Rule-based formatter",
        "description": "Fast local formatting for email/todo. Simple rules, not an LLM.",
        "available": True,
        "kind": "rules",
    },
    API_OPENAI_ID: {
        "label": "OpenAI-compatible API",
        "description": "Bring your own key for OpenAI, OpenRouter, Groq, Together, LM Studio, or compatible APIs.",
        "available": True,
        "kind": "cloud",
        "provider": action_api.PROVIDER_OPENAI,
    },
    API_GEMINI_ID: {
        "label": "Google Gemini API",
        "description": "Bring your own Gemini API key for cloud action modes.",
        "available": True,
        "kind": "cloud",
        "provider": action_api.PROVIDER_GEMINI,
    },
    API_ANTHROPIC_ID: {
        "label": "Anthropic API",
        "description": "Bring your own Anthropic API key for cloud action modes.",
        "available": True,
        "kind": "cloud",
        "provider": action_api.PROVIDER_ANTHROPIC,
    },
    API_CEREBRAS_ID: {
        "label": "Cerebras API (fastest · vision)",
        "description": "Sub-second streamed answers - the engine Live Assistant is built for. "
                       "Key from cloud.cerebras.ai.",
        "available": True,
        "kind": "cloud",
        "provider": action_api.PROVIDER_CEREBRAS,
    },
    API_MISTRAL_ID: {
        "label": "Mistral AI (Ministral · vision)",
        "description": "Fast Ministral models with image input; reuses your Mistral (Voxtral) key "
                       "and adds Mistral OCR for screen text.",
        "available": True,
        "kind": "cloud",
        "provider": action_api.PROVIDER_MISTRAL,
    },
}


def cloud_api_config(model, config):
    """The config a cloud engine runs with: provider set from the engine, plus
    the key conveniences so one key powers speech AND AI actions. Gemini runs
    on the shared Google key (google_api_key - Settings' "Google Gemini" key;
    1.9 saved a Gemini writer's key there too) and never on action_api_key,
    which holds the other writers' key: an OpenAI key there must not go to
    Google. Mistral uses its writer key, else the Voxtral speech key."""
    info = ACTION_MODELS[model]
    api_config = {**(config or {}), "action_api_provider": info["provider"]}
    if info["provider"] == action_api.PROVIDER_GEMINI:
        api_config["action_api_key"] = ((config or {}).get("google_api_key") or "").strip()
    elif not (api_config.get("action_api_key") or "").strip():
        fallback = ""
        if info["provider"] == action_api.PROVIDER_MISTRAL:
            fallback = (config or {}).get("mistral_api_key") or ""
        if fallback.strip():
            api_config["action_api_key"] = fallback.strip()
    return api_config


def engine_has_key(model, cfg):
    """True when ``model`` can run with the keys in ``cfg`` (non-cloud engines
    always can, as far as keys are concerned)."""
    info = ACTION_MODELS.get(model, {})
    if info.get("kind") != "cloud":
        return True
    return bool((cloud_api_config(model, cfg).get("action_api_key") or "").strip())

for _code, _info in local_llm.MODEL_CATALOG.items():
    ACTION_MODELS[_code] = {
        "label": _info["label"],
        "description": _info["description"],
        "available": True,
        "downloadable": True,
        "kind": "local_llm",
        "min_ram": _info["min_ram"],
        "size": _info["size"],
        "gpu_recommended": _info["gpu_recommended"],
    }

ACTION_MODEL_ALIASES = {
    "built_in": RULE_BASED_ID,
    "aibuben_tiny": local_llm.QWEN_TINY_ID,
    "aibuben_balanced": local_llm.QWEN_3B_ID,
    "aibuben_gpu": local_llm.QWEN_7B_ID,
    "openai": API_OPENAI_ID,
    "gemini": API_GEMINI_ID,
    "anthropic": API_ANTHROPIC_ID,
}

ACTION_API_MODELS = {
    API_OPENAI_ID: {
        "provider": action_api.PROVIDER_OPENAI,
        **action_api.PROVIDERS[action_api.PROVIDER_OPENAI],
    },
    API_GEMINI_ID: {
        "provider": action_api.PROVIDER_GEMINI,
        **action_api.PROVIDERS[action_api.PROVIDER_GEMINI],
    },
    API_ANTHROPIC_ID: {
        "provider": action_api.PROVIDER_ANTHROPIC,
        **action_api.PROVIDERS[action_api.PROVIDER_ANTHROPIC],
    },
}

TRANSLATE_TARGETS = {
    "en": "English",
    "hy": "Armenian",
    "ru": "Russian",
    "fr": "French",
    "de": "German",
    "es": "Spanish",
    "it": "Italian",
    "pt": "Portuguese",
    "ar": "Arabic",
}


class ActionError(RuntimeError):
    pass


class ContextTooLong(ActionError):
    """The prompt does not fit the engine's window (the on-computer model's fixed 8192 tokens): nothing was
    generated, so a caller can send a smaller one (meeting_chat re-plans)."""


_ACTION_MODE_WHITELIST = {
    ACTION_TRANSCRIBE_ONLY, ACTION_SMART_AUTO, ACTION_WRITE_EMAIL,
    ACTION_MAKE_TODO, ACTION_TRANSLATE, ACTION_SUMMARIZE, ACTION_MEETING_NOTES,
    ACTION_LIVE_ASSIST, ACTION_LIVE_RECAP, ACTION_LIVE_RULE, ACTION_MEETING_CHAT, ACTION_LIVE_PEOPLE,
    ACTION_MEETING_TITLE, ACTION_SMART_SELECTION,
}


def normalize_action_mode(mode):
    # Meeting / summarize are valid action modes even though they don't
    # appear in ACTION_MODES (which only lists the modes shown in Settings).
    if mode in _ACTION_MODE_WHITELIST:
        return mode
    return ACTION_TRANSCRIBE_ONLY


def normalize_action_model(model):
    model = ACTION_MODEL_ALIASES.get(model or RULE_BASED_ID, model or RULE_BASED_ID)
    return model if model in ACTION_MODELS else RULE_BASED_ID


def normalize_translate_target(code):
    return code if code in TRANSLATE_TARGETS else "en"


def _managed_answer(text, mode, token, **kw):
    """A Smart Action's answer from Gusan Cloud. When the caller wants to know the moment the writing begins
    (config["_on_writing"]: the pill moves from "Searching the web" to the writing then), the answer is streamed and
    its first words call it once; otherwise it comes in one piece, as ever. Same answer either way."""
    on_writing = (kw.get("config") or {}).get("_on_writing")
    if not callable(on_writing):
        return action_api.run_managed_action(text, mode, token, **kw)
    fired = []

    def on_token(_t):
        if not fired:
            fired.append(1)
            try:
                on_writing()
            except Exception:
                logger.debug("_on_writing failed", exc_info=True)
    return action_api.run_managed_action_stream(text, mode, token, on_token, **kw)


def recap_of_parts(notes, latest):
    """What the live recap of a longer meeting is written from: the notes of its earlier parts and the latest talk."""
    return "\n".join([RECAP_EARLIER, *notes, "", RECAP_LATEST, latest.strip()])


def process(text, mode, source_lang="auto", target_lang="en", model=RULE_BASED_ID, config=None):
    mode = normalize_action_mode(mode)
    model = normalize_action_model(model)
    if config and config.get("privacy_mode"):
        if ACTION_MODELS.get(model, {}).get("kind") in ("cloud", "managed"):
            model = RULE_BASED_ID
    text = (text or "").strip()
    if not text:
        return ""
    if mode == ACTION_TRANSCRIBE_ONLY:
        return text

    # The user's custom vocabulary, so the LLM can repair proper nouns the
    # decoder mangled. Injected as an ephemeral config key (same convention as
    # _managed_token) so the BYO-key engines pick it up without new signatures.
    # vocabulary.py returns "" when privacy mode or the opt-out is set. Not for
    # the live recap: it's the model's own summary, not a transcript repair.
    vocab_block = ("" if mode == ACTION_LIVE_RECAP
                   else vocabulary.spelling_authority_block(config or {}))
    if vocab_block and config is not None:
        config = {**config, "_vocab_block": vocab_block}

    if mode == ACTION_SMART_AUTO:

        kind = ACTION_MODELS[model].get("kind")

        # Managed (Pro): run through the server (DeepSeek) - no BYO key. The
        # auth token is injected into config by the caller (main._stop).
        if kind == "managed":
            token = (config or {}).get("_managed_token")
            if not token:
                # Not Pro / not signed in: degrade to rule-based rather than error.
                routed = _run_smart_rule_based(text, source_lang, target_lang, config)
                return routed if routed is not None else _clean_transcript(text)
            try:
                return _managed_answer(
                    text, ACTION_SMART_AUTO, token,
                    source_lang=source_lang, target_lang=target_lang,
                    vocab_block=vocab_block,
                    session_id=(config or {}).get("_live_session_id") or "",
                    note_ref=(config or {}).get("_note_ref") or "",
                    prefer=(config or {}).get("cloud_writer_model") or "",
                    web_search=bool((config or {}).get("_web_search")), config=config,
                    info=(config or {}).get("_answer_info"), web_query=(config or {}).get("_web_query", ""),
                )
            except action_api.ActionAPIError as e:
                err = ActionError(str(e))
                err.code = getattr(e, "code", "") or ""
                raise err from e

        # Cloud engine: let API errors surface clearly (missing key, bad key,
        # network). We do NOT silently fall back to rule-based - the user
        # explicitly picked a cloud LLM, so a failure must be visible.
        if kind == "cloud":
            if not config:
                raise ActionError("Add your API key in Settings › Speech & AI to use Smart Actions.")
            api_config = cloud_api_config(model, config)
            try:
                return action_api.run_action(
                    text, ACTION_SMART_AUTO, api_config,
                    source_lang=source_lang, target_lang=target_lang,
                )
            except action_api.ActionAPIError as e:
                raise ActionError(str(e)) from e

        # Local LLM engine: require the model to be present, and surface a
        # clear "download it" message rather than quietly transcribing.
        if kind == "local_llm":
            if not local_llm.model_downloaded(model):
                label = local_llm.MODEL_CATALOG.get(model, {}).get("label", model)
                raise ActionError(
                    f"Smart Actions need {label}, which isn't downloaded yet. "
                    "Download it in Settings › Speech & AI, or choose a cloud engine."
                )
            try:
                return local_llm.run_action(
                    text, ACTION_SMART_AUTO,
                    source_lang=source_lang,
                    target_lang=target_lang, model_id=model,
                    vocab_block=vocab_block,
                )
            except local_llm.LocalLLMError as e:
                raise ActionError(str(e)) from e

        # Rule-based engine was explicitly chosen - best-effort regex routing.
        routed = _run_smart_rule_based(text, source_lang, target_lang, config)
        if routed is not None:
            return routed
        return _clean_transcript(text)

    # Managed (Pro) cloud for any non-smart action - meeting notes, summarize,
    # translate, etc. The auth token is injected into config by the caller
    # (AppController._resolve_action_engine). Without a token (not Pro / signed
    # out) fall through to the local extractive fallbacks below rather than
    # erroring - this is why Pro meeting notes used to silently go extractive.
    if ACTION_MODELS[model].get("kind") == "managed":
        token = (config or {}).get("_managed_token")
        if token:
            try:
                if mode == ACTION_MEETING_NOTES:
                    # With what the request for an answer carries below: the meeting's id (note_ref - a Free
                    # account's one cloud note a month: a retry or the title of the SAME meeting does not count
                    # again) and the AI writer picked in Settings (prefer). The streamed notes sent neither
                    # (review 2026-11-14): the pick never reached the server, and with no id the server counted
                    # every request as a new meeting, so a Free retry was refused.
                    return _notes_from_stream(lambda info: action_api.run_managed_action_stream(
                        text, mode, token, _drop_token, source_lang=source_lang, target_lang=target_lang,
                        vocab_block=vocab_block, image_b64=(config or {}).get("_image_png_b64"), info=info,
                        note_ref=(config or {}).get("_note_ref") or "",
                        prefer=(config or {}).get("cloud_writer_model") or ""))
                return _managed_answer(
                    text, mode, token, source_lang=source_lang, target_lang=target_lang,
                    vocab_block=vocab_block,
                    image_b64=(config or {}).get("_image_png_b64"),
                    session_id=(config or {}).get("_live_session_id") or "",
                    note_ref=(config or {}).get("_note_ref") or "",
                    prefer=(config or {}).get("cloud_writer_model") or "",
                    web_search=bool((config or {}).get("_web_search")) and mode == ACTION_SMART_SELECTION,
                    config=config, info=(config or {}).get("_answer_info"),
                    web_query=(config or {}).get("_web_query", ""),
                )
            except action_api.ActionAPIError as e:
                err = ActionError(str(e))
                err.code = getattr(e, "code", "") or ""
                raise err from e

    if ACTION_MODELS[model].get("kind") == "cloud":
        if not config:
            raise ActionError("Add your action API settings before using this action engine.")
        api_config = cloud_api_config(model, config)
        try:
            if mode == ACTION_MEETING_NOTES:
                return _notes_from_stream(lambda info: action_api.run_action_stream(
                    text, mode, api_config, _drop_token, source_lang=source_lang, target_lang=target_lang, info=info))
            return action_api.run_action(text, mode, api_config, source_lang=source_lang, target_lang=target_lang)
        except action_api.ActionAPIError as e:
            raise ActionError(str(e)) from e

    if ACTION_MODELS[model].get("kind") == "local_llm" and local_llm.model_downloaded(model):
        try:
            out = local_llm.run_action(text, mode, source_lang=source_lang,
                                       target_lang=target_lang, model_id=model,
                                       vocab_block=vocab_block)
            if mode == ACTION_MEETING_NOTES:            # the on-computer model stopped at its limit: a CutShort
                return _notes_result(out, getattr(out, "cut", False))
            return out
        except local_llm.LocalModelLoadError as e:
            # A chosen model that won't load: say so (meetings show it with
            # Retry), never quietly swap in the built-in formatter.
            raise ActionError(str(e)) from e
        except local_llm.LocalLLMError as e:
            if mode == ACTION_TRANSLATE:
                raise ActionError(str(e)) from e

    if mode == ACTION_WRITE_EMAIL:
        return _write_email(text)
    if mode == ACTION_MAKE_TODO:
        return _make_todo_list(text)
    if mode == ACTION_SUMMARIZE:
        return _summarize_extractive(text)
    if mode == ACTION_MEETING_NOTES:
        return _meeting_notes_extractive(text)
    if mode == ACTION_MEETING_TITLE:
        return ""            # no AI engine answered: no title (the list shows a name from the notes)
    if mode == ACTION_SMART_SELECTION:
        # No AI to read the selection with: the spoken words get the built-in Smart routing, as without a selection.
        spoken = smart_prompt.instruction_of(text)
        routed = _run_smart_rule_based(spoken, source_lang, target_lang, config)
        return routed if routed is not None else _clean_transcript(spoken)
    if mode == ACTION_LIVE_ASSIST:
        return _live_assist_basic(text)
    if mode == ACTION_LIVE_RECAP:
        if text.startswith(RECAP_EARLIER):
            raise ActionError("No AI engine answered: the summary on screen stays.")
        return _summarize_extractive(text)
    if mode == ACTION_TRANSLATE:
        try:
            return _translate_local(text, source_lang, target_lang)
        except ActionError:
            llm_model = model if ACTION_MODELS[model].get("kind") == "local_llm" else _first_downloaded_local_model()
            if llm_model and local_llm.model_downloaded(llm_model):
                try:
                    return local_llm.run_action(text, mode, source_lang=source_lang, target_lang=target_lang, model_id=llm_model)
                except local_llm.LocalLLMError as e:
                    raise ActionError(str(e)) from e
            raise
    return text


def _drop_token(_delta):
    """The notes appear when they are finished: the streamed pieces are not shown."""


NOTES_CUT_MESSAGE = "The AI stopped before the notes were finished. Try again."


def _notes_result(text, cut):
    """What an engine wrote as the meeting notes: without a wrapper (a code fence around it, 'Here are the notes:' in
    front, 'Let me know ...' behind: notes_prompt.tidy_answer). When the model stopped at its token limit (or the
    connection dropped late: ``cut``) the text is trimmed to its last whole line and comes back as a CutShort (a str with
    .cut), which the session says above the notes; stopped inside the Summary, the notes are not worth keeping and it is
    an error (the notes page offers 'Write notes again')."""
    text = notes_prompt.tidy_answer((text or "").strip())
    if not cut:
        return text
    kept = notes_prompt.finish_cut(text)
    if not notes_prompt.past_the_summary(kept):
        raise ActionError(NOTES_CUT_MESSAGE)
    return action_api.CutShort(kept)


def _notes_from_stream(call):
    """Meeting notes through a streaming engine call (``call(info)``): a long meeting's notes take longer than any
    whole-answer wait, so they are always streamed - the pieces are not shown, the finished text is returned (see
    _notes_result for a cut or wrapped answer)."""
    info = {}
    text = call(info)
    return _notes_result(text, info.get("cut"))


NO_ENGINE_MESSAGE = ("No AI engine is connected. Sign in to Gusan Pro, or add an "
                     "API key in Settings › Speech & AI.")
# Live answers kept on this computer ("Answers written by: This computer", or
# Privacy Mode) with no local model downloaded: signing in or a key wouldn't help.
LOCAL_ANSWERS_MESSAGE = "Download Qwen 1.5B in Settings › Speech & AI to answer on this computer."


def no_live_engine_message(config):
    """The Live Assistant's line when no engine can answer (live_engine gave
    None): a local model to download when answers must stay on this computer,
    else NO_ENGINE_MESSAGE."""
    config = config or {}
    if config.get("privacy_mode") or config.get("live_assist_writer") == "local":
        return LOCAL_ANSWERS_MESSAGE
    return NO_ENGINE_MESSAGE


def process_stream(text, mode, on_token, source_lang="auto", target_lang="en",
                   model=RULE_BASED_ID, config=None):
    """Streaming variant of :func:`process` for the live features: ``on_token``
    receives text as it is generated; returns the complete text.

    Deliberately has NO rule-based fallback - a live copilot that quietly
    degrades to keyword extraction is worse than one that says it needs an
    engine. Raises ActionError with NO_ENGINE_MESSAGE when nothing real can
    run. Managed (Pro) calls stream through the server too."""
    action_api.begin_stream()           # stream_end() says how THIS one ended
    mode = normalize_action_mode(mode)
    model = normalize_action_model(model)
    kind = ACTION_MODELS.get(model, {}).get("kind")
    if config and config.get("privacy_mode") and kind in ("cloud", "managed"):
        raise ActionError("Cloud AI engines are off in Privacy Mode - pick a local model "
                          "in Settings › Speech & AI.")
    text = (text or "").strip()
    if not text:
        return ""
    if model == RULE_BASED_ID or kind is None:
        raise ActionError(NO_ENGINE_MESSAGE)

    # The glossary fixes spellings when a transcript is REWRITTEN (notes,
    # emails...). Live answers and recaps are the model's own words - a list of
    # names there only tempts it to drop them in.
    vocab_block = ("" if mode in (ACTION_LIVE_ASSIST, ACTION_LIVE_RECAP, ACTION_LIVE_RULE, ACTION_MEETING_CHAT,
                                  ACTION_LIVE_PEOPLE)
                   else vocabulary.spelling_authority_block(config or {}))
    if vocab_block and config is not None:
        config = {**config, "_vocab_block": vocab_block}

    try:
        if kind == "local_llm":
            if not local_llm.model_downloaded(model):
                label = local_llm.MODEL_CATALOG.get(model, {}).get("label", model)
                raise ActionError(f"{label} isn't downloaded yet - download it in "
                                  "Settings › Speech & AI, or choose a cloud engine.")
            out = local_llm.run_action_stream(
                text, mode, on_token, source_lang=source_lang, target_lang=target_lang,
                model_id=model, vocab_block=vocab_block)
            if local_llm.stream_cut():
                action_api.note_stream_end(cut=True)         # stopped at its output cap: may be cut short
            return out
        if kind == "cloud":
            if not config:
                raise ActionError(NO_ENGINE_MESSAGE)
            api_config = cloud_api_config(model, config)
            return action_api.run_action_stream(
                text, mode, api_config, on_token,
                source_lang=source_lang, target_lang=target_lang)
        if kind == "managed":
            token = (config or {}).get("_managed_token")
            if not token:
                raise ActionError("Sign in with your Gusan Pro account to use Gusan Cloud "
                                  "- or add your own API key in Settings › Speech & AI.")
            return action_api.run_managed_action_stream(
                text, mode, token, on_token, source_lang=source_lang,
                target_lang=target_lang, vocab_block=vocab_block,
                image_b64=(config or {}).get("_image_png_b64"),
                image_status=(config or {}).get("_image_status"),
                session_id=(config or {}).get("_live_session_id") or "",
                note_ref=(config or {}).get("_note_ref") or "",
                prefer=(config or {}).get("cloud_writer_model") or "",
                web_search=bool((config or {}).get("_web_search")) and mode in (ACTION_LIVE_ASSIST, ACTION_MEETING_CHAT),
                config=config, info=(config or {}).get("_answer_info"),
                web_query=(config or {}).get("_web_query", ""),
            )
    except local_llm.ContextTooLong as e:
        raise ContextTooLong(str(e)) from e
    except (local_llm.LocalLLMError, action_api.ActionAPIError) as e:
        err = ActionError(str(e))
        err.code = getattr(e, "code", "") or ""
        raise err from e
    raise ActionError(NO_ENGINE_MESSAGE)


# The daily allowance of the Gusan Cloud AI is used up (the server's 429). One sentence, one place: the Live
# Assistant and "Ask about this meeting" say it the same way. (No "limit": the app never uses that word.)
CLOUD_ALLOWANCE_USED = "Today's cloud allowance is used up. It comes back tomorrow."


def usable_engine(engine, config, downloaded=None):
    """``engine`` when it can really run with what ``config`` holds - a cloud engine needs its own key, the
    managed one a token (``_managed_token``), a local model is taken as it is - else the first downloaded
    local model, or None (the built-in formatter is never an answer). ``downloaded``: a model id -> bool
    (default: what is on disk)."""
    config = config or {}
    kind = ACTION_MODELS.get(engine, {}).get("kind")
    if (engine == RULE_BASED_ID or kind is None
            or (kind == "cloud" and not engine_has_key(engine, config))
            or (kind == "managed" and not config.get("_managed_token"))):
        return _first_downloaded_local_model() if downloaded is None else _first_downloaded_local_model(downloaded)
    return engine


def live_engine(engine, config):
    """The engine for the Live Assistant's answers, from the Smart Actions
    engine resolved for this user (``config`` carries ``_managed_token`` for
    Pro). Live answers need speed and sight, so a Pro user ALWAYS gets the Pro
    cloud engine (fast streaming models, vision) whatever is set for Smart
    Actions; only Privacy Mode - or the Live Assistant page's "Answers written
    by: This computer" (cfg live_assist_writer "local") - keeps it local.
    Without Pro: a cloud engine with its own key, else a downloaded local
    model; None when nothing real can run (there's no rule-based answer)."""
    config = config or {}
    kind = ACTION_MODELS.get(engine, {}).get("kind")
    if config.get("privacy_mode") or config.get("live_assist_writer") == "local":
        # On-device only: a local model or nothing - never the server.
        return engine if kind == "local_llm" else _first_downloaded_local_model()
    if config.get("_managed_token"):
        return API_MANAGED_ID
    return usable_engine(engine, config)


def warm_up(model, config):
    """Wake the engine a live session will use, so the first answer isn't a
    cold start. Blocking (worker thread only); never raises. Nothing leaves
    the device in Privacy Mode."""
    try:
        model = normalize_action_model(model)
        kind = ACTION_MODELS.get(model, {}).get("kind")
        if kind == "local_llm":
            # A local session (Privacy Mode, or no cloud engine): load it now
            # - the idle sweep may have freed it - not at the first question.
            # Nothing leaves the device.
            import local_llm
            if local_llm.model_downloaded(model):
                local_llm._load_model(model)
            return
        if (config or {}).get("privacy_mode"):
            return
        if kind == "managed":
            action_api.warm_up_managed((config or {}).get("_managed_token"),
                                       session_id=(config or {}).get("_live_session_id") or "")
        elif kind == "cloud" and config:
            action_api.warm_up(cloud_api_config(model, config))
    except Exception:
        pass


def _live_assist_basic(text):
    """No-LLM fallback for the Live Assistant: point at the last question asked in
    the conversation tail and echo the freshest points. Says plainly that it
    is basic mode - a user who expects AI suggestions must not mistake this
    for them. Input is the context built by ui.live_assist.rolling_context."""
    convo, question = text or "", ""
    m = re.search(r"User's question:\s*(.+)$", convo, re.S)
    if m:
        question = m.group(1).strip()
        convo = convo[:m.start()]
    convo = re.sub(r"^.*?Conversation \(latest part\):\s*", "", convo, flags=re.S)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", convo) if s.strip()]
    asked = next((s for s in reversed(sentences) if s.endswith("?")), "")
    lines = []
    if question:
        lines.append(f"You asked: {question}")
        lines.append("Basic mode can't answer questions - set up an AI engine in "
                     "Settings › Speech & AI (Gusan Pro works out of the box).")
    if asked:
        lines.append(f"They're asking: {asked}")
    else:
        lines.append("Latest: " + (sentences[-1] if sentences else "(nothing yet)"))
    for s in sentences[-3:]:
        if s != asked:
            lines.append(f"- {s[:140]}")
    lines.append("(basic mode - no AI engine set up)")
    return "\n".join(lines)


def _first_downloaded_local_model(downloaded=None):
    check = downloaded or local_llm.model_downloaded
    for model_id in local_llm.MODEL_CATALOG:
        try:
            if check(model_id):
                return model_id
        except local_llm.LocalLLMError:
            pass
    return None


def _clean_sentence(text):
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        return ""
    return text[0].upper() + text[1:]


def _clean_transcript(text):
    """Light cleanup when Smart mode has no specific action intent."""
    text = re.sub(
        r"\b(um|uh|er|like|you know|kind of|sort of)\b",
        " ",
        (text or ""),
        flags=re.I,
    )
    return _clean_sentence(re.sub(r"\s+", " ", text).strip())


def _run_smart_rule_based(text, source_lang, target_lang, config):
    """Route obvious intents through fast local formatters (no LLM)."""
    route = smart_prompt.detect_action_mode(text)
    if not route:
        return None
    payload = smart_prompt.extract_payload(text, route)

    if route == "write_email":
        return _write_email(payload)
    if route == "make_todo_list":
        return _make_todo_list(payload)
    if route == "summarize":
        return _summarize_extractive(payload)
    if route == "meeting_notes":
        return _meeting_notes_extractive(payload)
    if route == "rewrite":
        return _clean_transcript(payload)
    if route == "translate":
        lang = smart_prompt.parse_translate_target(text) or target_lang
        try:
            return _translate_local(payload, source_lang, lang)
        except ActionError:
            llm_model = _first_downloaded_local_model()
            if llm_model and local_llm.model_downloaded(llm_model):
                try:
                    return local_llm.run_action(
                        text, ACTION_TRANSLATE,
                        source_lang=source_lang, target_lang=lang, model_id=llm_model,
                    )
                except local_llm.LocalLLMError as e:
                    raise ActionError(str(e)) from e
            raise
    return None


def _subject_from_text(text):
    cleaned = _clean_sentence(text)
    words = cleaned.split()
    subject = " ".join(words[:8]).strip(" ,.;:")
    return subject or "Quick note"


def _write_email(text):
    body = _clean_sentence(text)
    if body and body[-1] not in ".!?":
        body += "."
    subject = _subject_from_text(body)
    return (
        f"Subject: {subject}\n\n"
        "Hi,\n\n"
        f"{body}\n\n"
        "Best,"
    )


def _make_todo_list(text):
    raw = re.sub(r"\b(and then|then|also|plus|after that)\b", ".", text, flags=re.I)
    pieces = re.split(r"[.;\n]+", raw)
    tasks = []
    for piece in pieces:
        item = re.sub(
            r"^\s*(please|can you|could you|i need to|we need to|remember to|todo|task)\s+",
            "",
            piece.strip(),
            flags=re.I,
        ).strip(" -")
        if len(item) < 2:
            continue
        item = _clean_sentence(item)
        if item[-1:] in ".!?":
            item = item[:-1]
        tasks.append(item)
    if not tasks:
        tasks = [_clean_sentence(text).rstrip(".!?")]
    return "\n".join(f"- [ ] {task}" for task in tasks if task)


def _translate_local(text, source_lang, target_lang):
    try:
        from argostranslate import translate
    except Exception as e:
        raise ActionError(
            "Local translation needs Argos Translate and an installed offline language pack."
        ) from e

    source_code = (source_lang or "auto").split("-")[0]
    target_code = normalize_translate_target(target_lang)
    installed = translate.get_installed_languages()
    from_lang = None
    if source_code != "auto":
        from_lang = next((lang for lang in installed if lang.code == source_code), None)
    if from_lang is None:
        from_lang = next((lang for lang in installed if lang.code != target_code), None)
    to_lang = next((lang for lang in installed if lang.code == target_code), None)
    if not from_lang or not to_lang:
        raise ActionError(
            f"Missing local translation pack for {source_code or 'auto'} -> {target_code}."
        )
    translation = from_lang.get_translation(to_lang)
    if not translation:
        raise ActionError(
            f"Missing local translation pack for {from_lang.code} -> {target_code}."
        )
    return translation.translate(text).strip()


# ── Extractive fallbacks (no LLM) ────────────────────────────────────────────
#
# These are *intentionally* simple. They guarantee a useful-ish meeting
# summary even when the user has not configured an LLM yet. The UI shows
# a "Configure an LLM in Settings for AI-quality notes" hint alongside.

_ACTION_HINT_RE = re.compile(
    r"\b("
    r"todo|to-?do|action item|let'?s|"
    r"(?:i|we|you|they|he|she|[A-Z][a-z]+)\s+(?:should|will|need to|needs to|must|has to|have to)|"
    r"i'?ll|we'?ll|you'?ll|need to|please|don'?t forget|remember to|"
    r"can you|could you|will do|"
    r"by (?:tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday|next week|eod|end of day)"
    r")\b",
    re.IGNORECASE,
)


def _split_sentences(text):
    sentences = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    return [s.strip() for s in sentences if s.strip()]


def _summarize_extractive(text, max_sentences=5):
    sentences = _split_sentences(text)
    if not sentences:
        return ""
    if len(sentences) <= max_sentences:
        return " ".join(sentences)
    # Score by length (longer sentences carry more information) and
    # take the first sentence and last sentence so the summary keeps
    # context + conclusion. Then fill in middle by score.
    scored = sorted(
        enumerate(sentences[1:-1], start=1),
        key=lambda pair: len(pair[1]),
        reverse=True,
    )
    keep_idx = {0, len(sentences) - 1}
    for idx, _ in scored:
        if len(keep_idx) >= max_sentences:
            break
        keep_idx.add(idx)
    return " ".join(sentences[i] for i in sorted(keep_idx))


def _extract_action_items_heuristic(text):
    items = []
    seen = set()
    for sentence in _split_sentences(text):
        if not _ACTION_HINT_RE.search(sentence):
            continue
        cleaned = re.sub(
            r"^\s*(so |then |and |but |okay,? |well,? )",
            "",
            sentence,
            flags=re.IGNORECASE,
        ).strip()
        cleaned = cleaned.rstrip(".!?")
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            items.append(cleaned)
    return items


_SPEAKER_LABEL = re.compile(r"^[ \t]*(?:You|Them|Speaker\s+(?:\d+|\?))[ \t]*:[ \t]*", re.M)


def _without_speaker_labels(text):
    """A labelled transcript ("You: ...", "Them: ...", "Speaker 2: ...") as plain sentences: the labels are not words
    of the talk, and a line without its full stop ends its sentence anyway."""
    lines = []
    for line in (text or "").split("\n"):
        body = _SPEAKER_LABEL.sub("", line).strip()
        if body:
            lines.append(body if body[-1] in ".!?…:;," else body + ".")
    return " ".join(lines)


def _meeting_notes_extractive(text):
    """Best-effort notes when no LLM is available.

    Output mirrors the structure of the LLM prompt so downstream code can
    treat both kinds of output the same way. Short on purpose: a summary and
    the action items (no Discussion)."""
    if _SPEAKER_LABEL.search(text or ""):
        text = _without_speaker_labels(text)
    summary = _summarize_extractive(text)
    action_items = _extract_action_items_heuristic(text)
    parts = []
    parts.append("## Summary")
    parts.append(summary or "(no transcript content)")
    parts.append("")
    parts.append("## Action items")
    if action_items:
        for item in action_items[:12]:
            parts.append(f"- [ ] {_clean_sentence(item)}")
    else:
        parts.append("_No obvious action items detected. Consider configuring a "
                     "cloud or local AI in Settings › Speech & AI for richer notes._")
    return "\n".join(parts)
