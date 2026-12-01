"""refresh-comentors refuses an emptied or vandalised WP:MP (review C31); no database needed."""
import pytest
from mpweb import jobs


class FakeMP:
    def __init__(self, meta=None):
        self.meta, self.pairs, self.paused = dict(meta or {}), None, None

    def get_meta(self, key):
        return self.meta.get(key)

    def set_meta(self, key, value):
        self.meta[key] = str(value)

    def mentor_ids_by_name(self):
        return {f"M{i}": i for i in range(1, 11)}

    def replace_comentors(self, pairs):
        self.pairs = pairs

    def set_paused_mentors(self, ids):
        self.paused = ids


def page(count):
    return "".join(f"{{{{Mentor|Mentor=M{i}}}}}\n" for i in range(1, count + 1))


def test_first_run_and_normal_change():
    mp = FakeMP()
    assert jobs.refresh_comentors(mp, fetch=lambda: (1, page(10))) is True
    assert mp.meta[jobs.META_COMENTORS_TEMPLATES] == "10"
    assert jobs.refresh_comentors(mp, fetch=lambda: (2, page(5))) is True     # half: still plausible
    assert mp.meta[jobs.META_COMENTORS_TEMPLATES] == "5"


@pytest.mark.parametrize("text", ["", "Seite geleert", page(4)])
def test_implausible_page_changes_nothing(text):
    mp = FakeMP({jobs.META_COMENTORS_TEMPLATES: "10", jobs.META_COMENTORS_REVID: "1"})
    with pytest.raises(jobs.ComentorsAborted, match="nothing changed"):
        jobs.refresh_comentors(mp, fetch=lambda: (2, text))
    assert mp.pairs is None and mp.paused is None and mp.meta[jobs.META_COMENTORS_REVID] == "1"
    # a real change of that size goes through with --force
    assert jobs.refresh_comentors(mp, fetch=lambda: (2, text), force=True) is True
    assert mp.meta[jobs.META_COMENTORS_REVID] == "2"


def test_main_reports_the_abort(monkeypatch, caplog):
    mp = FakeMP({jobs.META_COMENTORS_TEMPLATES: "10"})

    class Closable(FakeMP):
        def close(self):
            pass
    wiki = Closable()
    mp.close = lambda: None
    monkeypatch.setattr(jobs, "load_config", lambda env: {})
    monkeypatch.setattr(jobs, "_repos", lambda config: (mp, wiki))
    monkeypatch.setattr(jobs, "fetch_main_page", lambda: (2, ""))
    monkeypatch.setattr(jobs, "refresh_comentors",
                        lambda mp, force=False, _orig=jobs.refresh_comentors: _orig(mp, fetch=lambda: (2, ""),
                                                                                    force=force))
    assert jobs.main(["refresh-comentors"]) == 1
    assert "refresh-comentors aborted" in caplog.text
