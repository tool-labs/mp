"""Login, logout and password change."""
import re

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import auth
from ..comentors import normalize_user
from ..db import get_mp

bp = Blueprint("auth", __name__)
_LOCAL_PATH_RE = re.compile(r"/(?!/)[^\x00-\x1f\x7f\\]*")


def _safe_next(target):
    # only allow local paths, never another host; control characters are refused because some are
    # dropped on the way to the browser, which turns "/<tab>/host" into "//host"
    if target and _LOCAL_PATH_RE.fullmatch(target):
        return target
    return url_for("main.index")


@bp.route("/anmelden", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        user = normalize_user(request.form.get("user", ""))
        password = request.form.get("password", "")
        mp = get_mp()
        credentials = mp.get_credentials(user) if user else None
        mentor_id = credentials["mentor_user_id"] if credentials else None
        locked = bool(credentials) and mp.login_locked(mentor_id, auth.MAX_FAILED_LOGINS, auth.FAILED_LOGIN_PERIOD)
        ok, needs_rehash = auth.verify_password(credentials, password)
        if ok and not locked:
            mp.reset_failed_logins(mentor_id)
            if needs_rehash:
                mp.set_password_hash(mentor_id, auth.hash_password(password))
                credentials = mp.get_credentials_by_id(mentor_id)
            auth.login_user(credentials)
            flash(f"Willkommen, {credentials['mentor_user_name']}! Du bist angemeldet.", "success")
            return redirect(_safe_next(request.args.get("next")))
        if credentials and not locked:
            mp.count_failed_login(mentor_id, auth.FAILED_LOGIN_PERIOD)
        # the same text in all cases, it must not tell which accounts exist
        flash("Anmeldung fehlgeschlagen. Benutzername oder Passwort sind falsch, oder es gab zu viele Fehlversuche. "
              f"Dann ist die Anmeldung höchstens {auth.FAILED_LOGIN_PERIOD} Minuten gesperrt.", "error")
    return render_template("login.html")


@bp.route("/abmelden", methods=["POST"])
def logout():
    auth.logout_user()
    flash("Du wurdest abgemeldet.", "success")
    return redirect(url_for("main.index"))


@bp.route("/passwort", methods=["GET", "POST"])
@auth.login_required
def change_password():
    if request.method == "POST":
        mp = get_mp()
        form = request.form
        ok, _ = auth.verify_password(mp.get_credentials(g.user), form.get("current", ""))
        new = form.get("new", "")
        if not ok:
            flash("Das aktuelle Passwort ist falsch.", "error")
        elif len(new) < auth.MIN_PASSWORD_LENGTH:
            flash(f"Das neue Passwort muss mindestens {auth.MIN_PASSWORD_LENGTH} Zeichen lang sein.", "error")
        elif new != form.get("repeat", ""):
            flash("Die beiden neuen Passwörter stimmen nicht überein.", "error")
        else:
            with mp.transaction():      # change and log entry together (review C35)
                mp.set_password_hash(g.user_id, auth.hash_password(new))
                mp.log(g.user, "Changed user password", "change_password", 0)
            auth.login_user(mp.get_credentials_by_id(g.user_id))    # ends all other sessions of this account
            flash("Das Passwort wurde geändert.", "success")
            return redirect(url_for("main.index"))
    return render_template("change_password.html", min_length=auth.MIN_PASSWORD_LENGTH)
