"""Exercise the production authentication path with generated signing keys."""

import os
import re
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

with tempfile.TemporaryDirectory() as data_dir:
    os.environ.update(DEMO_MODE="0", AI_PROVIDER="codex", DATA_DIR=data_dir, ADMIN_EMAIL=" Admin@Example.Test ",
                      ACCESS_ISSUER="https://lernnest-test.cloudflareaccess.com", ACCESS_AUD="test-aud",
                      PUBLIC_ORIGIN="https://lernnest.example", CSRF_SECRET="c" * 32, PROVIDER_TOKEN="p" * 32)
    from lernnest.app import app
    from lernnest.storage import db, initialize

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    initialize()
    with TestClient(app) as client:
        with db(write=True) as conn:
            conn.execute("INSERT INTO accounts VALUES ('parent@example.test', 'Demo', 'parent', NULL)")
        now = int(time.time())
        claims = {"sub": "access-user", "email": "parent@example.test", "iss": os.environ["ACCESS_ISSUER"],
                  "aud": [os.environ["ACCESS_AUD"]], "exp": now + 60, "iat": now}

        def status(changes=None, signing_key=key):
            token = jwt.encode(dict(claims, **(changes or {})), signing_key, algorithm="RS256")
            return client.get("/", headers={"Cf-Access-Jwt-Assertion": token}).status_code

        with patch.object(app.state.jwks, "get_signing_key_from_jwt", return_value=SimpleNamespace(key=key.public_key())):
            assert client.get("/", headers={"Cf-Access-Authenticated-User-Email": claims["email"]}).status_code == 401
            assert status() == 200
            assert status(signing_key=other_key) == 401
            assert status({"iss": "https://falsch.example"}) == 401
            assert status({"aud": ["other"]}) == 401
            assert status({"exp": now - 1}) == 401
            assert status({"nbf": now + 360}) == 401
            assert status({"email": "fremd@example.test"}) == 403
            assert client.post("/demo/mara", data={"csrf": ""}).status_code == 401
            def auth(email):
                token = jwt.encode(dict(claims, email=email), key, algorithm="RS256")
                return {"Cf-Access-Jwt-Assertion": token}

            admin = auth("ADMIN@example.test")
            panel = client.get("/konten", headers=admin)
            assert panel.status_code == 200 and "Admin · Elternkonto" in panel.text
            token = re.search(r'name="csrf" value="([^"]+)"', panel.text)[1]
            parent_data = {"role": "parent", "name": "Alex", "email": "ALEX@example.test", "csrf": token}
            assert client.post("/konten", headers=admin, data=dict(parent_data, csrf="falsch")).status_code == 403
            assert client.post("/konten", headers=admin, data=parent_data, follow_redirects=False).status_code == 303
            assert client.post("/konten", headers=admin, data=parent_data).status_code == 409
            child_data = {"role": "child", "name": "Kim", "email": "kim@example.test", "csrf": token}
            assert client.post("/konten", headers=admin, data=child_data).status_code == 422
            child_data["parent_email"] = "alex@example.test"
            assert client.post("/konten", headers=admin, data=child_data, follow_redirects=False).status_code == 303
            for email in ("alex@example.test", "kim@example.test"):
                assert client.get("/", headers=auth(email)).status_code == 200
                assert client.get("/konten", headers=auth(email)).status_code == 403
                assert client.post("/konten", headers=auth(email), data=parent_data).status_code == 403
            with db() as conn:
                assert conn.execute("SELECT parent FROM accounts WHERE email='kim@example.test'").fetchone()[0] == "alex@example.test"
    print("Access-JWT, Admin-Start, Eltern- und Kinderanlage, CSRF, Doppelanlage und Zugriffsschutz geprüft.")
