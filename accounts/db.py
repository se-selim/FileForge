"""SQLite storage for FileForge user accounts.

Kept in its own database file (accounts.db next to jobs.db) so the job store
and its cleanup thread never touch account data.
"""

import secrets
import sqlite3
import threading
from datetime import UTC, datetime, timedelta

SCHEMA = [
    # 1: initial schema
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY,
        sub TEXT NOT NULL UNIQUE,
        email TEXT NOT NULL COLLATE NOCASE,
        name TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user','admin')),
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled')),
        notify_updates INTEGER NOT NULL DEFAULT 1,
        unsubscribe_token TEXT NOT NULL,
        created_at TEXT NOT NULL,
        last_login_at TEXT
    );
    CREATE TABLE user_jobs (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        job_id TEXT NOT NULL,
        token TEXT NOT NULL,
        filename TEXT NOT NULL DEFAULT '',
        job_type TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        PRIMARY KEY (user_id, job_id)
    );
    CREATE INDEX user_jobs_user ON user_jobs (user_id, created_at);
    CREATE TABLE mail_queue (
        id INTEGER PRIMARY KEY,
        to_email TEXT NOT NULL,
        to_name TEXT NOT NULL DEFAULT '',
        subject TEXT NOT NULL,
        text_body TEXT NOT NULL,
        html_body TEXT NOT NULL,
        headers TEXT NOT NULL DEFAULT '{}',
        channel TEXT NOT NULL DEFAULT 'account',
        priority INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','sent','failed')),
        attempts INTEGER NOT NULL DEFAULT 0,
        last_error TEXT,
        created_at TEXT NOT NULL,
        sent_at TEXT
    );
    CREATE INDEX mail_queue_pending ON mail_queue (status, priority DESC, id);
    CREATE INDEX mail_queue_sent ON mail_queue (status, sent_at);
    CREATE TABLE notifications (
        id INTEGER PRIMARY KEY,
        subject TEXT NOT NULL,
        body TEXT NOT NULL,
        recipients INTEGER NOT NULL,
        sent_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT NOT NULL
    );
    """,
]


def now_iso():
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class AccountStore:
    def __init__(self, db_path):
        self.db_path = db_path
        self._lock = threading.Lock()
        with self._connect() as conn:
            self._migrate(conn)

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        return conn

    def _migrate(self, conn):
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for i, sql in enumerate(SCHEMA, start=1):
            if i > version:
                conn.executescript(sql)
                conn.execute(f"PRAGMA user_version = {i}")
        conn.commit()

    def _q(self, sql, params=(), one=False):
        with self._connect() as conn:
            cur = conn.execute(sql, params)
            rows = cur.fetchall()
        if one:
            return dict(rows[0]) if rows else None
        return [dict(r) for r in rows]

    def _x(self, sql, params=()):
        with self._lock, self._connect() as conn:
            cur = conn.execute(sql, params)
            conn.commit()
            return cur.lastrowid, cur.rowcount

    # ── users ──────────────────────────────────────────────────────────────
    def upsert_oidc_user(self, sub, email, name, is_admin):
        """Create or refresh the local mirror of an SKSystems (Authentik) user."""
        row = self.get_user_by_sub(sub)
        role = "admin" if is_admin else "user"
        if row:
            self._x(
                "UPDATE users SET email = ?, name = ?, role = ?, last_login_at = ? WHERE id = ?",
                (email, name, role, now_iso(), row["id"]),
            )
            return self.get_user(row["id"])
        uid, _ = self._x(
            "INSERT INTO users (sub, email, name, role, unsubscribe_token, created_at, last_login_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sub, email, name, role, secrets.token_urlsafe(24), now_iso(), now_iso()),
        )
        return self.get_user(uid)

    def get_user_by_sub(self, sub):
        return self._q("SELECT * FROM users WHERE sub = ?", (sub,), one=True)

    def get_user(self, user_id):
        return self._q("SELECT * FROM users WHERE id = ?", (user_id,), one=True)

    def get_user_by_unsubscribe(self, token):
        return self._q("SELECT * FROM users WHERE unsubscribe_token = ?", (token,), one=True)

    def update_user(self, user_id, **fields):
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        self._x(f"UPDATE users SET {cols} WHERE id = ?", (*fields.values(), user_id))

    def delete_user(self, user_id):
        self._x("DELETE FROM users WHERE id = ?", (user_id,))

    def count_users(self, role=None):
        if role:
            return self._q("SELECT COUNT(*) AS n FROM users WHERE role = ?", (role,), one=True)["n"]
        return self._q("SELECT COUNT(*) AS n FROM users", one=True)["n"]

    def list_users(self, search="", limit=50, offset=0):
        like = f"%{search}%"
        rows = self._q(
            "SELECT u.*, (SELECT COUNT(*) FROM user_jobs j WHERE j.user_id = u.id) AS job_count"
            " FROM users u WHERE u.email LIKE ? OR u.name LIKE ?"
            " ORDER BY u.created_at DESC LIMIT ? OFFSET ?",
            (like, like, limit, offset),
        )
        total = self._q(
            "SELECT COUNT(*) AS n FROM users WHERE email LIKE ? OR name LIKE ?", (like, like), one=True
        )["n"]
        return rows, total

    def notify_recipients(self):
        return self._q(
            "SELECT * FROM users WHERE status = 'active' AND notify_updates = 1 ORDER BY id"
        )

    def user_stats(self):
        return self._q(
            "SELECT COUNT(*) AS total,"
            " SUM(status = 'disabled') AS disabled,"
            " SUM(role = 'admin') AS admins,"
            " SUM(notify_updates = 1 AND status = 'active') AS subscribed,"
            " SUM(created_at >= ?) AS new_7d"
            " FROM users",
            ((datetime.now(UTC) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ"),),
            one=True,
        )

    # ── job history ────────────────────────────────────────────────────────
    def add_user_job(self, user_id, job_id, token, filename="", job_type=""):
        self._x(
            "INSERT OR IGNORE INTO user_jobs (user_id, job_id, token, filename, job_type, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, job_id, token, filename or "", job_type or "", now_iso()),
        )

    def list_user_jobs(self, user_id, limit=200):
        return self._q(
            "SELECT * FROM user_jobs WHERE user_id = ? ORDER BY created_at DESC LIMIT ?", (user_id, limit)
        )

    def delete_user_jobs(self, user_id):
        self._x("DELETE FROM user_jobs WHERE user_id = ?", (user_id,))

    # ── mail queue ─────────────────────────────────────────────────────────
    def enqueue_mail(self, to_email, to_name, subject, text_body, html_body, headers_json, channel, priority):
        mid, _ = self._x(
            "INSERT INTO mail_queue (to_email, to_name, subject, text_body, html_body, headers, channel,"
            " priority, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (to_email, to_name, subject, text_body, html_body, headers_json, channel, priority, now_iso()),
        )
        return mid

    def next_mail(self):
        return self._q(
            "SELECT * FROM mail_queue WHERE status = 'queued' ORDER BY priority DESC, id LIMIT 1", one=True
        )

    def mark_mail(self, mail_id, status, error=None):
        if status == "sent":
            self._x(
                "UPDATE mail_queue SET status = 'sent', sent_at = ?, attempts = attempts + 1, last_error = NULL"
                " WHERE id = ?",
                (now_iso(), mail_id),
            )
        else:
            self._x(
                "UPDATE mail_queue SET status = ?, attempts = attempts + 1, last_error = ? WHERE id = ?",
                (status, (error or "")[:500], mail_id),
            )

    def sent_last_24h(self):
        cutoff = (datetime.now(UTC) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return self._q(
            "SELECT COUNT(*) AS n FROM mail_queue WHERE status = 'sent' AND sent_at >= ?", (cutoff,), one=True
        )["n"]

    def oldest_sent_in_window(self):
        cutoff = (datetime.now(UTC) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
        row = self._q(
            "SELECT MIN(sent_at) AS t FROM mail_queue WHERE status = 'sent' AND sent_at >= ?", (cutoff,), one=True
        )
        return row["t"] if row else None

    def mail_stats(self):
        return self._q(
            "SELECT SUM(status = 'queued') AS queued, SUM(status = 'failed') AS failed,"
            " SUM(status = 'sent') AS sent FROM mail_queue",
            one=True,
        )

    def recent_mail(self, limit=30):
        return self._q(
            "SELECT id, to_email, subject, channel, status, attempts, last_error, created_at, sent_at"
            " FROM mail_queue ORDER BY id DESC LIMIT ?",
            (limit,),
        )

    def retry_failed_mail(self):
        _, n = self._x("UPDATE mail_queue SET status = 'queued' WHERE status = 'failed'")
        return n

    def purge_old_mail(self, days=30):
        cutoff = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self._x("DELETE FROM mail_queue WHERE status != 'queued' AND created_at < ?", (cutoff,))

    # ── notifications log ──────────────────────────────────────────────────
    def log_notification(self, subject, body, recipients, sent_by):
        self._x(
            "INSERT INTO notifications (subject, body, recipients, sent_by, created_at) VALUES (?, ?, ?, ?, ?)",
            (subject, body, recipients, sent_by, now_iso()),
        )

    def list_notifications(self, limit=50):
        return self._q(
            "SELECT n.*, u.email AS sender_email FROM notifications n LEFT JOIN users u ON u.id = n.sent_by"
            " ORDER BY n.id DESC LIMIT ?",
            (limit,),
        )
