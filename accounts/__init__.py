"""FileForge user accounts with the shared SKSystems sign-in (Authentik OIDC).

Sign-up, email confirmation, password reset and captcha happen on the
SKSystems sign-in (Authentik). FileForge keeps a small local mirror of each
user (keyed by the OIDC `sub`) for history, email preferences, admin and
"Notify users".

Environment:
  OIDC_ISSUER          e.g. https://auth.sksystemsllc.com/application/o/fileforge/
  OIDC_CLIENT_ID / OIDC_CLIENT_SECRET
  OIDC_ADMIN_GROUP     Authentik group whose members are FileForge admins (default "SKSystems Admins")
  ADMIN_EMAILS         comma-separated emails that are always admins (fallback)
  SKSYSTEMS_ACCOUNT_URL  where users manage profile/password (default <issuer host>/if/user/)
  APP_URL              public base URL used in emails (default request host)
  SMTP_* / MAIL_*      see accounts/mailer.py
"""

import functools
import logging
import math
import os
from urllib.parse import urlencode, urlparse

from flask import (
    Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, session, url_for,
)

from .db import AccountStore
from .mailer import PRIORITY_NOTICE, Mailer

logger = logging.getLogger(__name__)

account_bp = Blueprint("account", __name__, url_prefix="/account")
admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


def _ext():
    return current_app.extensions["fileforge_accounts"]


class Accounts:
    def __init__(self, app, data_dir, csrf=None, limiter=None):
        self.store = AccountStore(os.path.join(data_dir, "accounts.db"))
        self.mailer = Mailer(self.store, data_dir)
        self.issuer = os.environ.get("OIDC_ISSUER", "").strip()
        self.client_id = os.environ.get("OIDC_CLIENT_ID", "").strip()
        self.client_secret = os.environ.get("OIDC_CLIENT_SECRET", "").strip()
        self.admin_group = os.environ.get("OIDC_ADMIN_GROUP", "SKSystems Admins").strip()
        self.admin_emails = {
            e.strip().lower() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()
        }
        default_account = ""
        if self.issuer:
            p = urlparse(self.issuer)
            default_account = f"{p.scheme}://{p.netloc}/if/user/"
        self.account_url = os.environ.get("SKSYSTEMS_ACCOUNT_URL", default_account).strip()
        self.app_url = os.environ.get("APP_URL", "").strip().rstrip("/")
        self.oauth_client = None

        if self.enabled:
            from authlib.integrations.flask_client import OAuth

            oauth = OAuth(app)
            self.oauth_client = oauth.register(
                name="sksystems",
                client_id=self.client_id,
                client_secret=self.client_secret,
                server_metadata_url=self.issuer.rstrip("/") + "/.well-known/openid-configuration",
                client_kwargs={"scope": "openid email profile", "code_challenge_method": "S256"},
            )

        app.extensions["fileforge_accounts"] = self
        app.register_blueprint(account_bp)
        app.register_blueprint(admin_bp)
        if csrf is not None:
            csrf.exempt(unsubscribe_one_click)
        if limiter is not None:
            limiter.limit("20/minute")(account_bp)
            limiter.limit("60/minute")(admin_bp)

        app.before_request(self._load_user)
        app.context_processor(lambda: {
            "current_user": g.get("user"),
            "accounts_enabled": self.enabled,
            "sksystems_account_url": self.account_url,
        })
        if os.environ.get("MAIL_WORKER", "1").strip().lower() not in ("0", "false", "no"):
            self.mailer.start()

    @property
    def enabled(self):
        return bool(self.issuer and self.client_id and self.client_secret)

    def _load_user(self):
        g.user = None
        uid = session.get("uid")
        if not uid:
            return
        user = self.store.get_user(uid)
        if not user or user["status"] != "active":
            session.pop("uid", None)
            session.pop("id_token", None)
            return
        g.user = user

    def base_url(self):
        return self.app_url or request.host_url.rstrip("/")

    # Called from app.py whenever a job is created.
    def record_job(self, job_id, token, filename="", job_type=""):
        user = g.get("user")
        if user:
            self.store.add_user_job(user["id"], job_id, token, filename, job_type)


def login_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if not g.get("user"):
            return redirect(url_for("account.login", next=request.full_path))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        user = g.get("user")
        if not user:
            return redirect(url_for("account.login", next=request.full_path))
        if user["role"] != "admin":
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def _safe_next(value):
    if value and value.startswith("/") and not value.startswith("//") and "\\" not in value:
        return value
    return url_for("account.dashboard")


# ── account ────────────────────────────────────────────────────────────────
@account_bp.route("/login")
def login():
    ext = _ext()
    if g.get("user"):
        return redirect(_safe_next(request.args.get("next")))
    if not ext.enabled:
        flash("Sign-in is not available right now. Please try again later.", "error")
        return redirect(url_for("index"))
    session["login_next"] = _safe_next(request.args.get("next"))
    redirect_uri = url_for("account.callback", _external=True)
    return ext.oauth_client.authorize_redirect(redirect_uri)


@account_bp.route("/callback")
def callback():
    ext = _ext()
    if not ext.enabled:
        abort(404)
    if request.args.get("error"):
        flash("Sign-in was cancelled.", "error")
        return redirect(url_for("index"))
    try:
        token = ext.oauth_client.authorize_access_token()
    except Exception as exc:
        logger.warning("OIDC callback failed: %s", exc)
        flash("Sign-in failed. Please try again.", "error")
        return redirect(url_for("index"))
    info = token.get("userinfo") or ext.oauth_client.userinfo()
    sub = info.get("sub")
    email = (info.get("email") or "").strip()
    if not sub or not email:
        flash("Your SKSystems account has no email address.", "error")
        return redirect(url_for("index"))
    if info.get("email_verified") is False:
        flash("Please confirm your email address first (check your inbox), then sign in again.", "error")
        return redirect(url_for("index"))
    name = info.get("name") or info.get("preferred_username") or email.split("@")[0]
    groups = info.get("groups") or []
    is_admin = ext.admin_group in groups or email.lower() in ext.admin_emails
    user = ext.store.upsert_oidc_user(sub, email, name, is_admin)
    if user["status"] != "active":
        flash("This account has been disabled. Contact us if you think this is a mistake.", "error")
        return redirect(url_for("index"))

    session.pop("uid", None)
    session["uid"] = user["id"]
    session["id_token"] = token.get("id_token", "")
    session.permanent = True
    # Keep jobs made before signing in.
    for j in session.get("my_jobs", []):
        ext.store.add_user_job(user["id"], j["job_id"], j["token"])
    flash(f"Signed in as {email}.", "success")
    return redirect(session.pop("login_next", None) or url_for("account.dashboard"))


@account_bp.route("/logout", methods=["POST"])
def logout():
    ext = _ext()
    id_token = session.pop("id_token", "")
    session.pop("uid", None)
    session["my_jobs"] = []
    session.modified = True
    home = ext.base_url() + url_for("index")
    if ext.enabled and id_token:
        try:
            end = ext.oauth_client.load_server_metadata().get("end_session_endpoint")
            if end:
                return redirect(end + "?" + urlencode({"id_token_hint": id_token, "post_logout_redirect_uri": home}))
        except Exception:
            pass
    return redirect(home)


@account_bp.route("/", methods=["GET", "POST"])
@login_required
def dashboard():
    ext = _ext()
    user = g.user
    if request.method == "POST":
        action = request.form.get("action")
        if action == "prefs":
            ext.store.update_user(user["id"], notify_updates=1 if request.form.get("notify_updates") else 0)
            flash("Email preferences saved.", "success")
        elif action == "clear_history":
            ext.store.delete_user_jobs(user["id"])
            flash("Your FileForge history was cleared.", "success")
        elif action == "delete_data":
            ext.store.delete_user(user["id"])
            session.pop("uid", None)
            session["my_jobs"] = []
            flash("Your FileForge data was deleted. Your SKSystems account itself is unchanged.", "success")
            return redirect(url_for("index"))
        return redirect(url_for("account.dashboard"))
    jobs = ext.store.list_user_jobs(user["id"], limit=10)
    return render_template("account/dashboard.html", user=user, jobs=jobs)


@account_bp.route("/unsubscribe/<token>", methods=["GET", "POST"])
def unsubscribe(token):
    ext = _ext()
    user = ext.store.get_user_by_unsubscribe(token)
    if not user:
        return render_template("account/unsubscribe.html", user=None, done=False), 404
    done = False
    if request.method == "POST":
        ext.store.update_user(user["id"], notify_updates=0)
        done = True
    return render_template("account/unsubscribe.html", user=user, done=done, token=token)


@account_bp.route("/unsubscribe/<token>/one-click", methods=["POST"])
def unsubscribe_one_click(token):
    """RFC 8058 List-Unsubscribe-Post target (mail clients post without a CSRF token)."""
    ext = _ext()
    user = ext.store.get_user_by_unsubscribe(token)
    if user:
        ext.store.update_user(user["id"], notify_updates=0)
    return ("", 204)


# ── admin ──────────────────────────────────────────────────────────────────
PER_PAGE = 25


@admin_bp.route("/")
@admin_required
def index():
    ext = _ext()
    search = request.args.get("q", "").strip()
    page = max(1, request.args.get("page", 1, type=int))
    users, total = ext.store.list_users(search, PER_PAGE, (page - 1) * PER_PAGE)
    return render_template(
        "admin/users.html",
        users=users, total=total, search=search, page=page, pages=max(1, math.ceil(total / PER_PAGE)),
        stats=ext.store.user_stats(), mail=ext.store.mail_stats(),
        remaining=ext.mailer.remaining_today(), limit=ext.mailer.daily_limit,
    )


@admin_bp.route("/users/<int:user_id>", methods=["GET", "POST"])
@admin_required
def user_detail(user_id):
    ext = _ext()
    user = ext.store.get_user(user_id)
    if not user:
        abort(404)
    if request.method == "POST":
        action = request.form.get("action")
        if user["id"] == g.user["id"] and action in ("disable", "delete"):
            flash("You can't disable or delete your own account here.", "error")
        elif action == "disable":
            ext.store.update_user(user_id, status="disabled")
            flash(f"{user['email']} can no longer use FileForge accounts.", "success")
        elif action == "enable":
            ext.store.update_user(user_id, status="active")
            flash(f"{user['email']} was re-enabled.", "success")
        elif action == "unsubscribe":
            ext.store.update_user(user_id, notify_updates=0)
            flash("Unsubscribed from notices.", "success")
        elif action == "subscribe":
            ext.store.update_user(user_id, notify_updates=1)
            flash("Subscribed to notices.", "success")
        elif action == "delete":
            ext.store.delete_user(user_id)
            flash(f"FileForge data for {user['email']} deleted.", "success")
            return redirect(url_for("admin.index"))
        return redirect(url_for("admin.user_detail", user_id=user_id))
    jobs = ext.store.list_user_jobs(user_id, limit=50)
    return render_template("admin/user.html", user=user, jobs=jobs, account_url=ext.account_url)


def _notice_footer(ext, user):
    link = ext.base_url() + url_for("account.unsubscribe", token=user["unsubscribe_token"])
    return f"You get this because you have a FileForge account and chose product updates. Unsubscribe: {link}"


def _queue_notice(ext, user, subject, body):
    unsub = ext.base_url() + url_for("account.unsubscribe", token=user["unsubscribe_token"])
    one_click = ext.base_url() + url_for("account.unsubscribe_one_click", token=user["unsubscribe_token"])
    ext.mailer.queue(
        user["email"], user["name"], subject, subject,
        [p.strip() for p in body.split("\n\n") if p.strip()],
        link=ext.base_url() + url_for("index"), button="Open FileForge",
        footer=_notice_footer(ext, user),
        headers={"List-Unsubscribe": f"<{one_click}>, <{unsub}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"},
        channel="notice", priority=PRIORITY_NOTICE,
    )


@admin_bp.route("/notify", methods=["GET", "POST"])
@admin_required
def notify():
    ext = _ext()
    recipients = ext.store.notify_recipients()
    subject = request.form.get("subject", "").strip()
    body = request.form.get("body", "").strip()
    if request.method == "POST":
        action = request.form.get("action")
        if not subject or not body:
            flash("Subject and message are both required.", "error")
        elif len(subject) > 150 or len(body) > 10000:
            flash("Subject or message is too long.", "error")
        elif action == "test":
            _queue_notice(ext, g.user, "[Test] " + subject, body)
            flash(f"Test queued to {g.user['email']}.", "success")
        elif action == "send":
            if request.form.get("confirm") != str(len(recipients)):
                flash("Please tick the confirmation box.", "error")
            else:
                for u in recipients:
                    _queue_notice(ext, u, subject, body)
                ext.store.log_notification(subject, body, len(recipients), g.user["id"])
                flash(
                    f"Queued for {len(recipients)} users. Up to {ext.mailer.daily_limit} emails go out per 24 hours; "
                    "the rest wait in the queue.", "success",
                )
                return redirect(url_for("admin.mail"))
    return render_template(
        "admin/notify.html", recipients=len(recipients), subject=subject, body=body,
        history=ext.store.list_notifications(10), remaining=ext.mailer.remaining_today(),
        limit=ext.mailer.daily_limit,
    )


@admin_bp.route("/mail", methods=["GET", "POST"])
@admin_required
def mail():
    ext = _ext()
    if request.method == "POST" and request.form.get("action") == "retry":
        n = ext.store.retry_failed_mail()
        ext.mailer._wake.set()
        flash(f"{n} failed message(s) re-queued.", "success")
        return redirect(url_for("admin.mail"))
    return render_template(
        "admin/mail.html", rows=ext.store.recent_mail(50), stats=ext.store.mail_stats(),
        remaining=ext.mailer.remaining_today(), limit=ext.mailer.daily_limit, configured=ext.mailer.configured,
    )


@admin_bp.route("/api/stats")
@admin_required
def api_stats():
    ext = _ext()
    return jsonify({"users": ext.store.user_stats(), "mail": ext.store.mail_stats()})
