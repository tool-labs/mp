"""Unit tests for the mentoring type from the user page history (no database, no network)."""
import contextlib
import datetime as dt
import io
import json
import urllib.error
import urllib.parse

import pytest
from mpweb import mmtype

T0 = dt.datetime(2026, 3, 1, 12, 0, 0)


# ------------------------------------------------------------------ wikitext

@pytest.mark.parametrize("text,expected", [
    ("{{Mentor gesucht|Barnos}}", ["Barnos"]),
    ("{{Mentor gesucht|Barnos|ja}}", ["Barnos"]),
    ("{{Mentor_gesucht | rolf_acker }}", ["Rolf acker"]),
    ("{{Vorlage:Mentor gesucht|1=Alice}}", ["Alice"]),
    ("{{Hilfe gesucht|Benutzer:Bob}}", ["Bob"]),
    ("{{mentor gesucht|[[Benutzer:Carol|Carol]]}}", ["Carol"]),
    ("{{Mentor gesucht}}", []), ("{{Mentor gesucht|}}", []), ("{{Mentor gesucht||ja}}", []),
    ("<!-- {{Mentor gesucht|Alt}} -->{{Mentor gesucht}}", []),
    ("{{Mentor gesucht|A}}\n{{Mentor gesucht|B}}", ["A", "B"]),
    ("{{Benutzer:Barnos/Vorlage Mentor}}", []), ("", []), (None, []),
])
def test_wished_mentors(text, expected):
    assert mmtype.wished_mentors(text) == expected


def test_decide():
    assert mmtype.decide(["x", "{{Mentor gesucht|Barnos|ja}}", "{{Mentor}}"], ["Barnos"]).mm_type == 2
    assert mmtype.decide(["{{Mentor gesucht}}", "{{Mentor}}"], ["Barnos"]).mm_type == 1
    other = mmtype.decide(["{{Mentor gesucht|Alice}}"], ["Barnos"])
    assert other.mm_type == 1 and "Alice" in other.reason
    assert mmtype.decide([], ["Barnos"]).mm_type == 1
    assert mmtype.decide(None, ["Barnos"]).mm_type == 1


# ------------------------------------------------------------------ fetch_history

class FakeApi:
    """Answers prop=revisions like api.php for one page (revisions: list of (timestamp, text))."""

    def __init__(self, revisions, missing=False, batch=2):
        self.revisions, self.missing, self.batch, self.requests = revisions, missing, batch, []

    def __call__(self, request, timeout):
        params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(request.full_url).query))
        self.requests.append(params)
        page = {"ns": 2, "title": params["titles"]}
        data = {"query": {"pages": [page]}}
        if self.missing:
            page["missing"] = True
        else:
            start, end = params.get("rvstart"), params.get("rvend")
            if params["rvdir"] == "older":
                revs = [r for r in self.revisions if r[0] <= start][-1:]
            else:
                revs = [r for r in self.revisions if (not start or r[0] >= start) and r[0] <= end]
                offset = int(params.get("rvcontinue", 0))
                if len(revs) > offset + self.batch:
                    data["continue"] = {"rvcontinue": str(offset + self.batch), "continue": "||"}
                revs = revs[offset:offset + self.batch]
            page["revisions"] = [{"timestamp": ts, "slots": {"main": {"content": text}}} for ts, text in revs]
        return io.BytesIO(json.dumps(data).encode())


REVS = [("2026-01-01T00:00:00Z", "alt"), ("2026-02-01T00:00:00Z", "{{Mentor}}"),
        ("2026-02-20T00:00:00Z", "{{Mentor gesucht|Bob}}"), ("2026-02-25T00:00:00Z", "a"),
        ("2026-03-01T11:00:00Z", "{{Mentor|Bob}}"), ("2026-04-01T00:00:00Z", "später")]


def test_fetch_history_window_and_continuation():
    api = FakeApi(REVS)
    texts = mmtype.fetch_history("Benutzer:X", dt.datetime(2026, 2, 10), T0, opener=api)
    # page state at the start (February 1st) + three revisions in the window, in two requests
    assert texts == ["{{Mentor}}", "{{Mentor gesucht|Bob}}", "a", "{{Mentor|Bob}}"]
    assert [r["rvdir"] for r in api.requests] == ["older", "newer", "newer"]
    assert api.requests[1]["rvend"] == "2026-03-01T12:00:00Z"


def test_fetch_history_from_the_beginning_and_missing():
    api = FakeApi(REVS)
    assert mmtype.fetch_history("Benutzer:X", None, T0, opener=api)[0] == "alt"
    assert "rvstart" not in api.requests[0]
    assert mmtype.fetch_history("Benutzer:X", dt.datetime(2026, 2, 10), T0, opener=FakeApi([], missing=True)) is None


# ------------------------------------------------------------------ classify_unset

class FakeMP:
    def __init__(self, relations):
        self.relations = relations     # dicts like relations_with_unset_type() plus "mm_type"
        self.logs = []

    @contextlib.contextmanager
    def transaction(self):
        yield

    def relations_with_unset_type(self):
        return [dict(r) for r in self.relations if r["mm_type"] == 0]

    def previous_stop(self, mentee_id, start):
        return max((r["mm_stop"] for r in self.relations if r["mentee_user_id"] == mentee_id
                    and r["mm_stop"] and r["mm_stop"] <= start), default=None)

    def set_relation_type(self, mentor_id, mentee_id, start, mm_type):
        for r in self.relations:
            if (r["mentor_user_id"], r["mentee_user_id"], r["mm_start"]) == (mentor_id, mentee_id, start) \
                    and r["mm_type"] == 0:
                r["mm_type"] = mm_type
                return 1
        return 0

    def log(self, user, comment, action, target=0):
        self.logs.append((action, target, comment))


class FakeWiki:
    def __init__(self, users):
        self.users = users             # name -> id

    def user_ids(self, names):
        return {n: self.users[n] for n in names if n in self.users}

    def user_names(self, ids):
        return {i: n for n, i in self.users.items() if i in ids}


def rel(mentee_id, mentee, mentor_id, mentor, start, stop=None, mm_type=0):
    return {"mentee_user_id": mentee_id, "mentee_user_name": mentee, "mentor_user_id": mentor_id,
            "mentor_user_name": mentor, "mm_start": start, "mm_stop": stop, "mm_type": mm_type}


def test_classify_unset_uses_the_period_of_each_mentoring():
    first, second = dt.datetime(2025, 1, 1), dt.datetime(2026, 3, 1)
    mp = FakeMP([rel(1, "Mentee", 101, "Alice", first, dt.datetime(2025, 6, 1), mm_type=2),
                 rel(1, "Mentee", 102, "Bob", second),
                 rel(2, "Alter Name", 101, "Alice", second),
                 rel(3, "Umbenannter Mentor", 103, "Carol Alt", second),
                 rel(4, "Gelöscht", 101, "Alice", second)])
    wiki = FakeWiki({"Mentee": 1, "Neuer Name": 2, "Umbenannter Mentor": 3, "Alice": 101, "Bob": 102,
                     "Carol Neu": 103})
    pages = {"Benutzer:Mentee": ["{{Mentor gesucht|Bob|ja}}"],
             "Benutzer:Neuer Name": ["{{Mentor gesucht|Bob}}"],
             "Benutzer:Umbenannter Mentor": ["{{Mentor gesucht|Carol Neu}}"],
             "Benutzer:Gelöscht": None}
    calls = []

    def history(title, start, end):
        calls.append((title, start, end))
        return pages[title]

    typed, failed = mmtype.classify_unset(mp, wiki, history=history)
    assert failed == []
    assert [(m, t) for m, _, t, _ in typed] == [("Mentee", 2), ("Neuer Name", 1), ("Umbenannter Mentor", 2),
                                                ("Gelöscht", 1)]
    # the second mentoring of "Mentee" is only checked from the end of the first one on
    assert calls[0] == ("Benutzer:Mentee", dt.datetime(2025, 6, 1), second + mmtype.END_SLACK)
    assert calls[1][1] is None
    assert [r["mm_type"] for r in mp.relations] == [2, 2, 1, 2, 1]
    assert [a for a, _, _ in mp.logs] == ["sync_type"] * 4
    assert "Wunsch war ein anderer Mentor (Bob)" in mp.logs[1][2]
    # nothing left to do
    assert mmtype.classify_unset(mp, wiki, history=history) == ([], [])


def test_classify_unset_dry_run_limit_and_errors():
    start = dt.datetime(2026, 3, 1)
    relations = [rel(i, f"M{i}", 101, "Alice", start + dt.timedelta(minutes=i)) for i in range(1, 5)]
    wiki = FakeWiki({**{f"M{i}": i for i in range(1, 5)}, "Alice": 101})

    mp = FakeMP([dict(r) for r in relations])
    typed, _ = mmtype.classify_unset(mp, wiki, history=lambda t, s, e: ["{{Mentor gesucht|Alice}}"],
                                     dry_run=True, limit=3)
    assert len(typed) == 3 and all(t == 2 for _, _, t, _ in typed)
    assert all(r["mm_type"] == 0 for r in mp.relations) and mp.logs == []

    def broken(title, start, end):
        if title == "Benutzer:M1":
            raise RuntimeError("API error: badvalue")
        if title == "Benutzer:M3":
            raise urllib.error.URLError("timeout")
        return []

    mp = FakeMP([dict(r) for r in relations])
    typed, failed = mmtype.classify_unset(mp, wiki, history=broken)
    # M1 is skipped, M2 typed, the network error at M3 stops the run (M4 untouched)
    assert [m for m, _, _, _ in typed] == ["M2"]
    assert [m for m, _ in failed] == ["M1", "M3"]
    assert [r["mm_type"] for r in mp.relations] == [0, 1, 0, 0]
