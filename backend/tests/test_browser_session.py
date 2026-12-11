"""Remembered grants remain scoped/revocable; no device requests or schema changes."""
import json
import sqlite3
import time
from hashlib import sha256
from pathlib import Path

from cryptography.fernet import Fernet
from test_http import API, migrated, server  # noqa: F401

BASE = "/api/v1/browser-session"


def remember(c, a):
    return c.post(BASE + "/remember", json={}, headers={
        **a.headers, "Origin": str(c.base_url).rstrip("/")})


def test_remember_select_forget_and_explicit_export(migrated):
    with server(*migrated) as c:
        a, b, stranger = API(c), API(c), API(c)
        origin = {"Origin": str(c.base_url).rstrip("/")}
        r = remember(c, a)
        assert r.status_code == 200
        assert "HttpOnly" in r.headers["set-cookie"]
        assert "SameSite=strict" in r.headers["set-cookie"]
        assert "Max-Age=604800" in r.headers["set-cookie"]
        assert a.project["token"] not in r.text + r.headers["set-cookie"]
        assert c.get(a.base).status_code == 200
        assert c.get(stranger.base).status_code == 401
        assert remember(c, b).status_code == 200
        data = c.get(BASE).json()["data"]
        assert len(data["projects"]) == 2 and data["selected"] == b.project["id"]
        # Another tab's selection does not change the authorization of a path.
        assert c.get(a.base).status_code == c.get(b.base).status_code == 200
        assert c.post(BASE + "/select", json={"project_id": a.project["id"]}, headers=origin).status_code == 200
        assert c.get(BASE).json()["data"]["selected"] == a.project["id"]
        assert c.post(BASE + "/select", json={"project_id": stranger.project["id"]}, headers=origin).status_code == 401
        exported = c.post(BASE + "/export", json={"project_id": a.project["id"]}, headers=origin)
        assert exported.json()["data"]["token"] == a.project["token"]
        assert exported.headers["cache-control"] == "no-store"
        assert c.post(BASE + "/export", json={"project_id": stranger.project["id"]}, headers=origin).status_code == 401
        assert c.request("DELETE", BASE, json={"project_id": a.project["id"]}, headers=origin).status_code == 200
        assert c.get(a.base).status_code == 401
        assert c.get(BASE).json()["data"]["selected"] == b.project["id"]
        # Forget never deletes projects or revokes separately held Bearer access.
        assert c.get(a.base, headers=a.headers).status_code == 200


def test_cookie_csrf_and_bad_bearer_never_fallback(migrated):
    with server(*migrated) as c:
        a = API(c)
        assert c.post(BASE + "/remember", headers=a.headers).status_code == 403
        assert remember(c, a).status_code == 200
        same = str(c.base_url).rstrip("/")
        for headers in ({}, {"Origin": "https://other.invalid"}, {"Origin": same + "1"},
                        {"Origin": same, "Sec-Fetch-Site": "same-site"}):
            assert c.patch(a.base, json={"name": "wrong"}, headers=headers).status_code == 403
            assert c.post(BASE + "/export", json={"project_id": a.project["id"]}, headers=headers).status_code == 403
        assert c.patch(a.base, json={"name": "renamed"}, headers={"Origin": same}).status_code == 200
        assert c.get(a.base, headers={"Authorization": "Bearer invalid"}).status_code == 401
        assert c.get(a.base, headers={"Authorization": "Basic invalid"}).status_code == 401
        assert c.get(a.base, headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
        assert c.get(a.base, headers={"Origin": same + "1"}).status_code == 403
        # Existing non-browser Bearer API clients keep working without an Origin.
        assert c.patch(a.base, json={"name": "API client"}, headers=a.headers).status_code == 200


def test_cookie_expiry_tamper_and_instance_binding(migrated):
    env, path = migrated
    with server(env, path) as c:
        a = API(c)
        assert remember(c, a).status_code == 200
        name, encrypted = next(iter(c.cookies.items()))
        crypt = Fernet(Path(str(path) + ".credentials/master.key").read_bytes())
        payload = json.loads(crypt.decrypt(encrypted.encode()))
        for raw in ("invalid", crypt.encrypt_at_time(json.dumps(payload).encode(), int(time.time()) - 604801).decode()):
            c.cookies.clear(); c.cookies.set(name, raw)
            assert c.get(a.base).status_code == 401
            assert c.get(BASE).json()["data"]["expired"]
        payload["origin"] += "1"
        c.cookies.clear();c.cookies.set(name, crypt.encrypt(json.dumps(payload).encode()).decode())
        assert c.get(a.base).status_code == 401
        payload["origin"] = str(c.base_url).rstrip("/")
        payload["purpose"] = "not-project-access"
        c.cookies.clear();c.cookies.set(name, crypt.encrypt(json.dumps(payload).encode()).decode())
        assert c.get(a.base).status_code == 401


def test_revocation_and_archive_protection(migrated):
    env, path = migrated
    with server(env, path) as c:
        a = API(c)
        assert remember(c, a).status_code == 200
        origin = {"Origin": str(c.base_url).rstrip("/")}
        assert c.post(a.base + "/archive", json={}, headers=origin).status_code == 200
        assert c.get(BASE).json()["data"]["projects"][0]["archived"]
        assert c.patch(a.base, json={"name": "not allowed"}, headers=origin).status_code == 409
        with sqlite3.connect(path) as db:
            db.execute("UPDATE projects SET token_hash=? WHERE id=?", (sha256(b'revoked').hexdigest(), a.project['id']))
        assert c.get(a.base).status_code == 401
        assert c.get(BASE).json()["data"]["projects"] == []


def test_remember_capacity_fails_without_dropping_existing_grants(migrated):
    with server(*migrated) as c:
        count = 0
        for _ in range(32):
            r = remember(c, API(c))
            if r.status_code == 409:
                assert "容量" in r.json()["error"]["message"]
                assert "set-cookie" not in r.headers
                break
            assert r.status_code == 200
            count += 1
        else:
            assert False, "must enforce the browser cookie size limit"
        assert len(c.get(BASE).json()["data"]["projects"]) == count
