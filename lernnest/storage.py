import json
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .material import demo_package

DATA = Path(os.getenv("DATA_DIR", "data"))
DEMO = os.getenv("DEMO_MODE") == "1"
PROVIDER = os.getenv("AI_PROVIDER", "codex")
ADMIN_EMAIL = "mara@example.test" if DEMO else os.getenv("ADMIN_EMAIL", "").strip().lower()

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    email TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL,
    parent TEXT REFERENCES accounts(email)
);
CREATE TABLE IF NOT EXISTS tests (
    id INTEGER PRIMARY KEY AUTOINCREMENT, parent TEXT NOT NULL REFERENCES accounts(email),
    child TEXT NOT NULL REFERENCES accounts(email), title TEXT NOT NULL, subject TEXT NOT NULL,
    exam TEXT NOT NULL, grade TEXT NOT NULL, draft TEXT, published TEXT, draft_quiz_size INTEGER NOT NULL DEFAULT 5
);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT, test_id INTEGER NOT NULL REFERENCES tests(id) ON DELETE CASCADE,
    name TEXT NOT NULL, data BLOB NOT NULL, pages TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, test_id INTEGER NOT NULL REFERENCES tests(id) ON DELETE CASCADE,
    status TEXT NOT NULL, error TEXT, question_count INTEGER NOT NULL DEFAULT 5, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS active_job ON jobs(test_id) WHERE status IN ('queued','running');
CREATE TABLE IF NOT EXISTS attempts (
    id TEXT PRIMARY KEY, test_id INTEGER NOT NULL REFERENCES tests(id) ON DELETE CASCADE,
    child TEXT NOT NULL REFERENCES accounts(email), level TEXT NOT NULL, questions TEXT NOT NULL,
    answers TEXT, score INTEGER, submitted TEXT, title_snapshot TEXT
);
"""


@contextmanager
def db(write=False):
    conn = sqlite3.connect(DATA / "lernnest.sqlite3", timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        if write:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


class AccountExists(ValueError):
    pass


def valid_email(email):
    return len(email) <= 254 and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)


def create_account(conn, role, email, name, parent=None):
    email, name = email.strip().lower(), name.strip()
    parent = (parent or "").strip().lower() or None
    if not valid_email(email) or not 1 <= len(name) <= 100:
        raise ValueError("Gib eine gültige E-Mail-Adresse und einen Namen an.")
    if role not in {"parent", "child"} or (role == "child") != bool(parent):
        raise ValueError("Wähle die Rolle. Ein Kinderkonto braucht genau ein Elternkonto.")
    if parent and not conn.execute("SELECT 1 FROM accounts WHERE email=? AND role='parent'", (parent,)).fetchone():
        raise ValueError("Wähle ein vorhandenes Elternkonto.")
    if conn.execute("SELECT 1 FROM accounts WHERE email=?", (email,)).fetchone():
        raise AccountExists("Diese E-Mail-Adresse ist bereits registriert.")
    conn.execute("INSERT INTO accounts VALUES (?,?,?,?)", (email, name, role, parent))


def bootstrap_admin(conn):
    if not ADMIN_EMAIL:
        return
    if not valid_email(ADMIN_EMAIL):
        raise RuntimeError("ADMIN_MAIL muss eine gültige E-Mail-Adresse sein.")
    account = conn.execute("SELECT role FROM accounts WHERE email=?", (ADMIN_EMAIL,)).fetchone()
    if account is None:
        create_account(conn, "parent", ADMIN_EMAIL, "Admin")
    elif account["role"] != "parent":
        raise RuntimeError("ADMIN_MAIL ist bereits einem Kinderkonto zugeordnet. Verwende eine andere E-Mail-Adresse.")


def initialize():
    DATA.mkdir(parents=True, exist_ok=True)
    with db() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
    with db(write=True) as conn:
        if "title_snapshot" not in {column["name"] for column in conn.execute("PRAGMA table_info(attempts)")}:
            conn.execute("ALTER TABLE attempts ADD COLUMN title_snapshot TEXT")
        if "question_count" not in {column["name"] for column in conn.execute("PRAGMA table_info(jobs)")}:
            conn.execute("ALTER TABLE jobs ADD COLUMN question_count INTEGER NOT NULL DEFAULT 5")
        if "draft_quiz_size" not in {column["name"] for column in conn.execute("PRAGMA table_info(tests)")}:
            conn.execute("ALTER TABLE tests ADD COLUMN draft_quiz_size INTEGER NOT NULL DEFAULT 5")
        conn.execute("UPDATE jobs SET status='queued', error=NULL WHERE status='running'")
        if not DEMO:
            bootstrap_admin(conn)
            return
        added = conn.execute(
            "INSERT OR IGNORE INTO accounts VALUES ('mara@example.test','Mara','parent',NULL)"
        ).rowcount
        conn.executemany("INSERT OR IGNORE INTO accounts VALUES (?, ?, 'child', 'mara@example.test')",
                         [("lina@example.test", "Lina"), ("noah@example.test", "Noah")])
        if added:
            package = demo_package().model_dump_json()
            published = json.dumps(dict(title="Stoffe und Stoffgemische", subject="Chemie", exam="", grade="7",
                                        child="lina@example.test", package=json.loads(package)))
            conn.execute(
                "INSERT INTO tests(parent,child,title,subject,exam,grade,draft,published) VALUES (?,?,?,?,?,?,?,?)",
                ("mara@example.test", "lina@example.test", "Stoffe und Stoffgemische", "Chemie", "", "7", package, published),
            )
