"""How much this computer dictated, counted from Gusan 2.1.12 on (History keeps only the last 200 entries). No Qt.

usage_counts.json: {"since": "2026-11-28", "dictations": 12, "dictation_words": 840}. Only numbers, never what was
said. Read by meeting_cloud.usage_stats (what an assistant can tell with the cloud copy on); nothing leaves the
computer from here.
"""
import threading
from datetime import date

import storage

PATH = storage.path_for("usage_counts.json")
_lock = threading.Lock()


def load():
    data = storage.read_json(str(PATH), {})
    return data if isinstance(data, dict) else {}


def add_dictation(text):
    """One dictation or Smart Action finished with ``text`` (only its word count is kept). Never raises."""
    words = len(str(text or "").split())
    if not words:
        return
    try:
        with _lock:
            data = load()
            data.setdefault("since", date.today().isoformat())
            data["dictations"] = int(data.get("dictations") or 0) + 1
            data["dictation_words"] = int(data.get("dictation_words") or 0) + words
            storage.atomic_write_json(str(PATH), data)
    except Exception:
        pass
