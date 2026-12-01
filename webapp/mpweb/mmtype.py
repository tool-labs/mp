"""Set the type of new mentorings (``mm_type``) from the mentee's user page history.

A mentoring counts as "Wunschmentor" (2) if the user page carried
``{{Mentor gesucht|<mentor>}}`` naming the mentor who took over, in a
revision between the end of the mentee's previous mentoring and the start of
this one (the page state at the beginning of that period included). Otherwise
it is "Normal" (1): no wish, a wish for another mentor, or a deleted user page.
Mentorings whose history could not be read stay unset (0) and are retried.

Called at the end of every ``sync-mentees`` run, so new mentorings get their
type right away and the backlog shrinks by ``LIMIT_PER_RUN`` per run.
"""
import dataclasses
import datetime as dt
import json
import logging
import re
import urllib.parse
import urllib.request

from .comentors import API_URL, USER_AGENT, normalize_user

log = logging.getLogger(__name__)

NORMAL, WISH = 1, 2
LIMIT_PER_RUN = 50
# mm_start is set by sync-mentees up to 20 minutes after the takeover edit
END_SLACK = dt.timedelta(minutes=10)
MAX_REVISIONS = 500      # per mentoring; mentees rarely edit their user page that often

# {{Mentor gesucht}} and its redirect {{Hilfe gesucht}}; the first parameter is the wished mentor
_TEMPLATE_RE = re.compile(r"\{\{\s*(?:Vorlage\s*:|Template\s*:)?\s*(?:Mentor|Hilfe)[ _]+gesucht\s*(\|[^{}]*)?\}\}",
                          re.I)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_USER_PREFIX_RE = re.compile(r"^\s*\[*\s*(?:Benutzer(?:in)?|User)\s*:\s*", re.I)


def wished_mentors(wikitext):
    """Return the mentors named in ``{{Mentor gesucht|…}}`` (normalised, in page order)."""
    names = []
    for match in _TEMPLATE_RE.finditer(_COMMENT_RE.sub("", wikitext or "")):
        params = (match.group(1) or "").split("|")[1:]
        positional = [p for p in params if "=" not in p]
        named = [p.split("=", 1)[1] for p in params if p.split("=", 1)[0].strip() == "1"]
        value = (named or positional or [""])[0]
        name = _USER_PREFIX_RE.sub("", value).split("|")[0].strip(" ]")
        if name:
            names.append(normalize_user(name))
    return names


def _api(params, opener):
    query = urllib.parse.urlencode({"action": "query", "format": "json", "formatversion": "2",
                                    "maxlag": "5", **params})
    request = urllib.request.Request(f"{API_URL}?{query}", headers={"User-Agent": USER_AGENT})
    with opener(request, timeout=30) as response:
        data = json.load(response)
    if "error" in data:
        raise RuntimeError(f"API error: {data['error'].get('code')}")
    return data


def _iso(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_history(title, start, end, opener=urllib.request.urlopen):
    """Return the wikitexts of *title* from *start* (page state at that time) to *end*.

    *start* ``None`` means from the first revision. Returns ``None`` for a page
    that does not exist (anymore).
    """
    base = {"prop": "revisions", "titles": title, "rvprop": "timestamp|content", "rvslots": "main"}
    texts = []
    if start:
        data = _api({**base, "rvdir": "older", "rvstart": _iso(start), "rvlimit": "1"}, opener)
        page = data["query"]["pages"][0]
        if page.get("missing"):
            return None
        texts += [r["slots"]["main"].get("content", "") for r in page.get("revisions", [])]
    params = {**base, "rvdir": "newer", "rvend": _iso(end), "rvlimit": "50"}
    if start:
        params["rvstart"] = _iso(start)
    count = 0
    while count < MAX_REVISIONS:
        data = _api(params, opener)
        page = data["query"]["pages"][0]
        if page.get("missing"):
            return None
        revisions = page.get("revisions", [])
        texts += [r["slots"]["main"].get("content", "") for r in revisions]
        count += len(revisions)
        if "continue" not in data:
            break
        params.update(data["continue"])
    return texts


@dataclasses.dataclass
class Decision:
    mm_type: int
    reason: str


def decide(texts, mentor_names):
    """Decide the type from the wikitexts; *mentor_names* are the mentor's possible names."""
    if texts is None:
        return Decision(NORMAL, "Benutzerseite gibt es nicht (mehr)")
    wishes = list(dict.fromkeys(name for text in texts for name in wished_mentors(text)))
    targets = {normalize_user(n) for n in mentor_names if n}
    if targets & set(wishes):
        return Decision(WISH, "Wunschmentor laut „Mentor gesucht“ auf der Benutzerseite")
    if wishes:
        return Decision(NORMAL, f"Wunsch war ein anderer Mentor ({', '.join(wishes)})")
    return Decision(NORMAL, "kein Wunschmentor auf der Benutzerseite")


def classify_unset(mp, wiki, history=fetch_history, dry_run=False, limit=LIMIT_PER_RUN, log_user="sync-mentees"):
    """Set the type of up to *limit* mentorings without one.

    Returns ``(typed, failed)``: lists of ``(mentee, mentor, type, reason)`` and
    ``(mentee, error)``. A network error stops the run; the rest is retried later.
    """
    typed, failed = [], []
    relations = mp.relations_with_unset_type()[:limit]
    if not relations:
        return typed, failed
    current = wiki.user_names({r["mentee_user_id"] for r in relations})
    for rel in relations:
        mentee = current.get(rel["mentee_user_id"], rel["mentee_user_name"])
        mentor = rel["mentor_user_name"]
        start = mp.previous_stop(rel["mentee_user_id"], rel["mm_start"])
        try:
            texts = history(f"Benutzer:{mentee}", start, rel["mm_start"] + END_SLACK)
        except OSError as exc:      # URLError, timeouts: the API is not reachable, try again next run
            failed.append((mentee, f"Versionsgeschichte nicht lesbar: {exc}"))
            break
        except (RuntimeError, KeyError, IndexError, ValueError) as exc:
            failed.append((mentee, f"Versionsgeschichte nicht lesbar: {exc}"))
            continue
        names = [mentor]
        if texts:
            wishes = {n for text in texts for n in wished_mentors(text)}
            # the mentor may have been renamed since: compare user ids as well
            names += [n for n, uid in wiki.user_ids(wishes).items() if uid == rel["mentor_user_id"]] if wishes else []
        decision = decide(texts, names)
        if not dry_run:
            with mp.transaction():
                if mp.set_relation_type(rel["mentor_user_id"], rel["mentee_user_id"], rel["mm_start"],
                                        decision.mm_type):
                    label = "Wunschmentor" if decision.mm_type == WISH else "Normal"
                    mp.log(log_user, f"Set type of the mentoring of '{mentee}' by '{mentor}' "
                                     f"(start {rel['mm_start']}) to {label}: {decision.reason}",
                           "sync_type", rel["mentee_user_id"])
        typed.append((mentee, mentor, decision.mm_type, decision.reason))
    return typed, failed
