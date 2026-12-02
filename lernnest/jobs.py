import hashlib
import json
import os
import tempfile
import threading
from collections import defaultdict
from pathlib import Path

import httpx

from .archive import prepare_archive, write_archive
from .material import demo_package
from .schema import LEVELS, MAX_ARCHIVE_BYTES, Package
from .storage import PROVIDER, db

STATUSES = {
    "queued": "In Warteschlange", "running": "Wird verarbeitet",
    "failed": "Fehlgeschlagen", "done": "Entwurf bereit",
}


def provider_scope(email):
    return hashlib.sha256(f"lernnest-parent:{email}".encode()).hexdigest()


def provider_request(method, path, *, timeout=20, **options):
    try:
        response = httpx.request(
            method, os.getenv("PROVIDER_URL", "http://provider:8000/generate").rsplit("/", 1)[0] + path,
            headers={"X-Provider-Token": os.environ.get("PROVIDER_TOKEN", "")},
            timeout=timeout, trust_env=False, **options,
        )
        if response.status_code in {409, 422, 502}:
            detail = response.json().get("detail")
            if isinstance(detail, str):
                raise ValueError(detail)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError:
        raise ValueError("Der KI-Dienst ist gerade nicht erreichbar. Prüfe, ob er läuft.") from None


def demo_result(archive, count):
    with tempfile.TemporaryDirectory() as directory:
        pages = prepare_archive(archive, Path(directory))
    status = [{"id": page["id"], "recognized": bool(page["text"] or page.get("image"))} for page in pages]
    refs = [page["id"] for page in status if page["recognized"]]
    if not refs:
        return None, status
    package = demo_package(refs)
    # Keep the fixed demo pool usable for every allowed quiz length.
    examples = ("im Glas", "im Labor", "im Klassenzimmer", "beim Experiment", "zu Hause",
                "im Becher", "in der Küche")
    for level in LEVELS:
        examples_pool = getattr(package.pools, level)
        pool = examples_pool[:count]
        while len(pool) < count:
            index = len(pool)
            old = examples_pool[index % len(examples_pool)]
            pool.append(old.model_copy(update={"prompt": f"Situation {examples[index // 2 - 1]}: {old.prompt}"}))
        setattr(package.pools, level, pool)
    return package, status


def process(job):
    test_id = job["test_id"]
    count = job["question_count"]
    with tempfile.TemporaryFile() as archive:
        with db() as conn:
            test = conn.execute("SELECT grade,parent FROM tests WHERE id=?", (test_id,)).fetchone()
            if test is None:
                return
            total = conn.execute("SELECT sum(length(data)) FROM files WHERE test_id=?", (test_id,)).fetchone()[0]
            if not total or total > MAX_ARCHIVE_BYTES:
                raise ValueError("Lade Lernunterlagen mit insgesamt höchstens 64 MiB hoch.")
            write_archive(conn, test_id, archive)
        if PROVIDER == "demo":
            package, pages = demo_result(archive, count)
        else:
            result = provider_request(
                "POST", "/generate", timeout=330,
                data=dict(grade=test["grade"], scope=provider_scope(test["parent"]), count=count),
                files={"archive": ("unterlagen.zip", archive, "application/zip")},
            )
            package = Package.model_validate(result["package"]) if result["package"] is not None else None
            pages = result["pages"]
    grouped = defaultdict(list)
    for page in pages:
        document, number = page["id"].split(":S")
        grouped[int(document[1:])].append(dict(number=int(number), recognized=page["recognized"],
                                               error=None if page["recognized"] else "Nicht lesbar oder leer."))
    with db(write=True) as conn:
        for id, entries in grouped.items():
            conn.execute("UPDATE files SET pages=? WHERE id=? AND test_id=?", (json.dumps(entries), id, test_id))
        if package is not None:
            conn.execute("UPDATE tests SET draft=?,draft_quiz_size=? WHERE id=?", (package.model_dump_json(), count, test_id))
            conn.execute("UPDATE jobs SET status='done' WHERE id=?", (job["id"],))
        else:
            conn.execute("UPDATE jobs SET status='failed',error=? WHERE id=?",
                         ("Keine lesbaren Unterlagen gefunden.", job["id"]))


def worker(stop: threading.Event):
    while not stop.is_set():
        with db(write=True) as conn:
            job = conn.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
            if job:
                conn.execute("UPDATE jobs SET status='running' WHERE id=?", (job["id"],))
        if not job:
            stop.wait(0.75)
            continue
        try:
            process(job)
        except Exception as exc:
            message = str(exc) if type(exc) is ValueError else "Verarbeitung fehlgeschlagen. Bitte erneut versuchen."
            with db(write=True) as conn:
                conn.execute("UPDATE jobs SET status='failed', error=? WHERE id=?", (message, job["id"]))
