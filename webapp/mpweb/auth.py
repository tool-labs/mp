"""Login, password hashing and CSRF protection."""
import functools
import hashlib
import hmac
import secrets

from flask import abort, current_app, flash, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_mp

MIN_PASSWORD_LENGTH = 8
MAX_FAILED_LOGINS = 10      # per account, then the login is refused until the period is over
FAILED_LOGIN_PERIOD = 15    # minutes since the first failed login

# checked for unknown users, so that they are not recognizable by the answer time
_DUMMY_HASH = generate_password_hash(secrets.token_hex(16))


def legacy_hash(password, salt):
    """The PHP application's ``sha1(salt . sha1(salt . sha1(pw)))``."""
    def sha1(text):
        return hashlib.sha1(text.encode("utf-8")).hexdigest()
    return sha1(salt + sha1(salt + sha1(password)))


def hash_password(password):
    return generate_password_hash(password)


def verify_password(credentials, password):
    """Check *password* against a ``mentor_auth`` row.

    Returns ``(ok, needs_rehash)``; legacy SHA1 hashes are accepted once and
    should then be replaced by a modern hash.
    """
    if not password:
        return False, False
    if credentials and credentials.get("ma_password_hash"):
        return check_password_hash(credentials["ma_password_hash"], password), False
    check_password_hash(_DUMMY_HASH, password)
    if not credentials:
        return False, False
    legacy, salt = credentials.get("ma_legacy_hash"), credentials.get("ma_legacy_salt")
    if legacy and salt is not None:
        return hmac.compare_digest(legacy_hash(password, salt), legacy.strip()), True
    return False, False


def session_version(credentials):
    """Changes with the password, so that a new password ends all other sessions.

    The cookie is signed, but readable: the hash itself must not be in it.
    """
    stored = credentials.get("ma_password_hash") or credentials.get("ma_legacy_hash") or ""
    return hmac.new(current_app.secret_key.encode(), stored.encode(), hashlib.sha256).hexdigest()[:32]


def login_user(credentials):
    session.clear()
    session.permanent = True
    session["user_id"] = credentials["mentor_user_id"]
    session["version"] = session_version(credentials)


def logout_user():
    session.clear()


def load_user():
    """The account is read on every request: a session ends when the account is removed or its password changes."""
    g.user = g.user_id = None
    if request.endpoint == "static" or "user_id" not in session:
        return
    credentials = get_mp().get_credentials_by_id(session["user_id"])
    if credentials and hmac.compare_digest(session.get("version", ""), session_version(credentials)):
        g.user = credentials["mentor_user_name"]
        g.user_id = credentials["mentor_user_id"]
    else:
        session.clear()


def login_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if not g.get("user"):
            flash("Du musst angemeldet sein, um diese Seite zu nutzen.", "error")
            return redirect(url_for("auth.login", next=request.full_path))
        return view(*args, **kwargs)
    return wrapped


# ------------------------------------------------------------------ CSRF

def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def check_csrf():
    if request.method != "POST":
        return
    sent = request.form.get("csrf_token", "")
    # bytes: compare_digest() raises TypeError for str with non-ASCII characters (HTTP 500 instead of 400)
    if not sent or not hmac.compare_digest(sent.encode(), session.get("csrf", "").encode()):
        abort(400, "Ungültiges oder abgelaufenes Formular. Bitte lade die Seite neu.")
