"""The cloud copy of meetings for AI assistants (Gusan 2.1.12; docs/mcp/gusan-connector-spec.md). No Qt.

Claude, ChatGPT and the other assistants a person connects to Gusan (https://gusan.aibuben.xyz/mcp) run in the
cloud: they can read a meeting only once Gusan has put a copy of it in Gusan Cloud (Supabase table cloud_meetings,
readable by its owner only; an assistant's token can only read it). This module keeps that copy.

* OFF until the person turns it on (Meetings > AI assistants). Per account: cfg["ai_share"] = {user_id: True}.
* What one meeting's copy holds (``row``): its name, start, length, language, people (the invite and the speakers
  named), the notes, what the person typed (my_notes.md) and the transcript with the speakers' names. Never audio,
  the chat, live chunks or segments.
* How it stays in step: one pass (``CloudCopy.sync``) compares every meeting on this computer with what was last
  copied (a cheap stat of its four files, then a hash of the row) and uploads what changed, newest first, and
  removes the copies of meetings that are gone (deleted or in the trash). A pass runs when the copy is turned on,
  at start and sign-in, a few seconds after any meeting file is written (meeting_store.on_change), and every
  RETRY_S as a safety net (offline: the next pass catches up). The server's own list is read at the first pass of
  each run, so a copy removed elsewhere is made again.
* Turning it off (``turn_off``) removes every copy and the usage numbers of this account from Gusan Cloud and
  disconnects every assistant (their OAuth grants). Offline, it is retried until it went through.
* With the copy on, the usage numbers an assistant can tell (get_usage: meetings and their minutes, dictations and
  words, files transcribed and their minutes) go up too, one row per computer (app_usage_stats).

Everything here blocks on the network: call it on a worker (``CloudCopy`` runs its own thread). The signed-in
person's own token is used (Supabase REST + RLS), never anything else.
"""
import hashlib
import json
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import storage

logger = logging.getLogger("transcribe.meeting_cloud")

SETTING = "ai_share"
ADDRESS = "https://gusan.aibuben.xyz/mcp"
HELP_URL = "https://gusan.aibuben.xyz/ai-assistants"
STATE_PATH = storage.path_for("cloud_copy.json")
FILES = ("meta.json", "notes.md", "my_notes.md", "transcript.txt")
MAX_TITLE, MAX_NOTES, MAX_MY_NOTES, MAX_TRANSCRIPT_BYTES = 500, 400_000, 200_000, 2_900_000
DEBOUNCE_S = 4.0            # a meeting file written: one pass this long after the last write
RETRY_S = 10 * 60           # the safety-net pass (and the offline retry)
STARTUP_DELAY_S = 15.0      # the first pass waits for the app to finish starting (speed first)
HTTP_TIMEOUT = 20
PAGE = 1000                 # rows per page when the server's list is read


# ── the setting (per account) ───────────────────────────────────────────────────
def _uid(auth):
    uid = getattr(auth, "user_id", None) if auth is not None else None
    return str(uid) if uid and getattr(auth, "is_authenticated", True) else ""


def enabled(cfg, auth):
    """Is the copy on for the account signed in? (Signed out: never.)"""
    uid = _uid(auth)
    on = (cfg or {}).get(SETTING) if isinstance(cfg, dict) else None
    return bool(uid and isinstance(on, dict) and on.get(uid))


def paused(cfg):
    """Privacy mode is on: nothing leaves the computer, so the copy waits (it is not removed)."""
    return bool(isinstance(cfg, dict) and cfg.get("privacy_mode"))


def first_name(auth):
    """The signed-in person's first name ("Aram"), as the Meetings page writes "You" ("" when unknown)."""
    if auth is None or not getattr(auth, "is_authenticated", False):
        return ""
    name = (getattr(auth, "user_name", None) or "").strip()
    if not name:
        email = (getattr(auth, "user_email", None) or "").strip()
        name = email.split("@")[0] if email else ""
    return name.split()[0] if name else ""


def setting_value(cfg, auth, on):
    """cfg[SETTING] with this account turned on / off (a new dict: hand it to app.set_setting)."""
    current = (cfg or {}).get(SETTING) if isinstance(cfg, dict) else None
    out = dict(current) if isinstance(current, dict) else {}
    uid = _uid(auth)
    if uid:
        if on:
            out[uid] = True
        else:
            out.pop(uid, None)
    return out


def device_id():
    """This install's id (the same one usage events carry): a meeting's copy is keyed by it and its folder name, so
    two computers never overwrite each other's."""
    try:
        import telemetry
        value = telemetry._install_id()
        return value if value and value != "unknown" else ""
    except Exception:
        return ""


# ── one meeting's copy ──────────────────────────────────────────────────────────
def signature(folder):
    """Size and time of the files a copy is made of: when it is unchanged, so is the copy."""
    out = []
    for name in FILES:
        try:
            st = (Path(folder) / name).stat()
            out.append([name, st.st_size, int(st.st_mtime_ns // 1_000_000)])
        except OSError:
            out.append([name, -1, 0])
    return out


def _cap_bytes(text, limit):
    data = text.encode("utf-8")
    if len(data) <= limit:
        return text
    return data[:limit].decode("utf-8", errors="ignore").rstrip() + "\n[…]"


def _started(entry):
    """(UTC ISO time, the local time as the person saw it) of a meeting's start, from its list entry."""
    import meeting_titles
    text = str(entry.get("started") or "")
    when = meeting_titles.parse_started(text)
    if when is None:
        return None, None
    local = when.strftime("%Y-%m-%d %H:%M")
    try:
        utc = when.astimezone(timezone.utc) if when.tzinfo else when.astimezone().astimezone(timezone.utc)
        return utc.isoformat().replace("+00:00", "Z"), local
    except (OSError, ValueError, OverflowError):
        return None, local


def transcript_text(transcript, meta, me=""):
    """The transcript as an assistant reads it: one paragraph per turn, "Name: what was said", the person as
    "Aram (You)" (speaker_map), a '— Resumed at 11:20 —' line as it is."""
    import meeting_translation
    import speaker_map
    if not (transcript or "").strip():
        return ""
    smap = speaker_map.from_text(transcript, meta)
    shown = smap.shown(me)
    out = []
    for label, body, marker in meeting_translation.rows(transcript, list(smap.raw_labels)):
        if marker or not label:
            out.append(body)
        else:
            out.append("%s: %s" % (shown.get(label) or label, body))
    return "\n\n".join(out)


def people(entry, transcript, meta):
    """The names on the invite and the speakers someone (or the speaker pass) named, each once."""
    import speaker_map
    names = []
    for name in list(entry.get("attendees_list") or []):
        name = " ".join(str(name).split())
        if name and name not in names:
            names.append(name)
    try:
        for sp in speaker_map.from_text(transcript, meta).speakers():
            if sp.sid != speaker_map.YOU and sp.name and sp.name not in names:
                names.append(sp.name)
    except Exception:
        logger.debug("speakers not read", exc_info=True)
    return names[:200]


def row(entry, me=""):
    """The copy of one meeting (a meeting_store.list_meetings entry), without user / device: a dict, or None when
    there is nothing to copy yet (no transcript and no notes)."""
    import meeting_store
    import meeting_titles
    folder = entry.get("dir") or ""
    if not folder:
        return None
    notes = meeting_store.load_notes(folder) or ""
    transcript = meeting_store.load_transcript(folder) if entry.get("has_transcript") else ""
    transcript = transcript or ""
    if not notes.strip() and not transcript.strip():
        return None
    meta = meeting_store.load_meta(folder)
    started_at, started_local = _started(entry)
    out = {
        "local_id": str(entry.get("id") or Path(folder).name)[:100],
        "title": meeting_titles.display_title(entry, me=me)[:MAX_TITLE],
        "started_at": started_at,
        "started_local": started_local,
        "duration_sec": int(entry.get("duration_sec") or 0) or None,
        "language": (str(entry.get("language") or "")[:40] or None),
        "people": people(entry, transcript, meta),
        "notes_md": notes[:MAX_NOTES],
        "my_notes": (meeting_store.load_my_notes(folder) or "")[:MAX_MY_NOTES],
        "transcript": _cap_bytes(transcript_text(transcript, meta, me), MAX_TRANSCRIPT_BYTES),
    }
    out["content_hash"] = content_hash(out)
    return out


def content_hash(r):
    body = {k: v for k, v in r.items() if k != "content_hash"}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


# ── usage numbers (get_usage) ───────────────────────────────────────────────────
def usage_stats(meetings=None):
    """{since, meetings, meeting_minutes, dictations, dictation_words, files, file_minutes} for this computer."""
    import meeting_store
    import usage_counts
    if meetings is None:
        meetings = meeting_store.list_meetings()
    stats = usage_counts.load()
    out = {
        "since": stats.get("since") or None,
        "meetings": len(meetings),
        "meeting_minutes": round(sum(int(m.get("duration_sec") or 0) for m in meetings) / 60.0, 1),
        "dictations": int(stats.get("dictations") or 0),
        "dictation_words": int(stats.get("dictation_words") or 0),
        "files": 0,
        "file_minutes": 0.0,
    }
    try:
        import transcript_store
        files = transcript_store.list_transcripts()
        out["files"] = len(files)
        out["file_minutes"] = round(sum(float(f.get("duration_sec") or 0) for f in files) / 60.0, 1)
    except Exception:
        logger.debug("file transcripts not counted", exc_info=True)
    firsts = [str(m.get("started") or "")[:10] for m in meetings if m.get("started")]
    if firsts and (not out["since"] or min(firsts) < out["since"]):
        out["since"] = min(firsts)
    return out


# ── Gusan Cloud (Supabase REST and Auth, with the person's own token) ───────────
class Unavailable(Exception):
    """No network, or Gusan Cloud did not answer: try again later."""


class SignedOut(Exception):
    """The sign-in is gone (401)."""


class Api:
    def __init__(self, token_fn, session=None):
        self._token_fn = token_fn
        self._session = session

    def _http(self):
        if self._session is None:
            import requests
            self._session = requests.Session()
        return self._session

    def _call(self, method, path, params=None, body=None, prefer=None, ok=(200, 201, 204)):
        import auth
        token = self._token_fn()
        if not token:
            raise SignedOut()
        headers = {"apikey": auth.SUPABASE_PUBLISHABLE_KEY, "Authorization": "Bearer %s" % token}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if prefer:
            headers["Prefer"] = prefer
        url = auth.SUPABASE_URL.rstrip("/") + path
        try:
            resp = self._http().request(method, url, params=params, headers=headers,
                                        data=None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                        timeout=HTTP_TIMEOUT)
        except Exception as e:
            raise Unavailable(str(e)[:200])
        if resp.status_code == 401:
            raise SignedOut()
        if resp.status_code not in ok:
            raise Unavailable("HTTP %s %s" % (resp.status_code, (resp.text or "")[:200]))
        return resp

    # the copies
    def copies(self, device):
        """{local_id: content_hash} of this computer's copies."""
        out, offset = {}, 0
        while True:
            resp = self._call("GET", "/rest/v1/cloud_meetings",
                              params={"select": "local_id,content_hash", "device_id": "eq.%s" % device,
                                      "order": "local_id", "limit": str(PAGE), "offset": str(offset)})
            rows = resp.json() or []
            for r in rows:
                out[str(r.get("local_id"))] = str(r.get("content_hash") or "")
            if len(rows) < PAGE:
                return out
            offset += PAGE

    def upload(self, uid, device, r):
        body = dict(r, user_id=uid, device_id=device)
        self._call("POST", "/rest/v1/cloud_meetings", params={"on_conflict": "user_id,device_id,local_id"},
                   body=body, prefer="resolution=merge-duplicates,return=minimal")

    def remove(self, device, local_id):
        self._call("DELETE", "/rest/v1/cloud_meetings",
                   params={"device_id": "eq.%s" % device, "local_id": "eq.%s" % local_id}, prefer="return=minimal")

    def remove_all(self, uid):
        self._call("DELETE", "/rest/v1/cloud_meetings", params={"user_id": "eq.%s" % uid}, prefer="return=minimal")
        self._call("DELETE", "/rest/v1/app_usage_stats", params={"user_id": "eq.%s" % uid}, prefer="return=minimal")

    def put_stats(self, uid, device, stats):
        self._call("POST", "/rest/v1/app_usage_stats", params={"on_conflict": "user_id,device_id"},
                   body={"user_id": uid, "device_id": device, "stats": stats,
                         "updated_at": datetime.now(timezone.utc).isoformat()},
                   prefer="resolution=merge-duplicates,return=minimal")

    # the assistants connected (OAuth grants)
    def grants(self):
        """[{client_id, name, since}] of the assistants this account allowed."""
        resp = self._call("GET", "/auth/v1/user/oauth/grants")
        try:
            data = resp.json()
        except ValueError:
            data = []
        if isinstance(data, dict):
            data = data.get("grants") or data.get("data") or []
        return [g for g in (grant_row(x) for x in data if isinstance(x, dict)) if g]

    def revoke(self, client_id):
        self._call("DELETE", "/auth/v1/user/oauth/grants", params={"client_id": client_id}, ok=(200, 204, 404))


def grant_row(g):
    """One OAuth grant as {client_id, name, since} (both shapes Supabase documents: flat, or with a client object)."""
    client = g.get("client") if isinstance(g.get("client"), dict) else {}
    cid = str(g.get("client_id") or client.get("client_id") or client.get("id") or "").strip()
    if not cid:
        return None
    name = str(g.get("client_name") or client.get("client_name") or client.get("name") or "").strip()
    if not name and client.get("uri"):
        from urllib.parse import urlsplit
        name = urlsplit(str(client.get("uri"))).hostname or ""
    return {"client_id": cid, "name": assistant_name(name), "since": str(g.get("created_at") or g.get("granted_at") or "")}


def assistant_name(name):
    """A grant's client name as the card writes it ("claude.ai" -> Claude)."""
    low = (name or "").lower()
    for key, shown in (("claude code", "Claude Code"), ("claude", "Claude"), ("chatgpt", "ChatGPT"),
                       ("openai", "ChatGPT"), ("cursor", "Cursor"), ("visual studio code", "VS Code"),
                       ("vscode", "VS Code"), ("vs code", "VS Code"), ("windsurf", "Windsurf")):
        if key in low:
            return shown
    return " ".join((name or "").split())[:60] or "An assistant"


# ── what was copied, on disk ────────────────────────────────────────────────────
def _load_state():
    data = storage.read_json(str(STATE_PATH), {})
    return data if isinstance(data, dict) else {}


def _save_state(data):
    try:
        storage.atomic_write_json(str(STATE_PATH), data, ensure_ascii=False)
    except Exception:
        logger.warning("The cloud copy state could not be saved", exc_info=True)


# ── the worker ──────────────────────────────────────────────────────────────────
class CloudCopy:
    """One per app. ``cfg_fn()`` -> the config dict, ``auth`` the AuthManager (user_id, is_authenticated,
    get_access_token), ``active_fn()`` -> the folder being recorded (never copied while it records), ``me_fn()``
    -> the person's name. ``on_status(status)`` is called from the worker after each step (bridge it to the GUI)."""

    def __init__(self, cfg_fn, auth, active_fn=None, me_fn=None, api=None, on_status=None):
        self._cfg_fn = cfg_fn
        self._auth = auth
        self._active_fn = active_fn or (lambda: None)
        self._me_fn = me_fn or (lambda: "")
        self.api = api or Api(lambda: auth.get_access_token() if auth is not None else None)
        self.on_status = on_status
        self._lock = threading.Lock()
        self._pass_lock = threading.Lock()   # one pass or one turn-off at a time (no upload lands after a removal)
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._due = 0.0
        self._server_read = set()        # accounts whose server list this run has read
        self._thread = None
        self.status = {"state": "off", "shared": 0, "total": 0, "done": 0, "error": ""}

    # ── asking for a pass ──
    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="meeting-cloud", daemon=True)
            self._thread.start()
            try:
                import meeting_store
                meeting_store.on_change(self.changed)
            except Exception:
                logger.debug("meeting changes not followed", exc_info=True)
        self.kick(STARTUP_DELAY_S)

    def stop(self):
        self._stop.set()
        self._wake.set()

    def kick(self, delay=0.0):
        """A pass in ``delay`` seconds (a sooner one wins)."""
        with self._lock:
            due = time.monotonic() + max(0.0, delay)
            if not self._due or due < self._due:
                self._due = due
        self._wake.set()

    def changed(self, _folder=None):
        """A meeting file was written or a meeting went: a pass shortly after the last such change."""
        with self._lock:
            self._due = time.monotonic() + DEBOUNCE_S
        self._wake.set()

    def _run(self):
        while not self._stop.is_set():
            with self._lock:
                due = self._due
            now = time.monotonic()
            if not due or due > now:
                self._wake.wait(timeout=(due - now) if due else RETRY_S)
                self._wake.clear()
                with self._lock:
                    if not self._due:
                        self._due = time.monotonic()      # the safety-net pass
                continue
            with self._lock:
                self._due = 0.0
            try:
                self.sync()
            except Exception:
                logger.warning("Cloud copy pass failed", exc_info=True)
            with self._lock:
                if not self._due:
                    self._due = time.monotonic() + RETRY_S

    # ── one pass ──
    def _emit(self, **fields):
        self.status = dict(self.status, **fields)
        cb = self.on_status
        if cb is not None:
            try:
                cb(dict(self.status))
            except Exception:
                logger.debug("status not shown", exc_info=True)

    def sync(self):
        """Bring this account's copy in step with the meetings on this computer (or finish a turn-off)."""
        with self._pass_lock:
            self._sync()

    def _sync(self):
        uid = _uid(self._auth)
        if not uid:
            self._emit(state="off", shared=0, total=0, done=0, error="")
            return
        state = _load_state()
        mine = state.get(uid) if isinstance(state.get(uid), dict) else {}
        if mine.get("wipe"):
            try:
                self._wipe(uid)
            except (Unavailable, SignedOut) as e:
                logger.info("Cloud copy removal waits: %s", e)
                self._emit(state="offline", error="removal")
                return
            mine = {}
            state[uid] = mine
            _save_state(state)
        if not enabled(self._cfg_fn(), self._auth):
            self._emit(state="off", shared=0, total=0, done=0, error="")
            return
        if paused(self._cfg_fn()):
            self._emit(state="paused", error="")
            return
        device = device_id()
        if not device:
            self._emit(state="offline", error="device")
            return
        import meeting_store
        meetings = [m for m in meeting_store.list_meetings() if m.get("has_transcript") or m.get("has_notes")]
        active = self._active_fn()
        active = str(Path(active).resolve()) if active else ""
        copied = mine.get("copied") if isinstance(mine.get("copied"), dict) else {}
        try:
            if uid not in self._server_read:
                server = self.api.copies(device)
                # what the server has is what was copied (a copy removed elsewhere is made again)
                copied = {k: {"hash": v, "sig": (copied.get(k) or {}).get("sig") if (copied.get(k) or {}).get("hash") == v else None}
                          for k, v in server.items()}
                self._server_read.add(uid)
            here = {}
            todo = []
            for m in meetings:
                lid = str(m.get("id") or "")
                folder = str(m.get("dir") or "")
                if not lid or (active and str(Path(folder).resolve()) == active):
                    continue
                here[lid] = m
                sig = signature(folder)
                known = copied.get(lid) or {}
                if known.get("sig") == sig and known.get("hash"):
                    continue
                todo.append((lid, m, sig))
            gone = [lid for lid in copied if lid not in here and not (active and lid == Path(active).name)]
            total = len(here)
            self._emit(state="copying" if todo or gone else "ready", total=total,
                       done=total - len(todo), shared=total - len(todo), error="")
            me = self._me_fn() or ""
            for i, (lid, m, sig) in enumerate(todo):
                if self._stop.is_set() or not enabled(self._cfg_fn(), self._auth) or paused(self._cfg_fn()):
                    break
                r = row(m, me)
                if r is None:
                    copied.pop(lid, None)
                    continue
                if (copied.get(lid) or {}).get("hash") != r["content_hash"]:
                    self.api.upload(uid, device, r)
                copied[lid] = {"hash": r["content_hash"], "sig": sig}
                if i % 5 == 4:
                    self._persist(uid, copied)
                self._emit(done=total - len(todo) + i + 1, shared=total - len(todo) + i + 1)
            for lid in gone:
                self.api.remove(device, lid)
                copied.pop(lid, None)
            self._persist(uid, copied)
            stats = usage_stats(meeting_store.list_meetings())
            st = _load_state().get(uid) or {}
            if st.get("stats") != stats:
                self.api.put_stats(uid, device, stats)
                self._persist(uid, copied, stats=stats)
            self._emit(state="ready", shared=sum(1 for k in copied if k in here), total=total, done=total, error="")
        except SignedOut:
            self._persist(uid, copied)
            self._emit(state="offline", error="signed_out")
        except Unavailable as e:
            logger.info("Cloud copy paused: %s", e)
            self._persist(uid, copied)
            self._emit(state="offline", error="network")

    def _persist(self, uid, copied, stats=None):
        state = _load_state()
        mine = state.get(uid) if isinstance(state.get(uid), dict) else {}
        mine = dict(mine, copied=copied)
        if stats is not None:
            mine["stats"] = stats
        state[uid] = mine
        _save_state(state)

    # ── turning it off ──
    def _wipe(self, uid):
        self.api.remove_all(uid)
        for g in self.api.grants():
            self.api.revoke(g["client_id"])

    def turn_off(self):
        """Remove this account's copies and usage numbers from Gusan Cloud and disconnect its assistants. Blocking
        (call it on a worker). True when it went through now; False: it is retried by the next passes."""
        uid = _uid(self._auth)
        if not uid:
            return False
        with self._pass_lock:
            return self._turn_off(uid)

    def _turn_off(self, uid):
        state = _load_state()
        state[uid] = {"wipe": True}
        _save_state(state)
        self._server_read.discard(uid)
        try:
            self._wipe(uid)
        except (Unavailable, SignedOut) as e:
            logger.info("Cloud copy removal waits: %s", e)
            self.kick(60)
            return False
        state = _load_state()
        state[uid] = {}
        _save_state(state)
        self._emit(state="off", shared=0, total=0, done=0, error="")
        return True
