import json
import os
import pty
import re
import select
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import StringConstraints
from typing import Annotated

Scope = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
CODEX_OPTIONS = ["-c", 'cli_auth_credentials_store="file"', "-c", 'forced_login_method="chatgpt"']
PROVIDER = os.getenv("AI_PROVIDER", "codex")
HOME_KEY = "CLAUDE_CONFIG_DIR" if PROVIDER == "claude" else "CODEX_HOME"
AUTH_DIR = Path(os.getenv(HOME_KEY, "/cli-auth"))
CREDENTIALS = ".credentials.json" if PROVIDER == "claude" else "auth.json"
LOGIN_TIMEOUT = 600
STRIP_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
STATE = {}
LOCK = threading.Lock()


def account_dir(scope):
    return AUTH_DIR / "accounts" / scope


def cli_environment(home, shared=False):
    environment = {key: os.environ[key] for key in ("PATH", "HOME") if key in os.environ}
    environment[HOME_KEY] = str(home)
    if PROVIDER == "claude" and shared and os.getenv("CLAUDE_CODE_OAUTH_TOKEN"):
        environment["CLAUDE_CODE_OAUTH_TOKEN"] = os.environ["CLAUDE_CODE_OAUTH_TOKEN"]
    return environment


def signed_in(environment, cwd="/tmp"):
    cmd = ["claude", "auth", "status"] if PROVIDER == "claude" else ["codex", *CODEX_OPTIONS, "login", "status"]
    try:
        status = subprocess.run(cmd, cwd=cwd, env=environment, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=12, check=True)
        if PROVIDER == "claude":
            method = "oauth_token" if "CLAUDE_CODE_OAUTH_TOKEN" in environment else "claude.ai"
            return json.loads(status.stdout).get("authMethod") == method
        return b"logged in using chatgpt" in (status.stdout + status.stderr).lower()
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def active_environment(scope):
    personal = account_dir(scope)
    if (personal / CREDENTIALS).is_file():
        return cli_environment(personal)
    return cli_environment(AUTH_DIR, shared=True)


def login_url(value):
    parsed = urlsplit(value)
    if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port is not None:
        return False
    if PROVIDER == "codex":
        return parsed.hostname == "auth.openai.com" and parsed.path == "/codex/device"
    return parsed.hostname in {"claude.ai", "platform.claude.com", "console.anthropic.com"} and parsed.path == "/oauth/authorize"


def terminate(process):
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait()


class Login:
    def __init__(self):
        self.status = "waiting"
        self.url = None
        self.code = None
        self.terminal = None
        self.submitted = False

    def snapshot(self):
        return dict(status=self.status, url=self.url, code=self.code,
                    accepts_code=PROVIDER == "claude" and bool(self.url) and not self.submitted)


def run_login(scope, login):
    try:
        base = AUTH_DIR / "accounts"
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="login-", dir=base) as directory:
            home = Path(directory)
            environment = dict(cli_environment(home), BROWSER="/bin/false", TERM="xterm")
            if PROVIDER == "claude":
                (home / "settings.json").write_text('{"forceLoginMethod":"claudeai"}')
                command = ["claude", "auth", "login"]
            else:
                command = ["codex", *CODEX_OPTIONS, "login", "--device-auth"]
            master, slave = pty.openpty()
            process = None
            try:
                process = subprocess.Popen(command, cwd="/tmp", env=environment, stdin=slave, stdout=slave,
                                           stderr=slave, start_new_session=True)
                os.close(slave)
                slave = None
                with LOCK:
                    login.terminal = master
                output = ""
                until = time.monotonic() + LOGIN_TIMEOUT
                while time.monotonic() < until:
                    ready, _, _ = select.select([master], [], [], 0.5)
                    if ready:
                        try:
                            chunk = os.read(master, 8192)
                        except OSError:
                            break
                        if not chunk:
                            break
                        output = (output + chunk.decode("utf-8", "replace"))[-32768:]
                        clean = STRIP_ANSI.sub("", output)
                        with LOCK:
                            if not login.url:
                                for url in re.findall(r"https://[^\s<>\"']+(?=\s)", clean):
                                    if login_url(url):
                                        login.url = url
                                        break
                            if PROVIDER == "codex" and login.url and not login.code:
                                match = re.search(r"\b[A-Z0-9]{4,5}-[A-Z0-9]{4,5}\b", clean)
                                if match:
                                    login.code = match.group()
                    elif process.poll() is not None:
                        break
                if process.wait(timeout=2) or not signed_in(cli_environment(home)):
                    raise RuntimeError("Login failed")
                target = account_dir(scope)
                target.mkdir(mode=0o700, exist_ok=True)
                credentials = home / CREDENTIALS
                credentials.chmod(0o600)
                credentials.replace(target / CREDENTIALS)
            finally:
                if process is not None:
                    terminate(process)
                if slave is not None:
                    os.close(slave)
                with LOCK:
                    login.terminal = None
                    os.close(master)
        status = "connected"
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        status = "failed"
    with LOCK:
        login.status = status
        login.url = login.code = None


def start_login(scope):
    with LOCK:
        existing = STATE.get(scope)
        if existing and existing.status == "waiting":
            return existing.snapshot()
        if sum(item.status == "waiting" for item in STATE.values()) >= 8:
            raise RuntimeError("Es laufen zu viele Anmeldungen. Versuche es gleich noch einmal.")
        login = Login()
        STATE[scope] = login
        threading.Thread(target=run_login, args=(scope, login), daemon=True).start()
        return login.snapshot()


def login_status(scope):
    with LOCK:
        login = STATE.get(scope)
        if login and login.status in {"waiting", "failed"}:
            return login.snapshot()
    environment = active_environment(scope)
    status = "connected" if signed_in(environment) else "disconnected"
    return dict(status=status, shared=environment[HOME_KEY] == str(AUTH_DIR) and status == "connected")


def submit_code(scope, code):
    if PROVIDER != "claude" or not re.fullmatch(r"[A-Za-z0-9._~#:/?=&%+-]{8,2048}", code):
        raise ValueError("Gib den von Claude angezeigten Anmeldecode ein.")
    with LOCK:
        login = STATE.get(scope)
        if not login or not login.snapshot()["accepts_code"] or login.terminal is None:
            raise ValueError("Starte die Claude-Anmeldung erneut.")
        try:
            os.write(login.terminal, (code + "\r").encode())
        except OSError:
            raise ValueError("Starte die Claude-Anmeldung erneut.") from None
        login.submitted = True
