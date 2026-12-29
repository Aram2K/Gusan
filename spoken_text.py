"""What people say aloud about how their words should be written, written that way.

"anna dot petrov at example dot com", "user underscore id", "Gusan, G U S A N", "Tuesday, no, Wednesday",
"new paragraph": the speech engines write some of these and leave others as words, each its own way. This runs
after them, on every dictation, on this computer (Privacy mode too), in well under a millisecond.

Rules it keeps to:

* **Only what is unmistakable.** "There's a dot on the map", "slash the budget", "a new line of products" stay. Each
  rule needs its own evidence: a known web ending, a word on both sides, a comma before "no".
* **Nothing is ever added** that wasn't said, and no word is replaced by a guess: a spelled name replaces the word
  before it only when the two are plainly the same name.
* What needs judgement ("actually, let's just...") is left alone and reported by :func:`needs_judgement`, so the app
  can ask a language model for that one sentence (smart_dictation.py).

Pure standard library, no project imports.
"""
import difflib
import re

TLD = ("com|org|net|edu|gov|io|ai|app|dev|xyz|co|uk|fr|de|eu|es|it|ru|am|ch|be|nl|ca|au|info|biz|tech|online|store|"
       "shop|site|cloud|me|tv|gg|fm")
# Endings that are also everyday words: only after a name that already has a dot, or "www".
_WORDY_TLD = {"me", "it", "es", "am", "be", "de", "au", "ca", "shop", "store", "site", "online", "cloud", "info",
              "tech", "co", "uk"}
EXT = ("json|js|jsx|ts|tsx|py|md|txt|pdf|docx|doc|xlsx|xls|pptx|csv|html|css|png|jpg|jpeg|svg|gif|mp3|mp4|wav|m4a|"
       "yaml|yml|toml|xml|sql|sh|exe|zip|env|log|ini|conf|cfg|rs|go|cpp|java|rb|php")
_DOT = r"(?:dot|point|punto|ponto|punkt|точка|dot\.)"
_AT = r"(?:at|arobase|arrobas?|chiocciola|собака|at sign|@)"
_SURE_AT = r"(?:arobase|arrobas?|chiocciola|собака|at sign|@)"
_DET = {"a", "an", "the", "this", "that", "these", "those", "every", "each", "any", "another", "one", "no", "my",
        "your", "our", "their", "his", "her", "its", "some", "old", "le", "la", "les", "un", "une", "ce", "cette",
        "bon", "mon", "ton", "son", "el", "los", "las", "una", "der", "die", "das", "ein", "eine", "and", "or", "of",
        "is", "to", "with", "big", "little", "small", "red", "black", "first", "last", "whole", "same"}
_NOT_A_MAILBOX = {"look", "looking", "looked", "shop", "shopping", "see", "work", "works", "working", "worked", "buy",
                  "bought", "sign", "log", "order", "ordered", "book", "booked", "find", "found", "read", "is", "are",
                  "me", "us", "it", "out", "up", "in", "available", "hosted", "here", "there", "them", "him", "her",
                  "live", "online", "lives", "page", "site", "website", "account", "stay", "arrive", "start",
                  "prices", "deals", "people", "team", "everyone", "job", "address"}

_MAILBOX = ("(?:info|support|sales|hello|contact|billing|admin|orders|press|careers|jobs|help|office|noreply|no-reply|accounts|"
            "invoices|privacy|legal|security|newsletter|bookings|reservations|marketing|hr)")

_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen".split())}
_UNITS["oh"] = 0
_TENS = {w: (i + 2) * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
_NUMWORD = "(?:%s)" % "|".join(sorted(list(_UNITS) + list(_TENS) + ["hundred"], key=len, reverse=True))
_NUM = r"(?:\d+(?:[.,]\d+)?|%s(?:[ -](?:and )?%s)*)" % (_NUMWORD, _NUMWORD)


def _number(s):
    """'130', 'one thirty', 'one hundred and thirty', 'seventy-five', 'eighty' -> '130'... None when not one number."""
    s = s.strip().lower()
    if re.fullmatch(r"\d+(?:[.,]\d+)?", s):
        return s
    total = None
    for w in re.split(r"[ -]+", s):
        if w == "and":
            continue
        if w == "hundred":
            total = (total or 1) * 100
        elif w in _TENS:
            total = _TENS[w] if total is None else total * 100 + _TENS[w] if total < 10 else total + _TENS[w]
        elif w in _UNITS:
            v = _UNITS[w]
            if total is None:
                total = v
            elif total % 100 == 0 or (total % 10 == 0 and v < 10):
                total += v
            else:
                return None
        else:
            return None
    return None if total is None else str(total)


def _sub(pattern, fn, text, flags=re.IGNORECASE):
    return re.sub(pattern, fn, text, flags=flags)


# ── layout ──────────────────────────────────────────────────────────────────────────────────────────────────────

_LINE = r"(?:new ?line|next line|à la ligne|nouvelle ligne|nueva línea|neue zeile|nuova riga|nova linha|с новой строки|новая строка)"
_PARA = r"(?:new paragraph|next paragraph|nouveau paragraphe|nuevo párrafo|neuer absatz|nuovo paragrafo|novo parágrafo|новый абзац)"


def _layout(t):
    many = len(re.findall(r",\s*%s\s*," % _LINE, t, re.IGNORECASE)) > 1

    def put(m):
        gap = "\n\n" if re.fullmatch(_PARA, m.group("cmd"), re.IGNORECASE) else "\n"
        nxt = m.group("next") or ""
        before = m.group("before") or ""
        return ("" if many and before == "," else before) + gap + nxt.upper()
    # Set off on both sides, or starting a sentence with another one right after it ("New line Second").
    t = _sub(r"(?P<before>^|[.,!?;:…])\s*(?P<cmd>%s|%s)\s*(?:[.,!?;:…]+\s*|$)(?P<next>\w?)" % (_PARA, _LINE), put, t)
    t = re.sub(r"(?P<before>^|[.!?…])\s*(?P<cmd>[Nn]ew (?:line|paragraph))\s+(?P<next>[A-ZÀ-Þ])", put, t)
    # an engine that writes no punctuation: "Dear team new paragraph thanks" (never "a new paragraph about...")
    def bare(m):
        if m.group("prev").lower() in _DET or m.group("next").lower() in (
                "of", "about", "on", "in", "for", "with", "is", "and", "or", "that", "to", "was", "at", "here", "there"):
            return m.group(0)
        return m.group("prev") + "\n\n" + m.group("next")[0].upper() + m.group("next")[1:]
    return _sub(r"\b(?P<prev>[^\W\d_]+)\s+(?:new paragraph)[.,]?\s+(?P<next>[^\W\d_]+)", bare, t)


def _quotes(t):
    def quoted(m):
        inner = m.group("in").strip().strip("\"“”«»").strip().rstrip(",").strip()
        return "%s\"%s\"%s" % (m.group("pre"), inner, m.group("post") or "")
    t = _sub(r"(?P<pre>^|[\s,]*?)(?P<x>\bopen quotes?\b)[,:.]?\s*(?P<in>[^\n]{1,300}?)[,.]?[\"”»]?[,.]?\s*\b(?:close|end) quotes?\b(?P<post>[,.!?]?)",
             lambda m: (m.group("pre") if m.group("pre").strip() else " " if m.start() else "")
             + ("" if not m.group("pre").strip() else " ") + quoted(m).lstrip(" ,"), t)
    return _sub(r"\bopen (?:paren(?:thesis|theses)?|brackets?)\b[,:]?\s*([^\n]{1,300}?)[,]?\s*\bclose (?:paren(?:thesis|theses)?|brackets?)\b",
                lambda m: "(" + m.group(1).strip() + ")", t)


# ── addresses, files, code ──────────────────────────────────────────────────────────────────────────────────────

def _web(t):
    label = r"[\w-]+(?:\.[\w-]+)*"

    def domain(m):
        parts = [p for p in re.split(r"\s+%s\s+" % _DOT, m.group(0), flags=re.IGNORECASE)]
        head, last = parts[0], parts[-1].lower()
        if len(parts) == 2 and "." not in head and (head.lower() in _DET | {"site", "sites", "website", "adresse"} or last in _WORDY_TLD):
            return m.group(0)
        if parts[0].lower() in _DET:                       # "the example dot com": a sentence's own word is not part of it
            return m.group(0)
        return ".".join(parts[:-1] + [last])
    t = _sub(r"(?<![\w.@])%s(?:\s+%s\s+%s)*\s+%s\s+(?:%s)\b(?!\s+%s\b)" % (label, _DOT, label, _DOT, TLD, _DOT), domain, t)
    t = _sub(r"(?<![\w.@])((?:[\w-]+\.)+(?:%s)) %s (%s)\b" % (TLD, _DOT, TLD), r"\1.\2", t)

    # name [dot name] at domain.tld
    dom = r"(?:[\w-]+\.)+(?:%s)" % TLD

    def sure(m):
        return "%s@%s" % (re.sub(r"\s+%s\s+" % _DOT, ".", m.group(1), flags=re.IGNORECASE).replace(" underscore ", "_").lower(),
                          m.group(2).lower())
    who = r"[\w+-]+(?:(?:\.|\s+%s\s+| underscore |_)[\w+-]+)*" % _DOT
    t = _sub(r"(?<![\w.@])(%s)\s*%s\s*(%s)\b" % (who, _SURE_AT, dom), sure, t)

    def likely(m):
        name, before = m.group("who"), m.group("cue") or ""
        structured = re.search(r"[._\d]|\s", name)
        if name.lower() in _NOT_A_MAILBOX or (not structured and not before):
            return m.group(0)
        if structured and not re.search(r"[._]|\s+%s\s+|underscore" % _DOT, name, re.IGNORECASE) and not before:
            return m.group(0)
        return before + re.sub(r"\s+%s\s+" % _DOT, ".", name, flags=re.IGNORECASE).replace(" underscore ", "_").lower() \
            + "@" + m.group("dom").lower()
    # "at k a t h r y n at yahoo.com": the mailbox was spelled
    t = _sub(r"\b((?:[a-z] ){2,}[a-z]) at (%s)\b" % dom, lambda m: m.group(1).replace(" ", "").lower() + "@" + m.group(2).lower(), t)
    t = _sub(r"(?<![\w.@])(%s) at (%s)\b" % (_MAILBOX, dom), lambda m: m.group(1).lower() + "@" + m.group(2).lower(), t)
    return _sub(r"(?P<cue>\b(?:to|e-?mail|e-?mail(?:s|ed)?(?: \w+)?(?: at| to| is|:)|mail(?: \w+)?(?: at| to)|write(?: \w+)? (?:to|at)|"
                r"contact(?: is| at|:)?|address is|reach (?:me|us|them|him|her) (?:at|on)|cc|send (?:it|them|this) to)\s+)?"
                r"(?<![\w.@])(?P<who>%s)\s+at\s+(?P<dom>%s)\b" % (who, dom), likely, t)


_CODE_CUE = (r"\b(?:branch|path|folder|directory|url|endpoint|route|api|repo|command|call|type|run|open|go to|hit|get|"
             r"post|link|page|localhost|github|git)\b")


def _code(t):
    # "config dot json", "README dot MD"
    t = _sub(r"(?<![\w.])([\w-]+) (?:dot|point) (%s)\b" % EXT,
             lambda m: m.group(0) if m.group(1).lower() in _DET else m.group(1) + "." + m.group(2).lower(), t)
    stop = {"key", "character", "characters", "is", "are", "symbol", "sign", "in", "and", "or", "on", "between", "the",
            "a", "an", "here", "instead", "to", "before", "after", "enough", "how", "that", "this", "why", "what", "our",
            "your", "my", "his", "their", "its", "it", "can't", "not", "must", "should", "will", "would", "just", "only", "t"}

    def under(m):
        parts = re.split(r"\s+underscore\s+", m.group(0), flags=re.IGNORECASE)
        if parts[0].lower() in _DET - {"is", "to", "of", "and", "one"} or any(p.lower() in stop for p in parts):
            return m.group(0)
        out = "_".join(parts)
        return out.lower() if parts[0][:1].islower() else out
    t = _sub(r"\b\w+(?:\s+underscore\s+\w+)+\b", under, t)
    # "at maya_writes": a handle; after "at" a name with an underscore is nothing else
    t = _sub(r"\b((?:handle|username|account|instagram|twitter|insta|telegram|follow|tag|user)\b[^.?!\n]{0,25}?)\bat (\w+_\w+)\b", r"\1@\2", t)
    t = _sub(r"\b([A-Za-z]+(?:_\w+)+),?(?: (?:in|all in))? all (?:caps|capitals|uppercase)\b", lambda m: m.group(1).upper(), t)

    # slashes: after an address, two or more in a row, or a word that says a path is coming
    dom = r"(?:https?://)?(?:[\w-]+\.)+(?:%s)(?:/[\w./-]*)?" % TLD
    for _ in range(6):
        new = _sub(r"\b(%s) (?:forward )?slash ([\w-]+)" % dom, r"\1/\2", t)
        if new == t:
            break
        t = new
    seg = r"[\w.-]+"

    def path(m):
        s = m.group(0)
        segs = [x for x in re.split(r"\s*\b(?:forward )?slash\b\s*", s, flags=re.IGNORECASE)]
        if any(x.lower() in _DET - {"one"} for x in segs[1:]):
            return s
        cue = re.search(_CODE_CUE, t[max(0, m.start() - 40):m.start()] + " " + segs[0], re.IGNORECASE)
        if len(segs) < 3 and not cue:
            return s
        # "call slash api": the word before the first slash is the verb, not a folder
        if re.fullmatch(r"(?:call|calls|to|hit|type|run|open|get|post|then|at|on|is|and|in|into|from|under|inside|lives|see|use|of|for|with|the|folder|path|endpoint|route)", segs[0], re.IGNORECASE):
            return segs[0] + " /" + "/".join(x.lower() for x in segs[1:])
        return "/".join(segs)
    t = _sub(r"\b%s(?:\s+(?:forward )?slash\s+%s)+" % (seg, seg), path, t)
    t = _sub(r"\band slash or\b", "and/or", t)
    # a dash or colon inside something that is already code
    for _ in range(4):
        t = _sub(r"\b([\w.-]+(?:[/_][\w.-]+)+) (?:dash|hyphen) ([\w]+)\b", r"\1-\2", t)
    t = _sub(r"\b(localhost)(?: colon |:\s*|,? port )((?:\d[ ,-]?){2,5}|%s(?:[ ,]+%s){1,4})\b" % (_NUMWORD, _NUMWORD),
             lambda m: "%s:%s" % (m.group(1), _digits(m.group(2))), t)
    t = _sub(r"(?<!\w)dash dash (\w+)(?: dash (\w+))?", lambda m: "--" + m.group(1).lower() + ("-" + m.group(2).lower() if m.group(2) else ""), t)
    return _sub(r"(?<!\w)(?<!the )(?<!a )hashtag ([^\W_]\w+)\b", lambda m: m.group(0) if m.group(1).lower() in stop else "#" + m.group(1), t)


def _digits(s):
    out = []
    for w in re.split(r"[ ,-]+", s.strip()):
        out.append(w if w.isdigit() else str(_UNITS.get(w.lower(), _TENS.get(w.lower(), ""))))
    return "".join(out)


# ── numbers and measures ────────────────────────────────────────────────────────────────────────────────────────

def _measures(t):
    def bp(m):
        a, b = _number(m.group(2)), _number(m.group(3))
        ok = a and b and a.isdigit() and b.isdigit() and 50 <= int(a) <= 300 and 20 <= int(b) <= 200
        return "%s%s/%s" % (m.group(1), a, b) if ok else m.group(0)
    t = _sub(r"\b((?:BP|B\.P\.|blood pressure|pressure|tension)[^.?!\n\d]{0,20}?)(%s) (?:over|sur|sobre) (%s)\b" % (_NUM, _NUM), bp, t)

    def with_number(fmt):
        def f(m):
            n = _number(m.group(1))
            return fmt % n if n else m.group(0)
        return f
    t = _sub(r"\b(%s) (?:percent|per cent|pour ?cent|por ciento|prozent)(?!\w)" % _NUM, with_number("%s%%"), t)
    for unit, short in (("milligram(?:me)?s?", "mg"), ("microgram(?:me)?s?", "mcg"), ("millilit(?:er|re)s?", "ml")):
        t = _sub(r"\b(%s) %s\b" % (_NUM, unit), with_number("%s " + short), t)

    def money(m):
        a, b = _number(m.group(1)), _number(m.group(2))
        return "$%s.%02d" % (a, int(b)) if a and b and b.isdigit() and int(b) < 100 else m.group(0)
    t = _sub(r"\b(%s) dollars (?:and )?(%s) cents\b" % (_NUM, _NUM), money, t)
    t = _sub(r"\$(\d+) (?:and )?(%s) cents\b" % _NUM, money, t)

    def dotted(m):
        parts = [_number(p) for p in re.split(r"\s+(?:point|dot)\s+", m.group(2), flags=re.IGNORECASE)]
        return m.group(1) + ".".join(parts) if all(parts) else m.group(0)
    t = _sub(r"\b((?:version|clause|section|article|chapter|release|v)\s*)(%s(?:\s+(?:point|dot)\s+%s)+)\b" % (_NUM, _NUM), dotted, t)
    t = _sub(r"\b(\d+) (?:point|dot) (\d+)\b", r"\1.\2", t)
    t = _sub(r"\b((?:call|phone|number|mobile|whatsapp|text|reach|ring)\b[^.?!\n]{0,30}?)\bplus (?=\d|%s)" % _NUMWORD, r"\1+", t)
    # five digits or more said one by one, or "call nine nine nine"
    d = r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)"
    t = _sub(r"(?<![\w-])%s(?:,? %s){4,}(?![\w-])" % (d, d), lambda m: _digits(m.group(0)), t)
    t = _sub(r"\b((?:call|called|dial|dialled|ring|rang) )(%s) \2 \2(?![\w-])" % d, lambda m: m.group(1) + _digits(m.group(2)) * 3, t)

    def clock(m):
        h, mm = _number(m.group(1)), _number(m.group(2)) if m.group(2) else None
        if not h or not 1 <= int(h) <= 12 or (mm and not 1 <= int(mm) <= 59):
            return m.group(0)
        return h + (":%02d" % int(mm) if mm else "") + " " + m.group(3)
    t = _sub(r"(?<![\w-])(%s)(?: ((?:oh )?%s(?:-%s)?))? ([ap]\.?m\b\.?)" % (_NUMWORD, _NUMWORD, _NUMWORD), clock, t)
    t = re.sub(r"\b([nNpPrRtF]) (equals|is less than|less than|is greater than|greater than) (?=\d|\.\d)",
               lambda m: "%s %s " % (m.group(1), {"e": "=", "l": "<", "g": ">"}[m.group(2).replace("is ", "")[0]]), t)
    t = _sub(r"\bn equals (%s)\b" % _NUM, with_number("n = %s"), t)
    # Q one, P 1 bugs, v two, 4 K, P 07: a letter and its number are one word
    one = r"(\d|%s)" % "|".join(list(_UNITS)[:10])
    digit = lambda s: s if s.isdigit() else str(_UNITS[s.lower()])
    t = re.sub(r"\bQ (?i:%s)\b(?! and)" % one, lambda m: "Q" + digit(m.group(1)), t)
    t = re.sub(r"\bP (?i:%s)(?= (?:bug|issue|ticket|incident|priorit|blocker|item)|s\b)" % one, lambda m: "P" + digit(m.group(1)), t)
    t = re.sub(r"\b([Pp]articipant|[Pp]atient|[Ss]ubject|[Ss]peaker) ([A-Z]) ?(?i:(?:zero|oh|0) ?%s)\b" % one,
               lambda m: "%s %s0%s" % (m.group(1), m.group(2), digit(m.group(3))), t)
    t = _sub(r"(?<=/)v ?%s\b" % one, lambda m: "v" + digit(m.group(1)), t)
    return re.sub(r"(?<![\w.])(\d+) K\b", r"\1K", t)


# ── spelled out ─────────────────────────────────────────────────────────────────────────────────────────────────

_LETTER = r"[^\W\d_]"
_RUN = "(?:%s)(?![\\w'’])\\.?" % "|".join(r"%s(?:%s%s){2,}" % (_LETTER, sep, _LETTER) for sep in (r"\s*[-–]\s*", r"\.\s?", r"\s*,\s*", r"\s+"))
_LEAD = (r"(?:that(?:'|’)?s|that is|it(?:'|’)?s|spelled|spelt|which is|as in|written|c(?:'|’)est|ça s(?:'|’)écrit|"
         r"épelé|se escribe|buchstabiert|по буквам)")


def _sounds_like(a, b):
    """One name heard and one spelled: the same name?"""
    def key(w):
        w = re.sub(r"[^\w]", "", w.lower())
        for x, y in (("ph", "f"), ("sch", "s"), ("sh", "s"), ("ch", "k"), ("ck", "k"), ("cz", "s"), ("bh", "v"), ("gh", "g"), ("w", "v"),
                     ("oo", "u"), ("c", "k"), ("q", "k"), ("z", "s"), ("y", "i"), ("j", "i"), ("h", "")):
            w = w.replace(x, y)
        return re.sub(r"(.)\1+", r"\1", w)
    ka, kb = key(a), key(b)
    if not ka or not kb:
        return 0.0
    bones = lambda k: k[0] + re.sub(r"[aeiouàâéèêëïîôöùûü]", "", k[1:])
    r = difflib.SequenceMatcher(None, ka, kb).ratio()
    rb = difflib.SequenceMatcher(None, bones(ka), bones(kb)).ratio()
    return max(r, 0.5 * r + 0.5 * rb)


def _spelled(t):
    pat = re.compile(r"(?P<gap>[\s,;:.–—-]*)(?:\b(?P<lead>%s)\b[\s,:]*(?:spelled |spelt )?)?(?<![\w'’])(?P<run>%s)" % (_LEAD, _RUN), re.IGNORECASE)
    def confirmed(m):
        word = re.sub(r"[^\W\d_]*[^\w]|_", lambda x: "".join(c for c in x.group(0) if c.isalnum()), m.group("run"))
        same = [w for w in re.findall(r"[^\W\d_]{3,}", m.group("before")) if _plain(w) == _plain(word)]
        return m.group("before") if same else m.group(0)
    t = re.sub(r"(?P<before>[^.!?\n]*(?:\.\w[^.!?\n]*)*[.!?])\s+(?i:%s)[\s,:]+(?P<run>%s)(?=\s|$)" % (_LEAD, _RUN), confirmed, t)
    pos, out = 0, t
    for _ in range(200):
        m = pat.search(out, pos)
        if not m:
            break
        raw = m.group("run")
        letters = re.findall(_LETTER, raw)
        word = "".join(letters)
        # "I a m": lower-case single letters of a sentence are not a spelling
        same_case = all(x.isupper() for x in letters) or all(x.islower() for x in letters)
        if not same_case or not (letters[0].isupper() or m.group("lead") or re.search(r"[-–.,]", raw.rstrip("."))):
            pos = m.start("run") + 1
            continue
        before = out[:m.start()]
        words = list(re.finditer(r"[^\W\d_][\w'’-]*", before))
        best = None
        for n in (1, 2, 3):
            if len(words) >= n:
                a, b = words[-n].start(), words[-1].end()
                if re.search(r"[.!?\n]", before[a:b]) or before[b:].strip():
                    break
                score = _sounds_like(before[a:b], word)
                if best is None or score > best[0]:
                    best = (score, a, b)
        need = 0.5 if m.group("lead") else 0.55
        if not (best and best[0] >= need):
            # "called Lyft with a Y, L Y F T": the name a few words back, when it is clearly the one
            pos = m.end()
            for w in reversed(words[-6:]):
                if re.search(r"[.!?\n]", before[w.start():]):
                    break
                if len(w.group(0)) > 2 and _sounds_like(w.group(0), word) >= 0.85:
                    fixed = word[:1].upper() + word[1:].lower() if w.group(0)[:1].isupper() else word.lower()
                    out = before[:w.start()] + (w.group(0) if _plain(w.group(0)) == _plain(fixed) else fixed) + before[w.end():] + out[m.end():]
                    pos = w.end()                    # (the run is gone from the text: this can't go round again)
                    break
            continue
        if best and best[0] >= need:
            heard = before[best[1]:best[2]]
            # Okonkwo-Reyes, R E Y E S: only the part that was spelled
            part = re.search(r"[-\s]([^\W\d_]+)$", heard)
            if part and _sounds_like(part.group(1), word) >= best[0]:
                best = (best[0], best[1] + part.start(1), best[2])
                heard = part.group(1)
            if heard.isupper() and len(heard) > 1:
                fixed = word.upper()
            elif heard[:1].isupper() or m.group("lead"):
                fixed = word[:1].upper() + word[1:].lower()
            else:
                fixed = word.lower()
            if _plain(heard) == _plain(fixed):
                fixed = heard                        # the engine already had it right, accents and all
            tail = out[m.end():]
            stop = "." if raw.endswith(".") and (not tail.strip() or re.match(r"\s+[A-ZÀ-Þ]", tail)) else ""
            tail = re.sub(r"^\s*,\s*", " ", tail) if best[1] and not stop else tail
            out = out[:best[1]] + fixed + stop + tail
            pos = best[1] + len(fixed)
    return out


def _plain(s):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if c.isalnum())


def _codes(t):
    """The booking code is A B 7 4 Q; the postcode is S W 1 A, 1 A A."""
    tok = r"(?:[A-Z]{1,2}|\d{1,2}|%s)" % "|".join(list(_UNITS)[:10])

    def join(m):
        groups = [g for g in re.split(r"\s*,\s*", m.group(2))]
        out = []
        for g in groups:
            w = re.split(r"[ -]+", g.strip())
            out.append("".join(x if not x.lower() in _UNITS else str(_UNITS[x.lower()]) for x in w))
        s = (" " if re.search(r"post", m.group(1), re.IGNORECASE) else "").join(out)
        return m.group(1) + s if re.search(r"\d", s) and re.search(r"[A-Z]", s) else m.group(0)
    return re.sub(r"\b((?i:code|postcode|postal code|reference|plate|serial|ticket|flight|pin)(?: number)?(?: is|:)? )"
                  r"(%s(?:[ ,-]+%s){3,})\b" % (tok, tok), join, t)


# ── said again, said wrong ──────────────────────────────────────────────────────────────────────────────────────

_SMALL = set("a an the to of in on for and or but i we you he she it they is are was were my your our his her their this "
             "that with at from by as so if it's i'm we're le la les un une des de du et à en je il elle on nous vous "
             "que qui el los las una y und der die das ein eine".split())


def _repeats(t):
    w = r"[^\W\d_][\w'’]*"

    def fold(m):
        a = m.group(1)
        first = a.split()[0].lower()
        if len(a.split()) == 1 and (first not in _SMALL or first in ("that", "so", "nous", "vous", "die", "der", "das", "que", "is", "her", "en")):
            return m.group(0)
        if len(a.split()) > 1 and not any(x.lower() in _SMALL for x in a.split()):
            return m.group(0)
        return a + m.group(2)
    # only when the sentence goes on after it: "come on, come on!" is meant
    return _sub(r"\b(%s(?: %s){0,4})(?:\s*(?:,|\.\.\.|…|-|–|—)\s*|\s+)\1( (?=\w))" % (w, w), fold, t)


_DAYS = ("monday tuesday wednesday thursday friday saturday sunday lundi mardi mercredi jeudi vendredi samedi dimanche "
         "lunes martes miércoles jueves viernes sábado domingo montag dienstag mittwoch donnerstag freitag samstag sonntag "
         "понедельник вторник среда среду четверг пятница пятницу суббота субботу воскресенье today tomorrow tonight").split()
_MONTHS = ("january february march april may june july august september october november december janvier février mars avril "
           "mai juin juillet août septembre octobre novembre décembre").split()
_OOPS = (r"(?:no wait|wait,? no|no,? sorry|sorry,? no|oh no|or rather|make that|i mean|i meant|actually|sorry|pardon|scratch that|strike that|"
         r"no|non pardon|non|plutôt|perdón|digo|nein|нет|вернее|correction)")
_BREAK = r"\s*(?:,|\.\.\.|…|–|—| -|;)\s*"
_STOP = r"(?:%s|\.\s+)" % _BREAK                # one person dictating: "on Tuesday. No, Wednesday" is a slip too


def _corrections(t):
    kinds = ["(?:%s)" % "|".join(_DAYS), "(?:%s)" % "|".join(_MONTHS)]
    for k in kinds:
        t = _sub(r"\b(%s)%s%s[,.…]*\s+(%s)(?![\w'’])" % (k, _STOP, _OOPS, k), r"\2", t)
    clock = r"(?:\d{1,2}(?::\d\d)?(?: ?[ap]\.?m\.?)?)"
    num = r"(?:[$€£]?\d[\d.,]*\d|[$€£]?\d|%s(?:[ -]%s)*)" % (_NUMWORD, _NUMWORD)
    word = r"(?: [^\W\d_]+)?"

    def value(m):
        a, b = m.group("ua").strip().lower(), m.group("ub").strip().lower()
        # 11 months, no, 12 months / 500, scratch that, 600 euros / at 3, no, 4
        return m.group("b") + m.group("ub") if not a or not b or a == b or a.rstrip("s") == b.rstrip("s") else m.group(0)
    t = _sub(r"(?<![\w.])(?P<a>%s|%s)(?P<ua>%s)%s%s[,.…]*\s+(?P<b>%s|%s)(?P<ub>%s)(?![\w'’%%])" % (clock, num, word, _STOP, _OOPS, clock, num, word), value, t)

    # to Mark, sorry, to Maria: the same small word starts both
    small = r"(?:to|at|in|on|for|with|from|by|the|a|an|my|your|our|his|her|à|au|pour|avec|chez|le|la|un|une|en)"
    oops = r"(?:no wait|wait,? no|no,? sorry|sorry,? no|or rather|i mean|i meant|sorry|no|pardon|non|plutôt|perdón)"
    return _sub(r"\b(?P<s>%s) (?P<x>[^\s,.!?;]+(?: [^\s,.!?;]+)?)(?:%s|\s+(?=sorry))(?P<o>%s)[,.…]*\s+(?P=s) (?=\w)" % (small, _STOP, oops),
                lambda m: m.group("s") + " " if m.group("o")[0].islower() or m.group(0).count(".") else m.group(0), t)


# What people say about the words themselves. Wide on purpose: asking costs half a second, on these sentences only.
_ASK = re.compile("|".join((
    # taking something back
    r"(?:^|[,.;:…–—]\s*)(?:scratch|strike|delete|forget) that\b|\b(?:scratch|strike) that(?=\s*[,.…])|\bno,? wait\b|\bwait,? no\b|\bor rather\b|\blet me rephrase\b|\bi meant\b|\bmake (?:that|it) (?=\w)",
    r"[,…–—]\s*(?:sorry|no|actually|i mean|pardon|non|plutôt|enfin|perdón|digo|mejor|nein|ich meine|quatsch|нет|вернее|scusa)\b(?=\s*[,…])",
    r"[,…–—]\s*(?:sorry|i mean|actually|plutôt|digo|mejor|ich meine|quatsch|вернее)\s+(?=\w)",
    r"[,…–—]\s*no\s+(?=(?:make|wait|sorry|it's|to|at|on|in|the|\d)\b)",
    r"[.]\s*(?:no|sorry|actually|non|nein|нет)\s*,\s*(?:sorry|pardon|perdón|make|i mean|wait)\b",
    r"\b(?:je veux dire|efface ça|raye ça|quiero decir|borra eso|tacha eso|streich das|зачеркни)\b",
    # how it is written
    r"\b(?:in |all |with )?(?:all[- ]caps|(?:lower|upper)[- ]?case|capitals)\b|\b(?:camel|snake|kebab|pascal|title)[- ]?case\b",
    r"\b(?:one|two|single) words?\b(?=[^\w]|$)|\bno spaces?\b|\bas (?:digits|numbers|a number|initials)\b|\b(?:in|using|use|with) digits\b|\b(?:percent|degree|dollar|euro|pound) (?:sign|symbol)\b|\bin quotes\b|\bdash [a-z]\b",
    r"\b(?:spelled|spelt|hyphenated?|abbreviated?|épelé|se escribe|buchstabiert|mit bindestrich|open quote|close quote|unquote|open paren\w*|close paren\w*)\b",
)), re.IGNORECASE)
# "with a Y", "capital X", "O K R": single capital letters
_LETTERS = re.compile(r"\b(?:[Ww]ith|[Ww]ithout|no|avec|sans|con|sin|mit|ohne) (?:an? |two |double |une? |deux |ein(?:em)? )?[A-Z]\b(?![\w'’.&/-])|"
                      r"\b(?:capital|double) [A-Z]\b|(?<![\w'’])(?:[A-Z][ -]){2,}[A-Z]\b(?![\w'’])")
_SYMBOL = (r"(?:dot|slash|dash|underscore|hyphen|colon|at sign|tiret|arobase|deux points|point|guion|guión|barra|arroba|punto|"
           r"bindestrich|schrägstrich|unterstrich|punkt|doppelpunkt|слэш|точка|собака|тире)")
_WEBBY = re.compile(r"\bwww\b|https?|\w\.(?:%s|%s)\b|\b(?:e-?mail|website|url|link|domain|branch|folder|file|adresse|dominio|correo)\b" % (TLD, EXT), re.IGNORECASE)


def needs_judgement(text):
    """Something was said about the words themselves that the rules did not settle ("actually, let's just...",
    "all caps", "blue sky dot io"): a language model may be asked about this text."""
    if not text:
        return False
    if _ASK.search(text) or _LETTERS.search(text):
        return True
    # "a dash", "the dot": the word itself is meant
    left = [m for m in re.finditer(r"(?:\b([^\W\d_]+)\s+)?\b%s\b" % _SYMBOL, text, re.IGNORECASE)
            if (m.group(1) or "").lower() not in _DET - {"one", "to", "and", "of", "is", "or", "with"} and "%" not in m.group(0)]
    if len(left) >= 2 or (left and _WEBBY.search(text)):
        return True
    # "Email sales at north wind.com": an address the rules left in two
    return bool(re.search(r"\bat [\w-]+(?: [\w-]+)?\.(?:%s)\b" % TLD, text) and re.search(r"\b(?:e-?mail|write|contact)", text, re.IGNORECASE))


def _own_name(t):
    """Gusan, however an engine heard it (none of these is a word or a place)."""
    return re.sub(r"\b(?:Goos(?:ea|eo|aa|a|u|ah)n|Guus(?:aa|a)n|Gusaan|Gussan)\b", "Gusan", t)


def polish(text):
    """The dictated text as it should be written. Unchanged when nothing in it calls for a change."""
    if not text or len(text) > 20000:
        return text or ""
    t = text
    for rule in (_own_name, _layout, _quotes, _web, _code, _measures, _spelled, _codes, _repeats, _corrections):
        t = rule(t)
    if t == text:
        return text
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r" +([,.])(?=\s|$)", r"\1", t)         # (never before ! ? : ; - French writes a space there)
    if t[:1].islower() and text[:1].isupper() and not re.match(r"[\w-]*[._/@]", t):
        t = t[0].upper() + t[1:]
    return t.strip(" ")
