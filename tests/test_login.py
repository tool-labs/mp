"""Login throttling and sessions, with a repository in memory (no database)."""
import contextlib
import copy

import pytest
from conftest import csrf_from
from mpweb import auth, create_app
from mpweb.views import auth as auth_views

PASSWORD = "geheim123"


class FakeMP:
    def __init__(self):
        self.row = {"mentor_user_id": 101, "mentor_user_name": "Alice", "ma_legacy_hash": None,
                    "ma_legacy_salt": None, "ma_password_hash": auth.hash_password(PASSWORD)}
        self.failed = 0

    def get_credentials(self, name):
        return dict(self.row) if self.row and name == "Alice" else None

    def get_credentials_by_id(self, mentor_id):
        return dict(self.row) if self.row and mentor_id == 101 else None

    def login_locked(self, mentor_id, max_failed, minutes):
        return self.failed >= max_failed

    def count_failed_login(self, mentor_id, minutes):
        self.failed += 1

    def reset_failed_logins(self, mentor_id):
        self.failed = 0

    def set_password_hash(self, mentor_id, password_hash):
        self.row["ma_password_hash"] = password_hash

    def log(self, *args):
        if getattr(self, "log_fails", False):
            raise RuntimeError("log table not writable")

    @contextlib.contextmanager
    def transaction(self):
        saved = copy.deepcopy(self.row)
        try:
            yield
        except BaseException:
            self.row = saved
            raise

    def close(self):
        pass


@pytest.fixture
def fake(monkeypatch):
    fake = FakeMP()
    monkeypatch.setattr(auth, "get_mp", lambda: fake)
    monkeypatch.setattr(auth_views, "get_mp", lambda: fake)
    return fake


@pytest.fixture
def app(fake):
    return create_app({"TESTING": True, "SECRET_KEY": "test", "SESSION_COOKIE_SECURE": False,
                       "MP_DB_HOST": "127.0.0.1", "WIKI_DB_HOST": "127.0.0.1", "DB_PORT": 9})


def login(client, password=PASSWORD, user="Alice"):
    token = csrf_from(client.get("/anmelden"))
    return client.post("/anmelden", data={"user": user, "password": password, "csrf_token": token})


def is_logged_in(client):
    return client.get("/passwort").status_code == 200


def error_text(response):
    body = response.get_data(as_text=True)
    assert "Anmeldung fehlgeschlagen" in body
    return body[body.index("Anmeldung fehlgeschlagen"):].split("<")[0]


def test_login_is_refused_after_too_many_failures(app, fake):
    client = app.test_client()
    for _ in range(auth.MAX_FAILED_LOGINS):
        assert login(client, "falsch").status_code == 200
    response = login(client)                                  # the right password, but locked
    assert response.status_code == 200 and not is_logged_in(client)
    assert fake.failed == auth.MAX_FAILED_LOGINS              # the lock is not extended
    fake.failed = 0                                           # period over
    assert login(client).status_code == 302 and is_logged_in(client)


def test_a_login_resets_the_counter(app, fake):
    client = app.test_client()
    login(client, "falsch")
    assert fake.failed == 1
    login(client)
    assert fake.failed == 0


def test_same_error_for_wrong_password_unknown_user_and_lock(app, fake):
    client = app.test_client()
    wrong, unknown = error_text(login(client, "falsch")), error_text(login(client, user="Niemand"))
    fake.failed = auth.MAX_FAILED_LOGINS
    assert wrong == unknown == error_text(login(client))


def test_unknown_users_cost_a_hash_check(monkeypatch):
    checked = []
    monkeypatch.setattr(auth, "check_password_hash", lambda stored, password: checked.append(stored))
    assert auth.verify_password(None, "x") == (False, False)
    assert checked == [auth._DUMMY_HASH]


def test_password_change_ends_other_sessions_only(app, fake):
    one, two = app.test_client(), app.test_client()
    login(one)
    login(two)
    token = csrf_from(one.get("/passwort"))
    assert one.post("/passwort", data={"current": PASSWORD, "new": "neuespasswort", "repeat": "neuespasswort",
                                       "csrf_token": token}).status_code == 302
    assert is_logged_in(one) and not is_logged_in(two)


def test_removed_account_ends_the_session(app, fake):
    client = app.test_client()
    login(client)
    fake.row = None
    assert not is_logged_in(client)


def test_session_without_version_is_not_accepted(app, fake):
    client = app.test_client()
    with client.session_transaction() as session:             # as written before session versions existed
        session["user_id"], session["user"] = 101, "Alice"
    assert not is_logged_in(client)


def test_session_does_not_contain_the_hash(app, fake):
    client = app.test_client()
    login(client)
    with client.session_transaction() as session:
        assert fake.row["ma_password_hash"] not in str(dict(session))


def test_password_change_and_log_entry_are_one_transaction(app, fake):
    """Review C35: if the log entry cannot be written, the password stays the old one."""
    client = app.test_client()
    login(client)
    token = csrf_from(client.get("/passwort"))
    old_hash = fake.row["ma_password_hash"]
    fake.log_fails = True
    with pytest.raises(RuntimeError):
        client.post("/passwort", data={"current": PASSWORD, "new": "neuespasswort", "repeat": "neuespasswort",
                                       "csrf_token": token})
    assert fake.row["ma_password_hash"] == old_hash
