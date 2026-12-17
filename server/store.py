from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
import time
import uuid
import zipfile
from io import BytesIO
from pathlib import PurePosixPath
from typing import Iterable

DATA_DIR = os.environ.get("DATA_DIR", "./data")
DB_PATH = os.path.join(DATA_DIR, "devcrew.sqlite3")
MAX_FILES = int(os.environ.get("MAX_PROJECT_FILES", "40"))
MAX_FILE_BYTES = int(os.environ.get("MAX_FILE_BYTES", "200000"))
MAX_PROJECT_BYTES = int(os.environ.get("MAX_PROJECT_BYTES", "2000000"))
MAX_BUILDS_PER_DAY = int(os.environ.get("MAX_BUILDS_PER_DAY", "5"))
MAX_PROJECTS_PER_USER = int(os.environ.get("MAX_PROJECTS_PER_USER", "50"))
BLOCKED_NAMES = {".env", ".env.local", ".env.production", "id_rsa", "id_ed25519"}
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def init_db() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    with connect() as db:
        db.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, name TEXT NOT NULL,
                brief TEXT NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS project_owner ON projects(user_id, updated_at DESC);
            CREATE TABLE IF NOT EXISTS files (
                project_id TEXT NOT NULL, user_id TEXT NOT NULL, path TEXT NOT NULL,
                content TEXT NOT NULL, updated_at REAL NOT NULL,
                PRIMARY KEY (project_id, path)
            );
            CREATE INDEX IF NOT EXISTS files_owner ON files(user_id, project_id);
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, project_id TEXT NOT NULL,
                status TEXT NOT NULL, stage TEXT NOT NULL, result TEXT NOT NULL DEFAULT '',
                error TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL, updated_at REAL NOT NULL,
                input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS runs_owner ON runs(user_id, created_at DESC);
            CREATE TABLE IF NOT EXISTS downloads (
                token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, project_id TEXT NOT NULL,
                expires_at REAL NOT NULL
            );
            """
        )
        db.execute(
            "UPDATE runs SET status='interrupted', stage='server restarted', updated_at=? "
            "WHERE status IN ('queued','running')",
            (time.time(),),
        )


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(DB_PATH, timeout=20)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def owner_id(subject: str) -> str:
    return hashlib.sha256(subject.encode("utf-8")).hexdigest()


def safe_path(path: str) -> str:
    if not isinstance(path, str) or not path or len(path) > 240:
        raise ValueError("Each file needs a non-empty path under 240 characters.")
    normalized = path.replace("\\", "/")
    if any(ord(char) < 32 for char in normalized):
        raise ValueError(f"Control characters are not allowed in paths: {path!r}")
    parsed = PurePosixPath(normalized)
    if parsed.is_absolute() or any(part in {"", ".", ".."} or ":" in part for part in parsed.parts):
        raise ValueError(f"Unsafe relative file path: {path}")
    if any(part.endswith((".", " ")) for part in parsed.parts):
        raise ValueError(f"Windows-incompatible path: {path}")
    if any(part.lower() in {".git", ".ssh", ".aws"} for part in parsed.parts):
        raise ValueError(f"Protected path: {path}")
    if any(part.rstrip(" .").split(".", 1)[0].upper() in WINDOWS_RESERVED for part in parsed.parts):
        raise ValueError(f"Reserved filename: {path}")
    if parsed.name.lower() in BLOCKED_NAMES or parsed.name.lower().endswith((".pem", ".p12", ".pfx", ".key", ".p8", ".crt", ".cer")):
        raise ValueError(f"Secret-bearing files cannot be stored: {path}")
    return str(parsed)


def create_project(user_id: str, name: str, brief: str) -> str:
    project_id = str(uuid.uuid4())
    now = time.time()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        count = db.execute("SELECT COUNT(*) FROM projects WHERE user_id=?", (user_id,)).fetchone()[0]
        if count >= MAX_PROJECTS_PER_USER:
            raise ValueError(f"This account has reached the {MAX_PROJECTS_PER_USER}-project limit.")
        db.execute(
            "INSERT INTO projects(id,user_id,name,brief,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            (project_id, user_id, name[:100], brief[:10000], "active", now, now),
        )
    return project_id


def project_row(user_id: str, project_id: str) -> sqlite3.Row:
    with connect() as db:
        row = db.execute(
            "SELECT * FROM projects WHERE id=? AND user_id=?", (project_id, user_id)
        ).fetchone()
    if row is None:
        raise ValueError("Project not found for this connected account.")
    return row


def list_projects(user_id: str) -> list[dict]:
    with connect() as db:
        rows = db.execute(
            "SELECT id,name,brief,status,created_at,updated_at FROM projects "
            "WHERE user_id=? ORDER BY updated_at DESC LIMIT 100",
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def delete_project(user_id: str, project_id: str) -> None:
    project_row(user_id, project_id)
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        active = db.execute(
            "SELECT 1 FROM runs WHERE user_id=? AND project_id=? AND status IN ('queued','running') LIMIT 1",
            (user_id, project_id),
        ).fetchone()
        if active:
            raise ValueError("This project has a build in progress. Delete it after the run finishes.")
        db.execute("DELETE FROM downloads WHERE user_id=? AND project_id=?", (user_id, project_id))
        db.execute("DELETE FROM runs WHERE user_id=? AND project_id=?", (user_id, project_id))
        db.execute("DELETE FROM files WHERE user_id=? AND project_id=?", (user_id, project_id))
        db.execute("DELETE FROM projects WHERE user_id=? AND id=?", (user_id, project_id))


def files_for(user_id: str, project_id: str) -> dict[str, str]:
    project_row(user_id, project_id)
    with connect() as db:
        rows = db.execute(
            "SELECT path,content FROM files WHERE project_id=? AND user_id=? ORDER BY path",
            (project_id, user_id),
        ).fetchall()
    return {row["path"]: row["content"] for row in rows}


def save_files(user_id: str, project_id: str, files: Iterable[dict[str, str]]) -> dict:
    project_row(user_id, project_id)
    additions: dict[str, str] = {}
    for item in files:
        path = safe_path(item.get("path", ""))
        content = item.get("content")
        if not isinstance(content, str):
            raise ValueError(f"File content must be text: {path}")
        if len(content.encode("utf-8")) > MAX_FILE_BYTES:
            raise ValueError(f"File exceeds {MAX_FILE_BYTES} bytes: {path}")
        additions[path] = content
        if len(additions) > MAX_FILES:
            raise ValueError(f"A single write may contain at most {MAX_FILES} files.")
    current = files_for(user_id, project_id)
    if len(set(current) | set(additions)) > MAX_FILES:
        raise ValueError(f"Projects can contain at most {MAX_FILES} files.")
    total = sum(len(content.encode("utf-8")) for content in current.values())
    total += sum(len(content.encode("utf-8")) for path, content in additions.items() if path not in current)
    total += sum(
        len(content.encode("utf-8")) - len(current[path].encode("utf-8"))
        for path, content in additions.items() if path in current
    )
    if total > MAX_PROJECT_BYTES:
        raise ValueError(f"Project exceeds {MAX_PROJECT_BYTES} bytes.")
    now = time.time()
    with connect() as db:
        for path, content in additions.items():
            db.execute(
                "INSERT INTO files(project_id,user_id,path,content,updated_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(project_id,path) DO UPDATE SET content=excluded.content,updated_at=excluded.updated_at "
                "WHERE files.user_id=excluded.user_id",
                (project_id, user_id, path, content, now),
            )
        db.execute("UPDATE projects SET updated_at=? WHERE id=? AND user_id=?", (now, project_id, user_id))
    return {"written": len(additions), "paths": sorted(additions), "project_bytes": total}


def create_run(user_id: str, project_id: str) -> str:
    run_id, now = str(uuid.uuid4()), time.time()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        project = db.execute(
            "SELECT 1 FROM projects WHERE id=? AND user_id=?", (project_id, user_id)
        ).fetchone()
        if project is None:
            raise ValueError("Project not found for this connected account.")
        recent = db.execute(
            "SELECT COUNT(*) FROM runs WHERE user_id=? AND created_at>=?",
            (user_id, now - 86400),
        ).fetchone()[0]
        if recent >= MAX_BUILDS_PER_DAY:
            raise ValueError(f"This account has reached the limit of {MAX_BUILDS_PER_DAY} builds per 24 hours.")
        active = db.execute(
            "SELECT 1 FROM runs WHERE user_id=? AND project_id=? AND status IN ('queued','running') LIMIT 1",
            (user_id, project_id),
        ).fetchone()
        if active:
            raise ValueError("This project already has a build in progress. Check its run status before starting another.")
        db.execute(
            "INSERT INTO runs(id,user_id,project_id,status,stage,created_at,updated_at) "
            "VALUES(?,?,?,'queued','Queued',?,?)",
            (run_id, user_id, project_id, now, now),
        )
    return run_id


def update_run(run_id: str, *, status: str | None = None, stage: str | None = None,
               result: str | None = None, error: str | None = None,
               input_tokens: int | None = None, output_tokens: int | None = None) -> None:
    values, fields = [], []
    for key, value in (("status", status), ("stage", stage), ("result", result), ("error", error),
                       ("input_tokens", input_tokens), ("output_tokens", output_tokens)):
        if value is not None:
            fields.append(f"{key}=?")
            values.append(value)
    fields.append("updated_at=?")
    values.append(time.time())
    values.append(run_id)
    with connect() as db:
        db.execute(f"UPDATE runs SET {','.join(fields)} WHERE id=?", values)


def get_run(user_id: str, run_id: str) -> dict | None:
    with connect() as db:
        row = db.execute("SELECT * FROM runs WHERE id=? AND user_id=?", (run_id, user_id)).fetchone()
    return dict(row) if row else None


def mint_download(user_id: str, project_id: str) -> tuple[str, float]:
    project_row(user_id, project_id)
    token = secrets.token_urlsafe(32)
    expiry = time.time() + 900
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with connect() as db:
        db.execute("DELETE FROM downloads WHERE expires_at<?", (time.time(),))
        db.execute(
            "INSERT INTO downloads(token_hash,user_id,project_id,expires_at) VALUES(?,?,?,?)",
            (token_hash, user_id, project_id, expiry),
        )
    return token, expiry


def download_zip(token: str) -> tuple[bytes, str] | None:
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    now = time.time()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM downloads WHERE token_hash=? AND expires_at> ?", (token_hash, now)).fetchone()
        if row is None:
            return None
        db.execute("DELETE FROM downloads WHERE token_hash=?", (token_hash,))
    project = project_row(row["user_id"], row["project_id"])
    files = files_for(row["user_id"], row["project_id"])
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, content in files.items():
            archive.writestr(path, content)
    return buffer.getvalue(), project["name"]

