"""Local, offline speaker diarization via sherpa-onnx (Apache-2.0 code).

Turns an audio waveform into speaker turns ``[(start_s, end_s, speaker_id), ...]``
using a pyannote segmentation model (MIT-licensed weights) + a speaker-embedding
model, clustered locally. Runs on CPU by design so it never competes with Whisper
for the GPU's limited VRAM.

Everything is local/offline and degrades gracefully: if sherpa-onnx isn't
installed or the models aren't downloaded yet, ``is_available()`` is False and
callers fall back to an unlabeled transcript. Nothing here ever raises into the
recording pipeline - failures return empty results and are logged.

Two engines read the same two downloaded models (2.1.12, ``engine()``):

  * "fast", the default - one microphone and several people in a room (a hackathon at one laptop:
    French and English, 5 people) came out of the older engine as 47 "speakers", 51% right against
    ElevenLabs Scribe, and took 635 s for 20 minutes. This one runs the segmentation model alone
    (onnxruntime, which faster-whisper already ships) over 10 s windows every 5 s, keeps the stretches
    where exactly one voice talks, takes ONE voice print per piece of at most 3 s (pieces under 1 s get
    their neighbours' voice), groups the prints by spectral clustering with the number of voices read
    off the eigenvalue gap (NME-SC), folds voices with under 15 s of speech into the nearest one and
    smooths sub-second flips. Measured on that recording: 4 speakers, 91% of the speech time on the
    same person as Scribe (minutes 75-85 and 85-95 alike), about 100 s for 20 minutes on a busy 4-core
    laptop (the whole 1 h 45: 6 voices, 5 minutes); on two real two-person calls 98%, two voices, and
    one voice on each call's own sound.
  * "sherpa" - sherpa-onnx's all-in-one pipeline (GUSAN_DIARIZE_ENGINE=sherpa, and what runs when
    onnxruntime or the segmentation model cannot be loaded): a voice print of every 10 s window every
    second, which is where its time went.

NOTE (licensing, before shipping): the segmentation weights are MIT, but the
embedding weights (3D-Speaker ERes2Net, redistributed by sherpa-onnx) carry a
per-model ModelScope license that must be confirmed for commercial use, or
swapped for an explicitly commercial-cleared embedding (e.g. a WeSpeaker/NeMo
model from the same sherpa-onnx release). Tracked as a launch to-do.
"""
import logging
import math
import os
import tarfile
import threading
import urllib.request

import numpy as np

import diarization_proc
import storage

logger = logging.getLogger("transcribe")

SAMPLE_RATE = 16000

# Token-free, commercially-licensed assets from sherpa-onnx GitHub releases.
# Segmentation = pyannote/segmentation-3.0 (MIT). Embedding = 3D-Speaker ERes2Net.
_SEG_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/"
            "speaker-segmentation-models/"
            "sherpa-onnx-pyannote-segmentation-3-0.tar.bz2")
_EMB_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/"
            "speaker-recongition-models/"
            "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx")

_SEG_REL = os.path.join("sherpa-onnx-pyannote-segmentation-3-0", "model.onnx")
_EMB_REL = "embedding.onnx"

_lock = threading.Lock()       # serialize model build + inference
_diarizer = None               # cached OfflineSpeakerDiarization
_diarizer_key = None           # (num_speakers, threshold) the cache was built for
last_error = ""                # why the latest diarize() returned nothing ("" = it did not fail)


def _models_dir():
    return storage.path_for("models/diarization")


def seg_model_path():
    return _models_dir() / _SEG_REL


def emb_model_path():
    return _models_dir() / _EMB_REL


def models_downloaded():
    return seg_model_path().exists() and emb_model_path().exists()


def sherpa_installed():
    try:
        import sherpa_onnx  # noqa: F401
        return True
    except Exception:
        return False


def is_available():
    """True when diarization can actually run right now."""
    return sherpa_installed() and models_downloaded()


DOWNLOAD_TIMEOUT_S = 15        # a connection that sends nothing for this long ends the download with an error
DOWNLOAD_CHUNK = 64 * 1024     # the size of one read: a cancel is looked at between two of them


def _download(url, dest, on_bytes=None, should_cancel=None, timeout=DOWNLOAD_TIMEOUT_S):
    """``url`` into the file ``dest``, in chunks. ``should_cancel()`` is asked before every chunk and a
    yes ends it at once (False); a connection that goes quiet for ``timeout`` seconds, or ends early,
    raises - the pass must never wait for ever on a stalled link. ``on_bytes(done, total)`` (total 0
    when the server did not say). True when the whole file arrived; ``dest`` is removed otherwise."""
    finished = False
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            try:
                total = int(response.headers.get("Content-Length") or 0)
            except (TypeError, ValueError, AttributeError):
                total = 0
            got = 0
            with open(dest, "wb") as out:
                while True:
                    if should_cancel is not None and should_cancel():
                        return False
                    block = response.read(DOWNLOAD_CHUNK)
                    if not block:
                        break
                    out.write(block)
                    got += len(block)
                    if on_bytes is not None:
                        on_bytes(got, total)
            if total and got < total:
                raise OSError("the download ended early (%d of %d bytes)" % (got, total))
        finished = True
        return True
    finally:
        if not finished:
            try:
                os.remove(dest)
            except OSError:
                pass


def download_models(on_progress=None, should_cancel=None, on_bytes=None):
    """Fetch the segmentation + embedding models into the app data dir.

    Safe to call when already present (no-op). Returns True on success. Never
    raises - logs and returns False so the caller can fall back gracefully (also
    after ``should_cancel()`` said yes, which ends it between two chunks).
    ``on_progress(text)``: the status line, at most every 5 points; ``on_bytes(done, total)``: the
    bytes of the speaker model (the 40 MB one the voice prints need; the small segmentation model
    after it goes by without), for a real progress bar (total 0 = not known).
    """
    try:
        d = _models_dir()
        d.mkdir(parents=True, exist_ok=True)

        def bytes_for(label, bar=None):
            """The status line shows the percent (at most every 5 points - a status line is not
            a progress bar); ``bar`` (on_bytes) gets every chunk."""
            seen = [-10]

            def hook(got, total):
                if bar is not None:
                    bar(got, total)
                if not on_progress or total <= 0:
                    return
                pct = min(100, int(got * 100 / total))
                if pct >= seen[0] + 5 or (pct >= 100 and seen[0] < 100):
                    seen[0] = pct
                    on_progress("%s %d%%" % (label, pct))
            return hook

        if not emb_model_path().exists():
            if on_progress:
                on_progress("Downloading speaker model (40 MB)...")
            tmp = d / "embedding.onnx.part"
            if not _download(_EMB_URL, tmp, bytes_for("Downloading speaker model (40 MB)", on_bytes), should_cancel):
                return False
            tmp.replace(emb_model_path())

        if not seg_model_path().exists():
            if on_progress:
                on_progress("Downloading segmentation model (7 MB)...")
            arch = d / "seg.tar.bz2"
            if not _download(_SEG_URL, arch, bytes_for("Downloading segmentation model (7 MB)"), should_cancel):
                return False
            with tarfile.open(arch) as tf:
                tf.extractall(d)
            try:
                arch.unlink()
            except OSError:
                pass

        return models_downloaded()
    except Exception as e:
        logger.warning("Diarization model download failed: %s", e)
        return False


def _seg_model_for_speed():
    """Prefer the int8-quantized segmentation model (smaller + faster on CPU)
    when present, else the full one."""
    int8 = _models_dir() / "sherpa-onnx-pyannote-segmentation-3-0" / "model.int8.onnx"
    return str(int8) if int8.exists() else str(seg_model_path())


def _build_diarizer(num_speakers, threshold):
    import sherpa_onnx
    # Recording is finished by the time diarization runs, so use plenty of CPU
    # threads to keep the post-meeting wait short.
    # (the child process of diarization_proc passes its own count)
    nthreads = (int(os.environ.get(diarization_proc.ENV_THREADS) or 0)
                or max(2, min(8, (os.cpu_count() or 4))))
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=_seg_model_for_speed()),
            num_threads=nthreads),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(emb_model_path()), num_threads=nthreads),
        clustering=sherpa_onnx.FastClusteringConfig(
            # num_clusters>0 pins a known speaker count; -1 lets the threshold
            # decide. A higher threshold merges more aggressively (fewer
            # speakers) - 0.7 is a saner meeting default than the 0.5 the
            # examples ship (which over-splits).
            num_clusters=int(num_speakers) if num_speakers and num_speakers > 0 else -1,
            threshold=float(threshold)),
        min_duration_on=0.3,
        min_duration_off=0.5,
    )
    return sherpa_onnx.OfflineSpeakerDiarization(config)


def diarize(audio, num_speakers=None, threshold=0.7, on_progress=None, should_cancel=None):
    """Diarize 16 kHz mono float32 ``audio`` into speaker turns.

    Returns a list of ``(start_s, end_s, speaker_id)`` sorted by start time, or
    ``[]`` if diarization is unavailable, the audio is too short, or anything
    fails. Never raises. ``on_progress(done, total)`` receives the progress (the
    fast engine: thousandths of its work; sherpa: its chunks, when the installed
    version supports a callback).

    The work runs in a child process (diarization_proc): sherpa's process()
    keeps the interpreter lock for its whole run, which froze the window for
    minutes. ``should_cancel()`` (polled about 4 times a second) ends it early.

    ``num_speakers`` pins the number of voices in both engines; ``threshold`` is the
    "sherpa" engine's clustering threshold only (the fast engine reads the number of
    voices off the voice prints themselves - see ``engine()``).
    """
    global last_error
    last_error = ""
    if not is_available():
        last_error = "unavailable"
        return []
    try:
        audio = np.asarray(audio, dtype=np.float32)
    except Exception:
        last_error = "bad audio"
        return []
    if audio.ndim > 1:
        audio = audio.reshape(audio.shape[0], -1).mean(axis=1)
    if len(audio) < SAMPLE_RATE:  # < 1s: nothing meaningful to cluster
        last_error = "too short"
        return []

    if diarization_proc.isolation_enabled():
        turns, error = diarization_proc.run(audio, num_speakers, threshold,
                                            on_progress, should_cancel, sample_rate=SAMPLE_RATE)
        last_error = error
        return turns

    if engine() == ENGINE_FAST:
        try:
            with _lock:
                return _diarize_fast(audio, num_speakers, on_progress)
        except FastUnavailable as e:
            logger.info("Speaker pass: the fast engine cannot run here (%s); the older one runs", e)
        except Exception as e:
            last_error = str(e)[:200] or type(e).__name__
            logger.warning("Diarization failed: %s", e)
            return []

    global _diarizer, _diarizer_key
    key = (int(num_speakers) if num_speakers else 0, round(float(threshold), 3))
    try:
        callback = None
        if on_progress is not None:
            def callback(*args):
                # sherpa passes (num_processed_chunks, num_total_chunks[, arg]).
                try:
                    if len(args) >= 2:
                        on_progress(int(args[0]), max(1, int(args[1])))
                except Exception:
                    pass
                return 0
        with _lock:
            if _diarizer is None or _diarizer_key != key:
                _diarizer = _build_diarizer(num_speakers, threshold)
                _diarizer_key = key
            if callback is not None:
                try:
                    result = _diarizer.process(audio, callback=callback).sort_by_start_time()
                except TypeError:
                    # Older sherpa without the callback kwarg.
                    result = _diarizer.process(audio).sort_by_start_time()
            else:
                result = _diarizer.process(audio).sort_by_start_time()
        return [(float(r.start), float(r.end), int(r.speaker)) for r in result]
    except Exception as e:
        last_error = str(e)[:200] or type(e).__name__
        logger.warning("Diarization failed: %s", e)
        return []


# ── the fast engine: segmentation, one voice print per piece, spectral clustering ──
# (the module notes say why; every step below is plain numpy on plain lists, tested without the models)

ENV_ENGINE = "GUSAN_DIARIZE_ENGINE"      # "sherpa": the older all-in-one engine
ENGINE_FAST = "fast"
ENGINE_SHERPA = "sherpa"

SEG_WINDOW = 160000          # the segmentation model reads 10 s at a time ...
SEG_STEP_S = 5.0             # ... every 5 s, and only the middle 5 s of each window are used
SEG_SHIFT = 270              # samples per frame of the model's output (16.9 ms)
SEG_CENTRE = 495             # the middle of frame 0, in samples (a frame sees 991 samples)
SEG_BATCH = 8                # windows per model call
# The model's 7 classes per frame: which of the window's 3 local voices talk (two at most).
_POWERSET = ((), (0,), (1,), (2,), (0, 1), (0, 2), (1, 2))
PIECE_MAX_S = 3.0            # one voice's stretch longer than this is cut into equal pieces
PIECE_MIN_S = 1.0            # a piece shorter than this gets no voice print: it takes its neighbours' voice
FLIP_S = 1.0                 # a turn this short between two turns of one other voice is that voice
GAP_S = 1.5                  # a pause up to this long between two turns is shared out between them
VOICE_MIN_S = 15.0           # a voice with less speech than this joins the most similar one ...
VOICE_MIN_FLOOR_S = 4.0      # ... a short recording asks less: VOICE_MIN_SHARE of its speech, never under this
VOICE_MIN_SHARE = 0.05
MAX_SPEAKERS = 8
SPECTRAL_MAX_POINTS = 1000   # more voice prints than this (about 50 minutes of talk): an even sample is clustered
SPECTRAL_MIN_POINTS = 12     # fewer than this: plain average linkage at AHC_THRESHOLD
AHC_THRESHOLD = 0.3          # average cosine similarity under which two groups are two voices
MERGE_COS = 0.8              # two voices whose average prints are this alike are one (different people: 0.66 at most)
_P_SHARES = (0.02, 0.04, 0.06, 0.08, 0.1, 0.15, 0.2, 0.25)    # neighbour counts tried, as shares of the prints


class FastUnavailable(Exception):
    """The fast engine cannot run on this computer (onnxruntime or the segmentation model will not load)."""


def engine(environ=None):
    """"fast" (the default) or "sherpa" (GUSAN_DIARIZE_ENGINE=sherpa: the older all-in-one engine)."""
    environ = os.environ if environ is None else environ
    value = str(environ.get(ENV_ENGINE, "") or "").strip().lower()
    return ENGINE_SHERPA if value == ENGINE_SHERPA else ENGINE_FAST


def window_starts(samples, step_s=SEG_STEP_S, sr=SAMPLE_RATE):
    """Sample offsets of the segmentation windows over ``samples`` samples (the last one may run past the end:
    it is padded with silence)."""
    hop = int(step_s * sr)
    n = int(samples)
    if n <= 0:
        return []
    return list(range(0, max(1, n - SEG_WINDOW + hop), hop))


def window_span(index, starts_s, total_s, step_s=SEG_STEP_S):
    """The part [lo, hi) of window ``index`` that is used: its middle ``step_s`` seconds (the first window from
    its start, the last one to its end), so every moment is read by exactly one window."""
    half = (SEG_WINDOW / float(SAMPLE_RATE) - step_s) / 2.0
    start = starts_s[index]
    lo = start + (half if index > 0 else 0.0)
    hi = start + SEG_WINDOW / float(SAMPLE_RATE) - (half if index < len(starts_s) - 1 else 0.0)
    return lo, min(hi, total_s)


def runs_in_window(classes, start_s, lo_s, hi_s, window_index, sr=SAMPLE_RATE):
    """[(start_s, end_s, window_index, local voice)] of one window: the runs of frames in [lo_s, hi_s) where
    exactly ONE of the window's local voices talks (two at once, or nobody, ends a run). ``classes``: the
    model's best class per frame (an index into _POWERSET)."""
    out = []
    cur, began, last_t = None, 0.0, None
    for f, c in enumerate(classes):
        t = start_s + (f * SEG_SHIFT + SEG_CENTRE) / float(sr)
        if t < lo_s:
            continue
        if t >= hi_s:
            break
        try:
            who = _POWERSET[int(c)]
        except (IndexError, ValueError, TypeError):
            who = ()
        voice = who[0] if len(who) == 1 else None
        if voice != cur:
            if cur is not None:
                out.append((began, t, window_index, cur))
            cur, began = voice, t
        last_t = t
    if cur is not None and last_t is not None:
        out.append((began, min(hi_s, last_t + SEG_SHIFT / float(sr)), window_index, cur))
    return out


def split_pieces(runs, max_len=PIECE_MAX_S):
    """Each run cut into equal pieces of at most ``max_len`` seconds (one voice print of a long stretch
    averages over too much; a turn change the model missed stays inside one short piece)."""
    out = []
    for s, e, w, v in runs:
        length = e - s
        if length <= 0:
            continue
        n = max(1, int(math.ceil(length / max_len - 1e-9)))
        step = length / n
        for i in range(n):
            out.append((s + i * step, e if i == n - 1 else s + (i + 1) * step, w, v))
    return out


def _renumber(labels):
    """Labels as 0, 1, 2 ... in order of first appearance."""
    seen = {}
    return [seen.setdefault(int(x), len(seen)) for x in labels]


def _ahc(X, threshold):
    """Average-linkage grouping of the unit rows of ``X`` on cosine similarity; two groups stop merging when
    their average similarity is under ``threshold``."""
    n = len(X)
    S = np.asarray(X @ X.T, dtype=np.float64)
    np.fill_diagonal(S, -np.inf)
    size = np.ones(n)
    label = np.arange(n)
    for _ in range(n - 1):
        i, j = divmod(int(np.argmax(S)), n)
        if S[i, j] < threshold:
            break
        row = (size[i] * S[i] + size[j] * S[j]) / (size[i] + size[j])
        S[i] = row
        S[:, i] = row
        S[i, i] = -np.inf
        S[j] = -np.inf
        S[:, j] = -np.inf
        size[i] += size[j]
        label[label == j] = i
    return _renumber(label)


def _ahc_to(X, k):
    """Average linkage down to at most ``k`` groups (a known number of voices)."""
    for thr in np.arange(0.95, -1.0, -0.05):
        labels = _ahc(X, float(thr))
        if len(set(labels)) <= k:
            return labels
    return [0] * len(X)


def _kmeans(E, k, seed=0, restarts=5, iters=60):
    """Plain k-means on the rows of ``E`` (k-means++ starts, the best of ``restarts``); the same answer every
    time for one seed."""
    rng = np.random.default_rng(seed)
    n = len(E)
    best, best_cost = None, None
    for _ in range(restarts):
        centres = [E[int(rng.integers(n))]]
        for _c in range(1, k):
            d = np.min(((E[:, None, :] - np.asarray(centres)[None]) ** 2).sum(-1), axis=1)
            total = float(d.sum())
            centres.append(E[int(rng.choice(n, p=d / total))] if total > 0 else E[int(rng.integers(n))])
        C = np.asarray(centres)
        lab = np.zeros(n, dtype=int)
        for _it in range(iters):
            lab = np.argmin(((E[:, None, :] - C[None]) ** 2).sum(-1), axis=1)
            new = np.stack([E[lab == j].mean(0) if np.any(lab == j) else C[j] for j in range(k)])
            if np.allclose(new, C):
                break
            C = new
        cost = float(((E - C[lab]) ** 2).sum())
        if best_cost is None or cost < best_cost:
            best, best_cost = lab, cost
    return best


def _laplacian_eigs(S, p):
    """Eigenvalues (ascending) and eigenvectors of the Laplacian of the graph that links every point to its
    ``p`` most similar ones."""
    n = len(S)
    A = np.zeros_like(S)
    nearest = np.argsort(-S, axis=1)[:, :p]
    A[np.repeat(np.arange(n), p), nearest.reshape(-1)] = 1.0
    A = 0.5 * (A + A.T)
    np.fill_diagonal(A, 0.0)
    return np.linalg.eigh(np.diag(A.sum(1)) - A)


def spectral_labels(X, max_k=MAX_SPEAKERS, k=None):
    """Spectral clustering of the unit rows of ``X``: the number of voices is where the Laplacian's eigenvalues
    jump most, with the neighbour count that makes that jump clearest (NME-SC, Park et al. 2019). ``k``: a
    known number of voices. Returns (labels, number of voices)."""
    n = len(X)
    S = np.asarray(X @ X.T, dtype=np.float64)
    top = min(int(max_k), n - 1)
    best = None
    for share in _P_SHARES:
        p = max(2, int(n * share))
        if p >= n:
            continue
        w, v = _laplacian_eigs(S, p)
        gaps = np.diff(w[:top + 1])
        if not len(gaps):
            continue
        score = p / (float(gaps.max()) / (float(w[-1]) + 1e-10) + 1e-10)
        if best is None or score < best[0]:
            best = (score, w, v)
    if best is None:
        return [0] * n, 1
    _score, w, v = best
    if k is None:
        k = int(np.argmax(np.diff(w[:top + 1]))) + 1
    k = max(1, min(int(k), n))
    if k == 1:
        return [0] * n, 1
    return _renumber(_kmeans(v[:, :k], k)), k


def min_voice_seconds(total_speech):
    """How much speech a voice needs to count as a person: VOICE_MIN_S, or for a short recording
    VOICE_MIN_SHARE of its speech, never under VOICE_MIN_FLOOR_S."""
    return max(VOICE_MIN_FLOOR_S, min(VOICE_MIN_S, VOICE_MIN_SHARE * max(0.0, float(total_speech))))


def fold_small(X, labels, seconds, min_s):
    """A voice with less than ``min_s`` seconds of speech joins the voice whose average print is most like its
    own (a cough, a laugh or a door is not a person); with no voice that big, everyone is one voice."""
    lab = np.asarray(labels)
    seconds = np.asarray(seconds, dtype=np.float64)
    voices = sorted(set(lab.tolist()))
    big = [g for g in voices if float(seconds[lab == g].sum()) >= min_s]
    if not big:
        return [0] * len(lab)
    if len(big) == len(voices):
        return _renumber(lab.tolist())
    centre = {g: X[lab == g].mean(0) for g in big}
    for g in voices:
        if g in big:
            continue
        m = X[lab == g].mean(0)
        target = max(big, key=lambda b: float(m @ centre[b]) / (float(np.linalg.norm(centre[b])) + 1e-9))
        lab[lab == g] = target
    return _renumber(lab.tolist())


def merge_alike(X, labels, cos=None):
    """Two voices whose average prints are nearly the same (cosine at least ``cos``, MERGE_COS) are one voice:
    the neighbour graph can fall apart into pieces of one voice that differ in something else (their length,
    the room), and the eigenvalue gap then counts each piece. Different people measured 0.66 at most."""
    cos = MERGE_COS if cos is None else cos
    lab = np.asarray(labels).copy()
    while True:
        voices = sorted(set(lab.tolist()))
        if len(voices) < 2:
            return _renumber(lab.tolist())
        C = np.stack([X[lab == g].mean(0) for g in voices])
        C /= np.maximum(np.linalg.norm(C, axis=1, keepdims=True), 1e-9)
        sim = C @ C.T
        np.fill_diagonal(sim, -np.inf)
        a, b = divmod(int(np.argmax(sim)), len(voices))
        if sim[a, b] < cos:
            return _renumber(lab.tolist())
        lab[lab == voices[b]] = voices[a]


def _nearest_voice(X, pick, sub):
    """Every row of ``X`` given the voice (of ``sub``, the labels of the rows ``pick``) whose average print is
    most similar."""
    sub = np.asarray(sub)
    voices = sorted(set(sub.tolist()))
    C = np.stack([X[pick][sub == g].mean(0) for g in voices])
    C /= np.maximum(np.linalg.norm(C, axis=1, keepdims=True), 1e-9)
    return [voices[int(i)] for i in np.argmax(X @ C.T, axis=1)]


def _keep_biggest(X, labels, seconds, keep):
    """Fold the voice with the least speech into the most similar one until ``keep`` are left."""
    lab = np.asarray(labels)
    seconds = np.asarray(seconds, dtype=np.float64)
    while len(set(lab.tolist())) > keep:
        voices = sorted(set(lab.tolist()))
        small = min(voices, key=lambda g: float(seconds[lab == g].sum()))
        m = X[lab == small].mean(0)
        target = max((g for g in voices if g != small), key=lambda g: float(m @ X[lab == g].mean(0)))
        lab[lab == small] = target
    return lab.tolist()


def cluster_voices(X, seconds, num_speakers=None, max_k=MAX_SPEAKERS):
    """A voice id (0, 1, 2 ... in order of first appearance) per voice print - the rows of ``X``, unit length;
    ``seconds``: the speech behind each. Spectral clustering (average linkage for a handful of prints), voices
    that are nearly the same joined (merge_alike), voices with too little speech folded in (min_voice_seconds),
    at most ``max_k``. A long recording is clustered on
    an even sample of SPECTRAL_MAX_POINTS prints and the others take the nearest voice. ``num_speakers``: a
    known number of voices (nothing is folded then)."""
    X = np.asarray(X, dtype=np.float64)
    n = len(X)
    if n == 0:
        return []
    if n == 1:
        return [0]
    k = int(num_speakers) if num_speakers and int(num_speakers) > 0 else None
    if n < SPECTRAL_MIN_POINTS:
        labels = _ahc(X, AHC_THRESHOLD) if k is None else _ahc_to(X, k)
    else:
        if n > SPECTRAL_MAX_POINTS:
            pick = np.unique(np.linspace(0, n - 1, SPECTRAL_MAX_POINTS).round().astype(int))
        else:
            pick = np.arange(n)
        sub, _k = spectral_labels(X[pick], max_k=max_k, k=k)
        labels = _nearest_voice(X, pick, sub) if len(pick) < n else sub
    if k is None:
        labels = merge_alike(X, labels)
        labels = fold_small(X, labels, seconds, min_voice_seconds(float(np.sum(seconds))))
    if len(set(labels)) > max_k:
        labels = _keep_biggest(X, labels, seconds, max_k)
    return _renumber(labels)


def label_short_pieces(pieces, labels):
    """``labels`` (None for a piece without a voice print) completed: such a piece takes the voice of the
    nearest piece of the SAME local voice in the same window (the model heard one voice there), else of the
    nearest piece in time."""
    import bisect
    out = list(labels)
    known = sorted((i for i, x in enumerate(labels) if x is not None), key=lambda i: pieces[i][0])
    if not known:
        return out
    starts = [pieces[i][0] for i in known]
    same = {}
    for j in known:
        same.setdefault((pieces[j][2], pieces[j][3]), []).append(j)

    def gap(i, j):
        return max(pieces[j][0] - pieces[i][1], pieces[i][0] - pieces[j][1], 0.0)
    for i, x in enumerate(labels):
        if x is not None:
            continue
        mates = same.get((pieces[i][2], pieces[i][3]))
        if mates:
            out[i] = labels[min(mates, key=lambda j: gap(i, j))]
            continue
        at = bisect.bisect_left(starts, pieces[i][0])
        near = [known[k] for k in (at - 1, at) if 0 <= k < len(known)]
        out[i] = labels[min(near, key=lambda j: gap(i, j))]
    return out


def smooth_turns(turns, short=FLIP_S, gap=GAP_S):
    """Turns in time order; a turn shorter than ``short`` between two turns of one other voice (with little
    in between) is given to that voice, neighbours of one voice are joined, and a pause of up to ``gap``
    seconds between two turns is shared out between them (its words belong to one of the two)."""
    turns = sorted((float(s), float(e), int(k)) for s, e, k in turns if e > s)
    for i in range(1, len(turns) - 1):
        s, e, k = turns[i]
        before, after = turns[i - 1], turns[i + 1]
        if e - s < short and before[2] == after[2] != k and after[0] - before[1] < short + 1.0:
            turns[i] = (s, e, before[2])
    merged = []
    for s, e, k in turns:
        if merged and merged[-1][2] == k and s - merged[-1][1] <= gap:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e), k)
        else:
            merged.append((s, e, k))
    out = []
    for s, e, k in merged:
        if out and 0.0 < s - out[-1][1] <= gap:
            mid = (out[-1][1] + s) / 2.0
            out[-1] = (out[-1][0], mid, out[-1][2])
            s = mid
        out.append((s, e, k))
    return out


def _seg_session(threads):
    """The segmentation model on onnxruntime (FastUnavailable when either will not load)."""
    try:
        import onnxruntime
    except Exception as e:
        raise FastUnavailable("onnxruntime: %s" % (str(e)[:80] or type(e).__name__))
    try:
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = int(threads)
        options.inter_op_num_threads = 1
        return onnxruntime.InferenceSession(_seg_model_for_speed(), options, providers=["CPUExecutionProvider"])
    except Exception as e:
        raise FastUnavailable("segmentation model: %s" % (str(e)[:80] or type(e).__name__))


def _diarize_fast(audio, num_speakers=None, on_progress=None):
    """The fast engine on 16 kHz mono float32 ``audio``: [(start_s, end_s, speaker_id)] in time order ([] when
    nobody talks). ``on_progress(done, total)``: thousandths of the work (the segmentation is the first fifth)."""
    import time
    nthreads = (int(os.environ.get(diarization_proc.ENV_THREADS) or 0)
                or max(2, min(8, (os.cpu_count() or 4))))
    t0 = time.monotonic()
    session = _seg_session(nthreads)
    feed = session.get_inputs()[0].name

    def tell(done):
        if on_progress is not None:
            try:
                on_progress(int(done), 1000)
            except Exception:
                pass

    audio = np.asarray(audio, dtype=np.float32)
    total_s = len(audio) / float(SAMPLE_RATE)
    starts = window_starts(len(audio))
    starts_s = [s / float(SAMPLE_RATE) for s in starts]
    runs = []
    for b in range(0, len(starts), SEG_BATCH):
        batch = []
        for st in starts[b:b + SEG_BATCH]:
            x = audio[st:st + SEG_WINDOW]
            if len(x) < SEG_WINDOW:
                x = np.pad(x, (0, SEG_WINDOW - len(x)))
            batch.append(x)
        y = session.run(None, {feed: np.stack(batch)[:, None, :]})[0]
        for j in range(len(batch)):
            w = b + j
            lo, hi = window_span(w, starts_s, total_s)
            runs += runs_in_window(np.argmax(y[j], axis=1), starts_s[w], lo, hi, w)
        tell(200 * min(len(starts), b + SEG_BATCH) // max(1, len(starts)))
    session = None
    t_seg = time.monotonic() - t0
    pieces = split_pieces(runs)
    want = [i for i, p in enumerate(pieces) if p[1] - p[0] >= PIECE_MIN_S]
    if not pieces:
        return []
    labels = [None] * len(pieces)
    if want:
        extractor = build_extractor(nthreads)
        X = np.zeros((len(want), int(extractor.dim)), np.float32)
        for r, i in enumerate(want):
            s, e = pieces[i][0], pieces[i][1]
            X[r] = np.asarray(voice_print(extractor, audio[int(s * SAMPLE_RATE):int(e * SAMPLE_RATE)]), np.float32)
            tell(200 + 790 * (r + 1) // len(want))
        extractor = None
        X = np.nan_to_num(X, nan=0.0, posinf=0.0, neginf=0.0)     # (one bad print must not spoil every similarity)
        X /= np.maximum(np.linalg.norm(X, axis=1, keepdims=True), 1e-9)
        ids = cluster_voices(X, [pieces[i][1] - pieces[i][0] for i in want], num_speakers)
        for r, i in enumerate(want):
            labels[i] = ids[r]
        labels = label_short_pieces(pieces, labels)
    else:
        labels = [0] * len(pieces)            # only short bits of speech: too little to tell voices apart
    turns = smooth_turns([(p[0], p[1], k) for p, k in zip(pieces, labels) if k is not None])
    tell(1000)
    logger.info("Speaker pass (fast engine): %.0f s of audio, %d windows, %d voice prints, %d voices "
                "(segmentation %.0f s, all %.0f s)", total_s, len(starts), len(want),
                len(set(k for _s, _e, k in turns)), t_seg, time.monotonic() - t0)
    return turns


# ── one voice print per stretch of speech (voice_prints.py decides which stretches) ──

VOICE_MIN_SEC = 1.0        # a stretch shorter than this has no voice print
VOICE_MIN_RMS = 0.001      # a stretch quieter than this (about -60 dBFS) is silence


def voice_threads():
    """How many CPU threads the voice-print child gets on this computer."""
    return diarization_proc.voice_threads()


def build_extractor(threads=None):
    """The speaker model alone (sherpa-onnx's embedding extractor): turns a stretch of speech
    into one voice print. ``threads``: how many CPU threads it may use."""
    import sherpa_onnx
    count = int(threads or 0) or max(1, min(4, (os.cpu_count() or 4) // 4))
    config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(emb_model_path()), num_threads=count)
    return sherpa_onnx.SpeakerEmbeddingExtractor(config)


def voice_print(extractor, samples):
    """The voice print (a list of floats) of 16 kHz mono float32 ``samples``."""
    stream = extractor.create_stream()
    stream.accept_waveform(SAMPLE_RATE, samples)
    stream.input_finished()
    return [float(x) for x in extractor.compute(stream)]


def _spans_to_audio(audio, spans):
    """The stretches of ``audio`` joined into one float32 array, and how many samples each took
    (0 = nothing to embed: silent, shorter than VOICE_MIN_SEC, or past the end of the sound)."""
    a = np.asarray(audio)
    if a.ndim > 1:
        a = a.reshape(a.shape[0], -1).mean(axis=1)
    scale = np.float32(1.0 / 32767.0) if a.dtype.kind in "iu" else None
    pieces, lengths = [], []
    for start, end in spans:
        i0 = max(0, int(round(float(start) * SAMPLE_RATE)))
        i1 = min(len(a), int(round(float(end) * SAMPLE_RATE)))
        if i1 - i0 < VOICE_MIN_SEC * SAMPLE_RATE:
            lengths.append(0)
            continue
        x = a[i0:i1].astype(np.float32)
        if scale is not None:
            x *= scale
        if float(np.sqrt(np.mean(x * x))) < VOICE_MIN_RMS:
            lengths.append(0)
            continue
        pieces.append(x)
        lengths.append(len(x))
    joined = np.concatenate(pieces) if pieces else np.zeros(0, np.float32)
    return joined, lengths


def embed_spans(audio, spans, on_progress=None, should_cancel=None):
    """One voice print per ``(start_s, end_s)`` stretch of ``audio`` (16 kHz mono, int16 or
    float). Returns ``(vectors, error)``: ``vectors`` has one entry per stretch - a list of floats,
    or None for a stretch with nothing to embed (silent, under a second, past the end of the
    sound) - and ``error`` is "" when all are done, else a short reason ("cancelled", "app
    quitting", "timed out", "stalled", "unavailable" ...); on an error ``vectors`` holds the
    stretches that were finished (a prefix), so a later try can go on from there. Never raises.
    ``on_progress(done, total)`` counts stretches. Like diarize() it runs in a child process (the
    model call holds the interpreter lock) and sets ``last_error``."""
    global last_error
    last_error = ""
    spans = list(spans or [])
    if not spans:
        return [], ""
    if not is_available():
        last_error = "unavailable"
        return [], last_error
    try:
        joined, lengths = _spans_to_audio(audio, spans)
    except Exception as e:
        last_error = "bad audio"
        logger.warning("Voice prints: the audio could not be read: %s", e)
        return [], last_error
    if not any(lengths):
        return [None] * len(spans), ""
    if diarization_proc.isolation_enabled():
        vectors, error = diarization_proc.run_voices(joined, lengths, on_progress, should_cancel,
                                                     sample_rate=SAMPLE_RATE)
    else:
        vectors, error = _embed_in_process(joined, lengths, on_progress, should_cancel)
    last_error = error
    return vectors, error


def _embed_in_process(joined, lengths, on_progress, should_cancel):
    """embed_spans without a child process (GUSAN_DIARIZE_IN_PROCESS=1: tests, debugging)."""
    vectors = []
    try:
        extractor = build_extractor(diarization_proc.voice_threads())
        pos = 0
        for i, n in enumerate(lengths):
            if diarization_proc.cancelled_for_quit():
                return vectors, "app quitting"
            if should_cancel is not None and should_cancel():
                return vectors, "cancelled"
            if n > 0:
                vectors.append(voice_print(extractor, joined[pos:pos + n]))
                pos += n
            else:
                vectors.append(None)
            if on_progress is not None:
                try:
                    on_progress(i + 1, len(lengths))
                except Exception:
                    pass
        return vectors, ""
    except Exception as e:
        logger.warning("Voice prints failed: %s", e)
        return vectors, str(e)[:200] or type(e).__name__


def attribute_segments(segments, turns, offset=0.0):
    """Label transcript ``segments`` with speakers from diarization ``turns``.

    ``segments``: iterable of dicts with ``start``/``end`` (seconds) and ``text``.
    ``turns``: ``[(start, end, speaker_id), ...]`` from :func:`diarize`.
    ``offset``: seconds to add to each segment's time before matching, when the
    segment clock and the diarized-audio clock have a known shift.

    Each segment is assigned the speaker with the maximum *time overlap* (not the
    midpoint - a segment can straddle a turn boundary). Returns a new list of
    segments with an added ``speaker`` key (int, or None when no turn overlaps).
    """
    out = []
    for seg in segments:
        s = float(seg.get("start", 0.0)) + offset
        e = float(seg.get("end", s)) + offset
        best_spk, best_overlap = None, 0.0
        nearest_spk, nearest_gap = None, float("inf")
        for (ts, te, spk) in turns:
            overlap = min(e, te) - max(s, ts)
            if overlap > best_overlap:
                best_overlap, best_spk = overlap, spk
            gap = max(ts - e, s - te, 0.0)  # 0 if overlapping, else time distance
            if gap < nearest_gap:
                nearest_gap, nearest_spk = gap, spk
        labeled = dict(seg)
        # Prefer the max-overlap speaker; if a segment falls in a gap between
        # turns, snap it to the nearest turn rather than leaving it unlabeled.
        # Only None when there are no turns at all.
        labeled["speaker"] = best_spk if best_spk is not None else nearest_spk
        out.append(labeled)
    return out


def speaker_label_map(labeled_segments, names=None):
    """{speaker id: "Speaker N"} in first-appearance order - the numbering
    build_speaker_transcript uses - for every id not already in ``names``. Pass
    it (merged into ``names``) to several build_speaker_transcript calls to keep
    "Speaker 2" the same person across the parts of one meeting; a later step
    can swap a label for a name read off the shared screen the same way."""
    names = names or {}
    out = {}
    for seg in labeled_segments:
        if not (seg.get("text") or "").strip():
            continue
        spk = seg.get("speaker")
        if spk is None or spk in names or spk in out:
            continue
        out[spk] = f"Speaker {len(out) + 1}"
    return out


def build_speaker_transcript(labeled_segments, names=None):
    """Render labeled segments as a readable, speaker-grouped transcript:

        Speaker 1: ...
        Speaker 2: ...

    Consecutive segments from the same speaker are merged into one block.
    Speaker ids are renumbered to stable 1-based labels in first-appearance
    order; ``names`` may override a label for a given speaker id (e.g.
    ``{0: "You"}``); an unmatched (None) speaker renders as "Speaker ?".
    """
    names = names or {}
    label_map = {}
    next_label = [1]

    def name_for(spk):
        if spk in names:
            return names[spk]
        if spk is None:
            return "Speaker ?"
        if spk not in label_map:
            label_map[spk] = next_label[0]
            next_label[0] += 1
        return f"Speaker {label_map[spk]}"

    lines = []
    cur, parts = object(), []  # sentinel cur so the first segment always starts a block
    for seg in labeled_segments:
        txt = (seg.get("text") or "").strip()
        if not txt:
            continue
        spk = seg.get("speaker")
        if spk != cur and parts:
            lines.append(f"{name_for(cur)}: {' '.join(parts)}")
            parts = []
        cur = spk
        parts.append(txt)
    if parts:
        lines.append(f"{name_for(cur)}: {' '.join(parts)}")
    return "\n".join(lines)
