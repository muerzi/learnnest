"""Install pinned official Linux CLI binaries from npm."""

import base64
import hashlib
import platform
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

CODEX_RELEASES = {
    "x86_64": ("x64", "YJq6Wz3PFXV5LZ0OQc3/o+gpM3pLmQ/8n8uM2zF/m0O/8zED+uSPT8Ln1KGRrqR8Q6eon9YdWlhueAunVTZ+eg=="),
    "aarch64": ("arm64", "qLH5VdeTkPlknWgKkU11IlGMyyxKXp9vcj65libT3Zp4P3Kt7gEbK4YDXlDBqWtA09+fGnIUpWERs6BaNo86DA=="),
}
CLAUDE_RELEASES = {
    "x86_64": ("x64", "DX5OhLe/2KSF8RhNE+qHfgksGAT4Cn8r9dpq1PNxNcQIg/6XPoOivqOTm3qjHOp0DDJPA01S9xeqSqvD5rV7ig=="),
    "aarch64": ("arm64", "6ybiw7R7AhNUhPQfP43Y6Q2Mk4FDSY4paqppqr7gt29C4g8N1OQVHlJXtDna55KugMOn0WDlBZ9cmtcx/oMYmw=="),
}
machine = platform.machine()
if machine not in CODEX_RELEASES:
    raise SystemExit(f"Unterstützte Architekturen: x86_64 und arm64. Erhalten: {machine}")
if sys.argv[1:] == ["codex"]:
    architecture, checksum = CODEX_RELEASES[machine]
    url = f"https://registry.npmjs.org/@openai/codex/-/codex-0.172.0-linux-{architecture}.tgz"
    prefix = f"package/vendor/{machine}-unknown-linux-musl"
    wanted = {f"{prefix}/{name}": name for name in ("bin/codex", "codex-resources/bwrap", "codex-path/rg")}
elif sys.argv[1:] == ["claude"]:
    architecture, checksum = CLAUDE_RELEASES[machine]
    package_name = f"claude-code-linux-{architecture}"
    url = f"https://registry.npmjs.org/@anthropic-ai/{package_name}/-/{package_name}-2.1.333.tgz"
    wanted = {"package/claude": "bin/claude"}
else:
    raise SystemExit("CLI auswählen: codex oder claude")

with tempfile.TemporaryFile() as package:
    digest = hashlib.sha512()
    with urllib.request.urlopen(url, timeout=120) as response:
        for chunk in iter(lambda: response.read(1024 * 1024), b""):
            if package.tell() + len(chunk) > 250_000_000:
                raise SystemExit("Das CLI-Paket ist zu groß.")
            package.write(chunk)
            digest.update(chunk)
    if base64.b64encode(digest.digest()).decode() != checksum:
        raise SystemExit("Das CLI-Paket stimmt nicht mit der Prüfsumme überein.")

    package.seek(0)
    with tarfile.open(fileobj=package, mode="r|gz") as archive:
        for member in archive:
            filename = wanted.pop(member.name, None)
            if filename:
                target = Path("/opt/lernnest-cli") / filename
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source, target.open("wb") as executable:
                    shutil.copyfileobj(source, executable)
                target.chmod(0o755)
            if not wanted:
                break
        if wanted:
            raise SystemExit("Im CLI-Paket fehlen benötigte Dateien.")
