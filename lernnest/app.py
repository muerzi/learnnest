import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import tempfile
from collections import Counter
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from random import SystemRandom
from urllib.parse import quote
from zoneinfo import ZoneInfo

import jwt
from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.datastructures import UploadFile

from .archive import write_archive
from .jobs import STATUSES, provider_request, provider_scope, worker
from .material import EXTENSIONS
from .schema import DEFAULT_QUESTIONS, LEVELS, MAX_ARCHIVE_BYTES, MAX_GENERATED_QUESTIONS, Package
from .storage import ADMIN_EMAIL, DEMO, PROVIDER, AccountExists, create_account, db, initialize

ROOT = Path(__file__).parent
ISSUER = os.getenv("ACCESS_ISSUER", "").rstrip("/")
AUDIENCE = os.getenv("ACCESS_AUD", "")
CSRF_SECRET = os.getenv("CSRF_SECRET", "").encode() or secrets.token_bytes(32)
ORIGIN = os.getenv("PUBLIC_ORIGIN", "").rstrip("/")
RNG = SystemRandom()
MAX_FILE = 16 * 1024 * 1024
MAX_FILES = 12
FILE_TYPES = {
    ".pdf": "PDF", ".docx": "Word", ".txt": "Text", ".jpg": "Foto",
    ".jpeg": "Foto", ".png": "Bild", ".heic": "Foto",
}
DEMO_USERS = {
    "mara": "mara@example.test", "lina": "lina@example.test", "noah": "noah@example.test",
}


@asynccontextmanager
async def lifespan(app):
    if PROVIDER not in {"demo", "codex", "claude"}:
        raise RuntimeError("AI_PROVIDER muss demo, codex oder claude sein.")
    if not DEMO:
        if not re.fullmatch(r"https://[a-z0-9-]+\.cloudflareaccess\.com", ISSUER) or not AUDIENCE:
            raise RuntimeError("CLOUDFLARE_TEAM_URL und CLOUDFLARE_APP_CODE in .env ergänzen.")
        if len(CSRF_SECRET) < 32 or not os.getenv("CSRF_SECRET") or not ORIGIN.startswith("https://"):
            raise RuntimeError("LERNSEITE_URL und FORMULAR_SCHLUESSEL in .env prüfen.")
        if PROVIDER == "demo" or len(os.getenv("PROVIDER_TOKEN", "")) < 32:
            raise RuntimeError("KI_ANBIETER und KI_VERBINDUNGS_SCHLUESSEL in .env prüfen.")
        app.state.jwks = jwt.PyJWKClient(ISSUER + "/cdn-cgi/access/certs", timeout=5)
    initialize()
    stop = threading.Event()
    thread = threading.Thread(target=worker, args=(stop,), daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=2)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
templates = Jinja2Templates(directory=ROOT / "templates")
templates.env.globals.update(levels=LEVELS, statuses=STATUSES, file_types=FILE_TYPES)


def format_date(value):
    return date.fromisoformat(value).strftime("%d.%m.%Y") if value else ""


def format_time(value):
    if not value:
        return ""
    timestamp = datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
    return timestamp.astimezone(ZoneInfo("Europe/Vienna")).strftime("%d.%m.%Y · %H:%M")


templates.env.filters.update(date=format_date, time=format_time)


@app.middleware("http")
async def headers(request, call_next):
    if request.method == "POST":
        size = request.headers.get("content-length", "")
        if not size.isdecimal() or len(size) > 10 or int(size) > MAX_FILE * MAX_FILES + 2_000_000:
            return Response("Ungültige oder zu große Anfrage.", status_code=413)
        origin = request.headers.get("origin")
        allowed = ORIGIN or f"{request.url.scheme}://{request.headers.get('host')}"
        if origin and origin != allowed:
            return Response("Diese Anfrage kommt von einer fremden Seite.", status_code=403)
    response = await call_next(request)
    response.headers.update({
        "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "same-origin",
    })
    if not request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def account(request):
    if DEMO:
        email = DEMO_USERS.get(request.cookies.get("lernnest_demo", "mara"))
    else:
        token = request.headers.get("Cf-Access-Jwt-Assertion", "")
        if not token or len(token) > 8192:
            raise HTTPException(401, "Cloudflare-Access-Anmeldung erforderlich.")
        try:
            jwks = request.app.state.jwks
            claims = jwt.decode(token, jwks.get_signing_key_from_jwt(token).key,
                                algorithms=["RS256"], issuer=ISSUER, audience=AUDIENCE,
                                options={"require": ["iss", "aud", "exp", "iat", "sub", "email"]})
            email = claims["email"].strip().lower()
        except (jwt.PyJWTError, ValueError, AttributeError):
            raise HTTPException(401, "Die Access-Anmeldung ist ungültig oder abgelaufen.") from None
    with db() as conn:
        user = conn.execute("SELECT * FROM accounts WHERE email=?", (email,)).fetchone()
    if not user:
        raise HTTPException(403, "Dieses Konto wurde in Lernnest noch nicht eingerichtet.")
    return user


def current(request: Request):
    user = account(request)
    request.state.user = user
    return user


def is_admin(user):
    return bool(user and user["role"] == "parent" and user["email"] == ADMIN_EMAIL)


def csrf_token(user):
    return hmac.new(CSRF_SECRET, user["email"].encode(), hashlib.sha256).hexdigest()


def csrf(user, token):
    if not hmac.compare_digest(csrf_token(user), str(token or "")):
        raise HTTPException(403, "Das Formular ist abgelaufen. Lade die Seite neu.")


def render(request, template, title, status_code=200, **context):
    user = getattr(request.state, "user", None)
    return templates.TemplateResponse(request, template + ".html", dict(
        title=title, user=user, admin=is_admin(user), demo=DEMO, csrf=csrf_token(user) if user else "",
        provider_name={"demo": "Lernnest Demo", "codex": "OpenAI über Codex CLI", "claude": "Anthropic über Claude Code"}[PROVIDER], **context,
    ), status_code=status_code)


@app.exception_handler(HTTPException)
async def error_page(request, exc):
    return render(request, "error", "Das hat nicht geklappt", status_code=exc.status_code, detail=exc.detail)


def redirect(path):
    return RedirectResponse(path, status_code=303)


def require_admin(user=Depends(current)):
    if not is_admin(user):
        raise HTTPException(403, "Die Kontenverwaltung ist nur für den Admin verfügbar.")
    return user


def accounts_view(request, values=None, error=None, status_code=200):
    with db() as conn:
        accounts = conn.execute("""
            SELECT a.*, p.name AS parent_name FROM accounts a
            LEFT JOIN accounts p ON p.email=a.parent
            ORDER BY a.role DESC, a.name COLLATE NOCASE, a.email
        """).fetchall()
    return render(request, "accounts", "Konten verwalten", status_code=status_code,
                  accounts=accounts, parents=[row for row in accounts if row["role"] == "parent"],
                  admin_email=ADMIN_EMAIL, values=values or {}, error=error,
                  created=request.query_params.get("created") == "1")


@app.get("/konten")
def list_accounts(request: Request, user=Depends(require_admin)):
    return accounts_view(request)


@app.post("/konten")
def add_account(request: Request, role: str = Form(), email: str = Form(), name: str = Form(),
                parent_email: str = Form(""), token: str = Form(alias="csrf"), user=Depends(require_admin)):
    csrf(user, token)
    values = dict(role=role, email=email, name=name, parent_email=parent_email)
    try:
        with db(write=True) as conn:
            create_account(conn, role, email, name, parent_email)
    except AccountExists as exc:
        return accounts_view(request, values, str(exc), 409)
    except ValueError as exc:
        return accounts_view(request, values, str(exc), 422)
    return redirect("/konten?created=1")


def parent(user):
    if user["role"] != "parent":
        raise HTTPException(404, "Diese Seite ist nicht verfügbar.")


def owned(conn, id, user):
    parent(user)
    row = conn.execute("SELECT * FROM tests WHERE id=? AND parent=?", (id, user["email"])).fetchone()
    if row is None:
        raise HTTPException(404, "Lernpaket nicht gefunden.")
    return row


def ai_login_view(request, user, error=None):
    if DEMO or error:
        return render(request, "ai_login", "KI-Anmeldung", login={}, error=error)
    try:
        status = provider_request("GET", f"/login/{provider_scope(user['email'])}")
    except ValueError as exc:
        return render(request, "ai_login", "KI-Anmeldung", login={}, error=str(exc), status_code=503)
    return render(request, "ai_login", "KI-Anmeldung", login=status, error=None)


@app.get("/ki-anmeldung")
def ai_login(request: Request, user=Depends(current)):
    parent(user)
    return ai_login_view(request, user)


@app.post("/ki-anmeldung")
def ai_login_start(request: Request, token: str = Form(alias="csrf"), user=Depends(current)):
    parent(user)
    csrf(user, token)
    if not DEMO:
        try:
            provider_request("POST", f"/login/{provider_scope(user['email'])}")
        except ValueError as exc:
            return ai_login_view(request, user, str(exc))
    return redirect("/ki-anmeldung")


@app.post("/ki-anmeldung/code")
def ai_login_code(request: Request, code: str = Form(max_length=2048), token: str = Form(alias="csrf"), user=Depends(current)):
    parent(user)
    csrf(user, token)
    if not DEMO:
        try:
            provider_request("POST", f"/login/{provider_scope(user['email'])}/code", json={"code": code.strip()})
        except ValueError as exc:
            return ai_login_view(request, user, str(exc))
    return redirect("/ki-anmeldung")


def snapshot(test):
    result = {key: test[key] for key in ("title", "subject", "child", "exam", "grade")}
    result["package"] = json.loads(test["draft"])
    if test["draft_quiz_size"] != DEFAULT_QUESTIONS:
        result["quiz_size"] = test["draft_quiz_size"]
    return result


def unpublished_changes(test):
    return bool(test["published"] and test["draft"] and snapshot(test) != json.loads(test["published"]))


def published(row, user):
    if not row or user["role"] != "child" or not row["published"]:
        return None
    snapshot = json.loads(row["published"])
    return snapshot if snapshot["child"] == user["email"] else None


def for_child(conn, id, user):
    snapshot = published(conn.execute("SELECT * FROM tests WHERE id=?", (id,)).fetchone(), user)
    if snapshot is None:
        raise HTTPException(404, "Lernpaket nicht gefunden.")
    return snapshot


def children(conn, user):
    return conn.execute("SELECT * FROM accounts WHERE parent=? AND role='child' ORDER BY name",
                        (user["email"],)).fetchall()


def idle(conn, id):
    if conn.execute("SELECT 1 FROM jobs WHERE test_id=? AND status IN ('queued','running')", (id,)).fetchone():
        raise HTTPException(409, "Warte, bis die Verarbeitung abgeschlossen ist.")


def clean_fields(title, subject, child, exam, grade, conn, user):
    title, subject, grade = (value.strip() for value in (title, subject, grade))
    if not 1 <= len(title) <= 120 or not 1 <= len(subject) <= 80 or len(grade) > 30:
        raise HTTPException(422, "Bitte prüfe Titel, Fach und Schulstufe.")
    if child not in {row["email"] for row in children(conn, user)}:
        raise HTTPException(422, "Bitte wähle ein zugeordnetes Kind.")
    if exam:
        try:
            exam = date.fromisoformat(exam).isoformat()
        except ValueError:
            raise HTTPException(422, "Bitte gib einen gültigen Prüfungstermin an.") from None
    return title, subject, child, exam, grade


@app.get("/healthz")
def health():
    return {"ok": True}


@app.post("/demo/{name}")
def switch_demo(name: str, token: str = Form(alias="csrf"), user=Depends(current)):
    if not DEMO or name not in DEMO_USERS:
        raise HTTPException(404)
    csrf(user, token)
    response = redirect("/")
    response.set_cookie("lernnest_demo", name, httponly=True, samesite="lax")
    return response


@app.get("/")
def home(request: Request, user=Depends(current)):
    with db() as conn:
        if user["role"] == "parent":
            rows = conn.execute("""
                SELECT t.*, a.name AS child_name,
                    (SELECT status FROM jobs WHERE test_id=t.id ORDER BY id DESC LIMIT 1) AS job_status,
                    (SELECT count(*) FROM files WHERE test_id=t.id) AS file_count,
                    (SELECT count(*) FROM attempts WHERE test_id=t.id AND submitted IS NOT NULL) AS attempt_count
                FROM tests t JOIN accounts a ON t.child=a.email WHERE t.parent=? ORDER BY t.id DESC
            """, (user["email"],)).fetchall()
            items = [dict(row, unpublished_changes=unpublished_changes(row)) for row in rows]
            return render(request, "home", "Lernpakete", rows=items, children=children(conn, user))
        rows = conn.execute("SELECT id,published FROM tests WHERE published IS NOT NULL ORDER BY id DESC").fetchall()
        tests = [dict(snapshot, id=row["id"]) for row in rows if (snapshot := published(row, user))]
        return render(request, "child", "Meine Lernpakete", rows=tests)


@app.get("/tests/new")
def new(request: Request, user=Depends(current)):
    parent(user)
    with db() as conn:
        return render(request, "new", "Lernpaket erstellen", children=children(conn, user), test={})


@app.post("/tests/new")
def create(title: str = Form(), subject: str = Form(), child: str = Form(), exam: str = Form(""),
           grade: str = Form(""), token: str = Form(alias="csrf"), user=Depends(current)):
    parent(user)
    csrf(user, token)
    with db(write=True) as conn:
        fields = clean_fields(title, subject, child, exam, grade, conn, user)
        id = conn.execute("INSERT INTO tests(title,subject,child,exam,grade,parent) VALUES (?,?,?,?,?,?)",
                          (*fields, user["email"])).lastrowid
    return redirect(f"/tests/{id}/edit")


@app.get("/tests/{id}/edit")
def edit(request: Request, id: int, user=Depends(current)):
    with db() as conn:
        test = owned(conn, id, user)
        files = [dict(row, result=json.loads(row["pages"]) if row["pages"] else None) for row in
                 conn.execute("SELECT id,name,pages FROM files WHERE test_id=? ORDER BY id", (id,))]
        job = conn.execute("SELECT * FROM jobs WHERE test_id=? ORDER BY id DESC LIMIT 1", (id,)).fetchone()
        return render(request, "edit", test["title"], test=test, children=children(conn, user), files=files,
                      job=job, package=json.loads(test["draft"]) if test["draft"] else None,
                      unpublished_changes=unpublished_changes(test),
                      default_questions=job["question_count"] if job else DEFAULT_QUESTIONS,
                      max_questions=MAX_GENERATED_QUESTIONS, busy=bool(job and job["status"] in {"queued", "running"}))


@app.post("/tests/{id}/edit")
def update(id: int, title: str = Form(), subject: str = Form(), child: str = Form(),
           exam: str = Form(""), grade: str = Form(""), token: str = Form(alias="csrf"), user=Depends(current)):
    csrf(user, token)
    with db(write=True) as conn:
        owned(conn, id, user)
        idle(conn, id)
        fields = clean_fields(title, subject, child, exam, grade, conn, user)
        conn.execute("UPDATE tests SET title=?,subject=?,child=?,exam=?,grade=? WHERE id=?", (*fields, id))
    return redirect(f"/tests/{id}/edit")


@app.post("/tests/{id}/files")
async def upload(request: Request, id: int, user=Depends(current)):
    with db() as conn:
        owned(conn, id, user)
    async with request.form(max_files=MAX_FILES, max_fields=2) as form:
        csrf(user, form.get("csrf"))
        uploads = []
        for file in form.getlist("files"):
            if not isinstance(file, UploadFile) or not file.filename:
                continue
            name = Path(file.filename.replace("\\", "/")).name
            if len(name) > 200 or Path(name).suffix.lower() not in EXTENSIONS:
                raise HTTPException(422, "Erlaubt sind PDF, JPEG, PNG, HEIC, DOCX und TXT.")
            content = await file.read(MAX_FILE + 1)
            if not 0 < len(content) <= MAX_FILE:
                raise HTTPException(422, "Dateien müssen zwischen 1 Byte und 16 MiB groß sein.")
            uploads.append((id, name, content))
        if not uploads:
            raise HTTPException(422, "Bitte wähle mindestens eine Datei.")
    with db(write=True) as conn:
        owned(conn, id, user)
        idle(conn, id)
        count = conn.execute("SELECT count(*) FROM files WHERE test_id=?", (id,)).fetchone()[0]
        if count + len(uploads) > MAX_FILES:
            raise HTTPException(422, "Pro Lernpaket sind höchstens zwölf Dateien möglich.")
        conn.executemany("INSERT INTO files(test_id,name,data) VALUES (?,?,?)", uploads)
    return redirect(f"/tests/{id}/edit#unterlagen")


@app.get("/tests/{id}/unterlagen.zip")
def download_archive(id: int, user=Depends(current)):
    with db() as conn:
        owned(conn, id, user)
        if not conn.execute("SELECT 1 FROM files WHERE test_id=?", (id,)).fetchone():
            raise HTTPException(404, "Keine Unterlagen vorhanden.")

    def content():
        with tempfile.TemporaryFile() as archive:
            with db() as conn:
                write_archive(conn, id, archive)
            yield from iter(lambda: archive.read(1024 * 1024), b"")

    return StreamingResponse(content(), media_type="application/zip",
                             headers={"Content-Disposition": 'attachment; filename="lernnest-unterlagen.zip"'})


@app.get("/tests/{id}/files/{file_id}")
def download(id: int, file_id: int, user=Depends(current)):
    with db() as conn:
        owned(conn, id, user)
        row = conn.execute("SELECT name,data FROM files WHERE id=? AND test_id=?", (file_id, id)).fetchone()
    if row is None:
        raise HTTPException(404, "Datei nicht gefunden.")
    return Response(row["data"], media_type="application/octet-stream",
                    headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(row["name"])})


@app.post("/tests/{id}/files/{file_id}/delete")
def remove_file(id: int, file_id: int, token: str = Form(alias="csrf"), user=Depends(current)):
    csrf(user, token)
    with db(write=True) as conn:
        owned(conn, id, user)
        idle(conn, id)
        conn.execute("DELETE FROM files WHERE id=? AND test_id=?", (file_id, id))
    return redirect(f"/tests/{id}/edit#unterlagen")


@app.post("/tests/{id}/generate")
def queue(id: int, token: str = Form(alias="csrf"),
          question_count: int = Form(DEFAULT_QUESTIONS, ge=1, le=MAX_GENERATED_QUESTIONS), user=Depends(current)):
    csrf(user, token)
    with db(write=True) as conn:
        owned(conn, id, user)
        idle(conn, id)
        total = conn.execute("SELECT sum(length(data)) FROM files WHERE test_id=?", (id,)).fetchone()[0]
        if not total:
            raise HTTPException(422, "Lade zuerst Unterlagen hoch.")
        if total > MAX_ARCHIVE_BYTES:
            raise HTTPException(422, "Die Unterlagen dürfen für die KI insgesamt höchstens 64 MiB umfassen.")
        conn.execute("INSERT INTO jobs(test_id,status,question_count) VALUES (?, 'queued', ?)", (id, question_count))
    return redirect(f"/tests/{id}/edit#generierung")


@app.get("/tests/{id}/jobs/{job_id}")
def job_status(id: int, job_id: int, user=Depends(current)):
    with db() as conn:
        owned(conn, id, user)
        row = conn.execute("SELECT status,error FROM jobs WHERE id=? AND test_id=?", (job_id, id)).fetchone()
    if not row:
        raise HTTPException(404)
    return dict(row)


@app.post("/tests/{id}/draft")
def save_draft(id: int, draft: str = Form(), token: str = Form(alias="csrf"), user=Depends(current)):
    csrf(user, token)
    with db(write=True) as conn:
        test = owned(conn, id, user)
        idle(conn, id)
        if not test["draft"]:
            raise HTTPException(409, "Erstelle zuerst einen Entwurf.")
        try:
            package = Package.model_validate_json(draft)
        except ValueError:
            raise HTTPException(422, "Bitte prüfe alle Felder, Quellen und richtigen Antworten.") from None
        original = Package.model_validate_json(test["draft"])
        if {s for t in package.topics for s in t.sources} != {s for t in original.topics for s in t.sources}:
            raise HTTPException(422, "Der Entwurf muss alle ursprünglichen Quellseiten abdecken.")
        allowed_sources = {source for topic in package.topics for source in topic.sources}
        if any(source not in allowed_sources
               for level in LEVELS for q in getattr(package.pools, level) for source in q.sources):
            raise HTTPException(422, "Eine Frage verweist auf eine unbekannte Seite.")
        conn.execute("UPDATE tests SET draft=? WHERE id=?", (package.model_dump_json(), id))
    return redirect(f"/tests/{id}/edit#entwurf")


@app.post("/tests/{id}/publish")
def publish(id: int, token: str = Form(alias="csrf"), user=Depends(current)):
    csrf(user, token)
    with db(write=True) as conn:
        test = owned(conn, id, user)
        idle(conn, id)
        if not test["draft"]:
            raise HTTPException(422, "Es gibt noch keinen gültigen Entwurf.")
        version = snapshot(test)
        files = conn.execute("SELECT id,pages FROM files WHERE test_id=?", (id,)).fetchall()
        previously_generated = conn.execute(
            "SELECT 1 FROM jobs WHERE test_id=? AND status='done'", (id,)
        ).fetchone()
        if files or previously_generated:
            if any(not file["pages"] for file in files):
                raise HTTPException(409, "Generiere den Entwurf erneut, um die neuen Unterlagen einzubeziehen.")
            sources = {f'D{file["id"]}:S{page["number"]}' for file in files
                       for page in json.loads(file["pages"]) if page.get("recognized", bool(page.get("text")))}
            if sources != {source for topic in version["package"]["topics"] for source in topic["sources"]}:
                raise HTTPException(409, "Generiere einen Entwurf für die aktuell vorhandenen Unterlagen.")
        conn.execute("UPDATE tests SET published=? WHERE id=?", (json.dumps(version), id))
    return redirect(f"/tests/{id}/edit")


@app.post("/tests/{id}/delete")
def delete(id: int, token: str = Form(alias="csrf"), user=Depends(current)):
    csrf(user, token)
    with db(write=True) as conn:
        owned(conn, id, user)
        idle(conn, id)
        conn.execute("DELETE FROM tests WHERE id=?", (id,))
    return redirect("/")


@app.get("/lernen/{id}")
def learn(request: Request, id: int, user=Depends(current)):
    with db() as conn:
        test = for_child(conn, id, user)
    return render(request, "learn", test["title"], test=test, id=id)


@app.get("/lernen/{id}/quiz")
def quiz(request: Request, id: int, user=Depends(current)):
    with db() as conn:
        test = for_child(conn, id, user)
        history = conn.execute("""
            SELECT id,level,score,submitted,json_array_length(questions) AS total FROM attempts
            WHERE child=? AND test_id=? AND submitted IS NOT NULL ORDER BY submitted DESC,rowid DESC
        """, (user["email"], id)).fetchall()
    return render(request, "quiz", "Quiz auswählen", test=test, id=id, history=history)


@app.post("/lernen/{id}/quiz")
def start(id: int, level: str = Form(), token: str = Form(alias="csrf"), user=Depends(current)):
    csrf(user, token)
    if level not in LEVELS:
        raise HTTPException(422, "Wähle eine Schwierigkeitsstufe.")
    with db(write=True) as conn:
        test = for_child(conn, id, user)
        pool = test["package"]["pools"][level]
        questions = RNG.sample(pool, min(test.get("quiz_size", DEFAULT_QUESTIONS), len(pool)))
        for question in questions:
            correct = question["options"][question["correct"]]
            RNG.shuffle(question["options"])
            question["correct"] = question["options"].index(correct)
        attempt = secrets.token_urlsafe(24)
        conn.execute("INSERT INTO attempts(id,test_id,child,level,questions,title_snapshot) VALUES (?,?,?,?,?,?)",
                     (attempt, id, user["email"], level, json.dumps(questions), test["title"]))
    return redirect(f"/versuche/{attempt}")


def attempt_row(conn, key, user):
    row = conn.execute("""
        SELECT a.*, coalesce(a.title_snapshot, t.title) AS title, t.parent FROM attempts a JOIN tests t ON a.test_id=t.id WHERE a.id=?
    """, (key,)).fetchone()
    if row and ((user["role"] == "child" and row["child"] == user["email"]) or
                (user["role"] == "parent" and row["parent"] == user["email"] and row["submitted"])):
        return row
    raise HTTPException(404, "Versuch nicht gefunden.")


@app.get("/versuche/{key}")
def attempt(request: Request, key: str, user=Depends(current)):
    with db() as conn:
        row = attempt_row(conn, key, user)
    questions = json.loads(row["questions"])
    if row["submitted"]:
        return render(request, "result", "Quiz-Ergebnis", attempt=row,
                      answers=json.loads(row["answers"]), questions=questions)
    safe_questions = [{name: question[name] for name in ("prompt", "options")} for question in questions]
    return render(request, "play", "Quiz", attempt=row, questions=safe_questions)


@app.post("/versuche/{key}")
async def submit(request: Request, key: str, user=Depends(current)):
    async with request.form(max_files=0, max_fields=MAX_GENERATED_QUESTIONS + 1) as form:
        csrf(user, form.get("csrf"))
        if user["role"] != "child":
            raise HTTPException(404)
        with db(write=True) as conn:
            row = attempt_row(conn, key, user)
            if not row["submitted"]:
                questions = json.loads(row["questions"])
                answers = []
                for index, question in enumerate(questions):
                    value = form.get(f"q{index}", "")
                    if value not in {str(n) for n in range(len(question["options"]))}:
                        raise HTTPException(422, "Bitte beantworte jede Frage.")
                    answers.append(int(value))
                score = sum(answer == q["correct"] for answer, q in zip(answers, questions))
                conn.execute("UPDATE attempts SET answers=?,score=?,submitted=CURRENT_TIMESTAMP WHERE id=?",
                             (json.dumps(answers), score, key))
    return redirect(f"/versuche/{key}")


@app.get("/tests/{id}/results")
def results(request: Request, id: int, user=Depends(current)):
    with db() as conn:
        test = owned(conn, id, user)
        rows = conn.execute("""
            SELECT a.*, accounts.name AS child_name FROM attempts a JOIN accounts ON a.child=accounts.email
            WHERE test_id=? AND submitted IS NOT NULL ORDER BY submitted DESC,a.rowid DESC
        """, (id,)).fetchall()
    attempts = [dict(row, total=len(json.loads(row["questions"]))) for row in rows]
    metrics = {}
    mistakes = Counter()
    for level in LEVELS:
        matches = [row for row in attempts if row["level"] == level]
        metrics[level] = dict(count=len(matches), last=matches[0] if matches else None,
                              best=max(matches, key=lambda a: a["score"] / a["total"], default=None))
    for row in rows:
        for answer, question in zip(json.loads(row["answers"]), json.loads(row["questions"])):
            if answer != question["correct"]:
                mistakes[question["topic"]] += 1
    repeated = [(topic, count) for topic, count in mistakes.most_common() if count >= 2]
    return render(request, "results", "Ergebnisse", test=test, attempts=attempts, metrics=metrics, repeated=repeated)
