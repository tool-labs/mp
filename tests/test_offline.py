"""Routing tests that do not need a database: legacy redirects and error pages."""
import pytest
from mpweb.views.auth import _safe_next


@pytest.mark.parametrize("query,location", [
    ("action=", "/"),
    ("action=about", "/info"),
    ("action=index", "/"),
    ("action=mentorlist", "/mentoren"),
    ("action=mentorlist&no_activity_filter=1", "/mentoren?ehemalige=1"),
    ("action=mentorlist&all=1", "/mentoren?ehemalige=1"),
    ("action=list", "/mentoren"),
    ("action=viewmentor&id=12", "/mentor/12"),
    ("action=view&id=12", "/mentor/12"),
    ("action=viewmentee&id=34", "/mentee/34"),
    ("action=mentees", "/mentees"),
    ("action=mentees_rc&end_time=20240101000000&limit=50", "/mentees/aenderungen?end_time=20240101000000&limit=50"),
    ("action=maintenance", "/wartung"),
    ("action=maintenance_ex_mentor", "/wartung/ex-mentoren"),
    ("action=maintenance_wm", "/wartung/aufnahmetyp"),
    ("action=maintenance_short_mm", "/wartung/kurze-betreuungen"),
    ("action=maintenance_mm_history&end_time=2020-12-31+23:59:59&limit=10",
     "/wartung/verlauf?end_time=2020-12-31+23:59:59&limit=10"),
    ("action=stat", "/statistik"),
    ("action=log", "/log"),
    ("action=login", "/anmelden"),
    ("action=logout", "/"),
    ("action=changepw", "/passwort"),
    ("action=edit&what=mentor&id=5", "/mentor/5/bearbeiten"),
    ("action=edit&what=mentee&id=6", "/mentee/6/bearbeiten"),
    ("action=editmm&mentee_id=6&create=new", "/betreuung/neu?mentee_id=6"),
    ("action=editmm&mentee_id=6&mentor_id=5", "/betreuung?mentee_id=6&mentor_id=5"),
])
def test_legacy_redirects(offline_client, query, location):
    for path in ("/index.php", "/"):
        response = offline_client.get(f"{path}?{query}")
        assert response.status_code == 301, (path, query)
        assert response.headers["Location"] == location


def test_legacy_search_redirect(offline_client):
    response = offline_client.get("/index.php?action=search&search-content=Al&search-where=mentor"
                                  "&search-active=on")
    assert response.status_code == 301
    assert response.headers["Location"] == "/suche?q=Al&where=mentor&s=1&active=on"


@pytest.mark.parametrize("query", ["action=doesnotexist", "action=viewmentor", "action=viewmentee&id=abc",
                                   "action=viewmentor&id=²",
                                   "action=edit&what=foo&id=1"])
def test_legacy_unknown_gives_404(offline_client, query):
    response = offline_client.get(f"/index.php?{query}")
    assert response.status_code == 404
    assert "Seite nicht gefunden" in response.get_data(as_text=True)


def test_static_pages_render_without_database(offline_client):
    for path in ("/", "/info", "/wartung", "/anmelden"):
        response = offline_client.get(path)
        assert response.status_code == 200, path
        body = response.get_data(as_text=True)
        assert "Mentorenprogramm" in body
        assert "?" in body   # sidebar counts unknown


def test_start_page_has_logo_and_tile_icons(offline_client):
    body = offline_client.get("/").get_data(as_text=True)
    assert body.count('class="tile"') == body.count('<svg class="icon"') == 7
    for name in ("logo.svg", "icons.svg"):
        assert f"/static/{name}?v=" in body
        response = offline_client.get(f"/static/{name}")
        assert response.status_code == 200 and response.mimetype == "image/svg+xml"
    sprite = offline_client.get("/static/icons.svg").get_data(as_text=True)
    for symbol in ("mentor", "mentees", "changes", "maintenance", "stats", "search", "log"):
        assert f'<symbol id="{symbol}"' in sprite


def test_database_down_gives_503(offline_client):
    response = offline_client.get("/mentoren")
    assert response.status_code == 503
    assert "Datenbank" in response.get_data(as_text=True)


def test_protected_pages_redirect_to_login(offline_client):
    for path in ("/passwort", "/mentor/1/bearbeiten", "/mentee/1/bearbeiten", "/betreuung?mentee_id=1",
                 "/betreuung/neu?mentee_id=1"):
        response = offline_client.get(path)
        assert response.status_code == 302, path
        assert response.headers["Location"].startswith("/anmelden?next=")


def test_post_without_csrf_is_rejected(offline_client):
    assert offline_client.post("/anmelden", data={"user": "a", "password": "b"}).status_code == 400
    for token in ("ünicode", "²"):
        data = {"user": "a", "password": "b", "csrf_token": token}
        assert offline_client.post("/anmelden", data=data).status_code == 400
    assert offline_client.post("/abmelden").status_code == 400


def test_suggest_short_prefix_needs_no_database(offline_client):
    assert offline_client.get("/api/suggest?q=a").get_json() == []


def test_sql_dumps(tmp_path):
    from mpweb import create_app
    for name in ("wpmp-2026-10-20.sql.bz2", "wpmp-2026-10-24.sql.bz2", "wpmp-2026-10-25.sql.bz2", "other.txt"):
        (tmp_path / name).write_bytes(b"BZh" + b"x" * 2048)
    app = create_app({"TESTING": True, "DUMP_DIR": str(tmp_path), "DUMPS_NOT_BEFORE": "2026-10-24",
                      "MP_DB_HOST": "127.0.0.1", "WIKI_DB_HOST": "127.0.0.1", "DB_PORT": 9})
    client = app.test_client()
    body = client.get("/sql-dumps/").get_data(as_text=True)
    assert body.index("wpmp-2026-10-25") < body.index("wpmp-2026-10-24")
    assert "wpmp-2026-10-20" not in body and "other.txt" not in body
    response = client.get("/sql-dumps/wpmp-2026-10-25.sql.bz2")
    assert response.status_code == 200 and response.data.startswith(b"BZh")
    for name in ("wpmp-2026-10-20.sql.bz2", "other.txt", "..%2Fsecret"):
        assert client.get(f"/sql-dumps/{name}").status_code == 404


def test_static_files_are_versioned_cached_and_gzipped(offline_client):
    import gzip
    import re
    page = offline_client.get("/info").get_data(as_text=True)
    url = re.search(r'href="(/static/style\.css\?v=\d+)"', page).group(1)
    plain = offline_client.get(url)
    assert "max-age=31536000" in plain.headers["Cache-Control"]
    assert "Content-Encoding" not in plain.headers
    zipped = offline_client.get(url, headers={"Accept-Encoding": "gzip, br"})
    assert zipped.headers["Content-Encoding"] == "gzip"
    assert "Accept-Encoding" in zipped.headers["Vary"]
    assert gzip.decompress(zipped.data) == plain.data
    assert int(zipped.headers["Content-Length"]) == len(zipped.data) < len(plain.data)


def test_html_is_gzipped_but_small_and_binary_responses_are_not(offline_client):
    import gzip
    page = offline_client.get("/info", headers={"Accept-Encoding": "gzip"})
    assert page.headers["Content-Encoding"] == "gzip"
    assert "Mentorenprogramm" in gzip.decompress(page.data).decode()
    small = offline_client.get("/index.php?action=about", headers={"Accept-Encoding": "gzip"})
    assert "Content-Encoding" not in small.headers
    png = offline_client.get("/static/favicon-256x256.png", headers={"Accept-Encoding": "gzip"})
    assert png.status_code == 200 and "Content-Encoding" not in png.headers


@pytest.mark.parametrize("target", ["//evil.example", "/\\evil.example", "/\t/evil.example", "/\n/evil.example",
                                    "https://evil.example", "x", "", None])
def test_next_must_be_a_local_path(offline_client, target):
    with offline_client.application.test_request_context():
        assert _safe_next(target) == "/"
        assert _safe_next("/mentor/102?x=//y") == "/mentor/102?x=//y"


def test_internal_error_page(offline_client):
    def broken():
        raise RuntimeError("boom")
    offline_client.application.view_functions["main.about"] = broken
    offline_client.application.config["PROPAGATE_EXCEPTIONS"] = False
    response = offline_client.get("/info")
    assert response.status_code == 500
    assert "Interner Fehler" in response.get_data(as_text=True)


@pytest.mark.parametrize("path,status", [("/anmelden", 200), ("/index.php?action=login", 301),
                                         ("/static/app.js", 200), ("/gibtsnicht", 404)])
def test_security_headers(offline_client, path, status):
    response = offline_client.get(path, headers={"Accept-Encoding": "gzip"})
    assert response.status_code == status
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
