"""Offline contract checks for both provider CLIs and account-scoped login."""

import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

from lernnest import provider, provider_login
from lernnest.material import demo_package

CODEX_URL = "https://auth.openai.com/codex/device"
CLAUDE_URL = "https://claude.ai/oauth/authorize?state=demo"
OWNER = "a" * 64
OTHER_OWNER = "b" * 64

FAKE_CLI = r'''
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
codex = Path(sys.argv[0]).name == "codex"
home = Path(os.environ["CODEX_HOME" if codex else "CLAUDE_CONFIG_DIR"])
auth = home / ("auth.json" if codex else ".credentials.json")
if "status" in args:
    if auth.is_file():
        print("Logged in using ChatGPT" if codex else '{"authMethod":"claude.ai"}')
        sys.exit(0)
    sys.exit(1)
if "login" in args:
    if codex:
        print("https://auth.openai.com/codex/device", "ABCD-EFGH", flush=True, sep="\n")
        import time
        time.sleep(0.5)
    else:
        print("https://claude.ai/oauth/authorize?state=demo", flush=True)
        assert input().strip() == "test-once-code"
    auth.write_text("{}")
    sys.exit(0)
prompt = sys.stdin.read()
if codex:
    assert "exec" in args and "--image" in args
    assert Path(args[args.index("--image") + 1]).is_file()
    assert "Bilder" in prompt
else:
    assert "-p" in args and "--tools" in args
    message = json.loads(prompt)["message"]["content"]
    assert message[1]["type"] == "image" and message[1]["source"]["data"]
    assert "Bilder" in message[0]["text"]
result = Path(__file__).with_name("result.json").read_text()
if codex:
    Path(args[args.index("--output-last-message") + 1]).write_text(result)
else:
    print(json.dumps({"type": "result", "subtype": "success", "result": result}))
'''


def wait(scope, condition):
    until = time.monotonic() + 6
    while time.monotonic() < until:
        status = provider_login.login_status(scope)
        if condition(status):
            return status
        time.sleep(0.04)
    raise AssertionError(status)


def make_zip():
    picture = io.BytesIO()
    Image.new("RGB", (20, 30), "white").save(picture, "PNG")
    archive = io.BytesIO()
    with ZipFile(archive, "w") as package:
        package.writestr("1/Foto.png", picture.getvalue())
        package.writestr("2/Defekt.png", b"defekt")
    archive.seek(0)
    return archive


def check(label):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        home = root / "auth"
        home.mkdir()
        executable = root / label
        executable.write_text(f"#!{sys.executable}\n" + FAKE_CLI)
        executable.chmod(0o700)
        key = "CODEX_HOME" if label == "codex" else "CLAUDE_CONFIG_DIR"
        filename = "auth.json" if label == "codex" else ".credentials.json"
        package = demo_package().model_dump()
        (root / "result.json").write_text(json.dumps({"package": package, "unreadable": []}))
        with patch.dict(os.environ, {"PATH": f"{root}:{os.environ['PATH']}", "CLAUDE_CODE_OAUTH_TOKEN": ""}), \
             patch.multiple(provider_login, PROVIDER=label, HOME_KEY=key, AUTH_DIR=home,
                            CREDENTIALS=filename, STATE={}), patch.object(provider, "PROVIDER", label):
            assert provider_login.login_status(OWNER)["status"] == "disconnected"
            provider_login.start_login(OWNER)
            if label == "claude":
                pending = wait(OWNER, lambda status: status.get("accepts_code"))
                assert pending["url"] == CLAUDE_URL
                try:
                    provider_login.submit_code(OTHER_OWNER, "test-once-code")
                except ValueError:
                    pass
                else:
                    raise AssertionError("Another user's code was accepted")
                provider_login.submit_code(OWNER, "test-once-code")
            else:
                pending = wait(OWNER, lambda status: status.get("code"))
                assert pending["url"] == CODEX_URL and pending["code"] == "ABCD-EFGH"
            assert wait(OWNER, lambda status: status["status"] == "connected")["shared"] is False
            assert provider_login.login_status(OTHER_OWNER)["status"] == "disconnected"
            assert (home / "accounts" / OWNER / filename).stat().st_mode & 0o777 == 0o600
            result = provider.generate(make_zip(), OWNER, "7", 2)
            assert result["pages"] == [{"id": "D1:S1", "recognized": True}, {"id": "D2:S1", "recognized": False}]
            try:
                provider.generate(make_zip(), OWNER, "7", 3)
            except RuntimeError as exc:
                assert "Fragenanzahl" in str(exc)
            else:
                raise AssertionError("Wrong question count was accepted")


if __name__ == "__main__":
    for name in ("codex", "claude"):
        check(name)
    print("Codex und Claude: Anmeldeablauf, Kontotrennung, ZIP-Bilder und Fragenvalidierung geprüft.")
