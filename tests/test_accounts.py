import os
import uuid

import pytest


@pytest.fixture()
def ext(flask_app):
    return flask_app.extensions["fileforge_accounts"]


def make_user(ext, admin=False, email=None):
    email = email or f"u{uuid.uuid4().hex[:8]}@example.com"
    return ext.store.upsert_oidc_user(f"sub-{uuid.uuid4()}", email, "Test User", admin)


def sign_in(client, user):
    with client.session_transaction() as s:
        s["uid"] = user["id"]


def test_anonymous_account_redirects_to_login(client):
    r = client.get("/account/")
    assert r.status_code == 302
    assert "/account/login" in r.headers["Location"]


def test_login_without_oidc_config_is_graceful(client, ext):
    assert not ext.enabled
    r = client.get("/account/login")
    assert r.status_code == 302
    assert r.headers["Location"].endswith("/")


def test_dashboard_and_prefs(client, ext):
    user = make_user(ext)
    sign_in(client, user)
    r = client.get("/account/")
    assert r.status_code == 200
    assert user["email"].encode() in r.data
    r = client.post("/account/", data={"action": "prefs"})
    assert r.status_code == 302
    assert ext.store.get_user(user["id"])["notify_updates"] == 0


def test_header_shows_account_link_when_signed_in(client, ext):
    user = make_user(ext)
    sign_in(client, user)
    r = client.get("/about")
    assert b'href="/account/"' in r.data
    assert b'href="/admin/"' not in r.data


def test_admin_requires_admin_role(client, ext):
    sign_in(client, make_user(ext))
    assert client.get("/admin/").status_code == 403


def test_admin_pages_render(client, ext):
    admin = make_user(ext, admin=True)
    other = make_user(ext)
    sign_in(client, admin)
    r = client.get("/admin/?q=" + other["email"])
    assert r.status_code == 200 and other["email"].encode() in r.data
    assert client.get(f"/admin/users/{other['id']}").status_code == 200
    assert client.get("/admin/notify").status_code == 200
    assert client.get("/admin/mail").status_code == 200


def test_admin_disable_logs_user_out(flask_app, ext):
    admin = make_user(ext, admin=True)
    victim = make_user(ext)
    a = flask_app.test_client()
    sign_in(a, admin)
    a.post(f"/admin/users/{victim['id']}", data={"action": "disable"})
    v = flask_app.test_client()
    sign_in(v, victim)
    assert v.get("/account/").status_code == 302


def test_admin_cannot_disable_self(client, ext):
    admin = make_user(ext, admin=True)
    sign_in(client, admin)
    client.post(f"/admin/users/{admin['id']}", data={"action": "disable"})
    assert ext.store.get_user(admin["id"])["status"] == "active"


def test_notify_requires_confirmation_and_queues(client, ext):
    admin = make_user(ext, admin=True)
    sign_in(client, admin)
    recipients = len(ext.store.notify_recipients())
    before = ext.store.mail_stats()["queued"] or 0
    client.post("/admin/notify", data={"subject": "Hi", "body": "News", "action": "send"})
    assert (ext.store.mail_stats()["queued"] or 0) == before
    client.post("/admin/notify", data={"subject": "Hi", "body": "News", "action": "send", "confirm": str(recipients)})
    assert (ext.store.mail_stats()["queued"] or 0) == before + recipients


def test_mailer_respects_daily_limit_and_writes_outbox(ext, tmp_path):
    from accounts.db import AccountStore
    from accounts.mailer import Mailer

    store = AccountStore(str(tmp_path / "a.db"))
    m = Mailer(store, str(tmp_path))
    m.daily_limit = 2
    assert not m.configured
    for i in range(3):
        m.queue(f"x{i}@example.com", "X", "Subj", "Heading", ["Para"], link="https://fileforge.cloud/")
    assert m.process_once() == 2
    assert store.mail_stats()["queued"] == 1
    outbox = (tmp_path / "mail-outbox.log").read_text()
    assert "x0@example.com" in outbox and "fileforge.cloud" in outbox


def test_unsubscribe_link_and_one_click(client, ext):
    user = make_user(ext)
    token = user["unsubscribe_token"]
    assert client.get(f"/account/unsubscribe/{token}").status_code == 200
    client.post(f"/account/unsubscribe/{token}")
    assert ext.store.get_user(user["id"])["notify_updates"] == 0
    ext.store.update_user(user["id"], notify_updates=1)
    assert client.post(f"/account/unsubscribe/{token}/one-click").status_code == 204
    assert ext.store.get_user(user["id"])["notify_updates"] == 0
    assert client.get("/account/unsubscribe/bogus").status_code == 404


def test_history_shows_account_jobs(client, ext):
    user = make_user(ext)
    ext.store.add_user_job(user["id"], str(uuid.uuid4()), "tok", "old-report.pdf", "ocr")
    sign_in(client, user)
    r = client.get("/history")
    assert r.status_code == 200
    assert b"old-report.pdf" in r.data
    client.delete("/api/history")
    assert ext.store.list_user_jobs(user["id"]) == []


def test_logout_clears_session(client, ext):
    user = make_user(ext)
    sign_in(client, user)
    r = client.post("/account/logout")
    assert r.status_code == 302
    with client.session_transaction() as s:
        assert "uid" not in s


def test_oidc_login_flow_end_to_end(flask_app, ext, monkeypatch):
    import json
    import base64
    from urllib.parse import parse_qs, urlparse

    import accounts.oidc as oidc_mod
    from accounts.oidc import OIDCClient

    client_obj = OIDCClient("https://auth.example.com/application/o/fileforge/", "fileforge", "s3cret",
                            internal_url="http://authentik.internal:9000")
    monkeypatch.setattr(ext, "oidc", client_obj)
    monkeypatch.setattr(ext, "issuer", client_obj.issuer)
    monkeypatch.setattr(ext, "client_id", "fileforge")
    monkeypatch.setattr(ext, "client_secret", "s3cret")
    calls = {}

    class Resp:
        def __init__(self, status, data):
            self.status_code, self._d, self.text = status, data, json.dumps(data)

        def json(self):
            return self._d

    def fake_post(url, data=None, auth=None, headers=None, timeout=None):
        calls["post"] = (url, data, auth, headers)
        payload = base64.urlsafe_b64encode(json.dumps({"nonce": calls["nonce"], "aud": "fileforge"}).encode()).decode().rstrip("=")
        return Resp(200, {"access_token": "at", "id_token": f"x.{payload}.y"})

    def fake_get(url, headers=None, timeout=None):
        calls["get"] = (url, headers)
        return Resp(200, {"sub": "abc123", "email": "new@example.com", "name": "New Person",
                          "email_verified": True, "groups": ["SKSystems Admins"]})

    monkeypatch.setattr(oidc_mod.requests, "post", fake_post)
    monkeypatch.setattr(oidc_mod.requests, "get", fake_get)

    c = flask_app.test_client()
    r = c.get("/account/login?next=/history")
    assert r.status_code == 302
    loc = urlparse(r.headers["Location"])
    assert loc.netloc == "auth.example.com"
    q = parse_qs(loc.query)
    assert q["code_challenge_method"] == ["S256"] and q["client_id"] == ["fileforge"]
    calls["nonce"] = q["nonce"][0]

    r = c.get(f"/account/callback?code=abc&state=wrong")
    assert "/account/" not in r.headers["Location"]  # bad state rejected

    r = c.get("/account/login?next=/history")
    q = parse_qs(urlparse(r.headers["Location"]).query)
    calls["nonce"] = q["nonce"][0]
    r = c.get(f"/account/callback?code=abc&state={q['state'][0]}")
    assert r.status_code == 302 and r.headers["Location"].endswith("/history")
    assert calls["post"][0] == "http://authentik.internal:9000/application/o/token/"
    assert calls["post"][3]["Host"] == "auth.example.com"
    user = ext.store.get_user_by_sub("abc123")
    assert user["email"] == "new@example.com" and user["role"] == "admin"
    assert c.get("/admin/").status_code == 200

    r = c.post("/account/logout")
    assert r.headers["Location"].startswith("https://auth.example.com/application/o/fileforge/end-session/")
