"""Minimal OpenID Connect (authorization code + PKCE) client for Authentik.

The browser is sent to the public issuer (https://auth.sksystemsllc.com/...),
but server-to-server calls (token, userinfo) can go straight to Authentik on
the NAS via OIDC_INTERNAL_URL, because Cloudflare Bot Fight Mode challenges
non-browser requests to the public hostname. The Host header is set to the
public host so Authentik issues tokens for the right issuer.

The ID token is not signature-checked: it is received directly from the token
endpoint over a channel we trust (OIDC Core 3.1.3.7), and the identity used
comes from the userinfo endpoint called with the fresh access token.
"""

import base64
import hashlib
import secrets
from urllib.parse import urlencode, urlparse

import requests


class OIDCError(Exception):
    pass


class OIDCClient:
    def __init__(self, issuer, client_id, client_secret, internal_url=""):
        self.issuer = issuer.rstrip("/") + "/"
        self.client_id = client_id
        self.client_secret = client_secret
        p = urlparse(self.issuer)
        self.public_base = f"{p.scheme}://{p.netloc}"
        self.public_host = p.netloc
        self.internal_base = (internal_url or "").rstrip("/") or self.public_base

    # Authentik's fixed endpoint layout (shared by all applications).
    @property
    def authorize_url(self):
        return self.public_base + "/application/o/authorize/"

    @property
    def end_session_url(self):
        return self.issuer + "end-session/"

    def _server(self, path):
        return self.internal_base + path

    def _headers(self):
        if self.internal_base != self.public_base:
            return {"Host": self.public_host, "X-Forwarded-Proto": "https", "X-Forwarded-Host": self.public_host}
        return {}

    def begin(self, redirect_uri):
        """Return (url, state_dict) for the authorization redirect."""
        state = secrets.token_urlsafe(24)
        nonce = secrets.token_urlsafe(24)
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": redirect_uri,
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return self.authorize_url + "?" + urlencode(params), {
            "state": state, "nonce": nonce, "verifier": verifier, "redirect_uri": redirect_uri,
        }

    def finish(self, code, saved):
        """Exchange the code and return (userinfo dict, id_token str)."""
        try:
            r = requests.post(
                self._server("/application/o/token/"),
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": saved["redirect_uri"],
                    "code_verifier": saved["verifier"],
                },
                auth=(self.client_id, self.client_secret),
                headers=self._headers(),
                timeout=15,
            )
        except requests.RequestException as exc:
            raise OIDCError(f"token request failed: {exc}") from exc
        if r.status_code != 200:
            raise OIDCError(f"token endpoint returned {r.status_code}: {r.text[:200]}")
        tok = r.json()
        access = tok.get("access_token")
        if not access:
            raise OIDCError("no access token")
        id_token = tok.get("id_token", "")
        if id_token:
            claims = _unverified_claims(id_token)
            if claims.get("nonce") and claims["nonce"] != saved["nonce"]:
                raise OIDCError("nonce mismatch")
            aud = claims.get("aud")
            if aud and self.client_id not in (aud if isinstance(aud, list) else [aud]):
                raise OIDCError("audience mismatch")
        try:
            u = requests.get(
                self._server("/application/o/userinfo/"),
                headers={"Authorization": f"Bearer {access}", **self._headers()},
                timeout=15,
            )
        except requests.RequestException as exc:
            raise OIDCError(f"userinfo request failed: {exc}") from exc
        if u.status_code != 200:
            raise OIDCError(f"userinfo returned {u.status_code}")
        return u.json(), id_token

    def logout_url(self, id_token, post_logout_redirect_uri):
        params = {"post_logout_redirect_uri": post_logout_redirect_uri, "client_id": self.client_id}
        if id_token:
            params["id_token_hint"] = id_token
        return self.end_session_url + "?" + urlencode(params)


def _unverified_claims(jwt):
    import json

    try:
        payload = jwt.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return {}
