"""Local PDF reference catalogue and optional-section permissions.

All paths are relative to an explicitly mounted, read-only document directory.
Permission grants refer to collection keys, never a client's requested file path.
"""
import hashlib
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .newsstand_store import contained

KINDS = ("Textbook", "Solutions", "Workbook", "Teacher resources", "Reference", "Other")
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
 id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 0,
 subdir TEXT NOT NULL DEFAULT '');
INSERT OR IGNORE INTO settings(id) VALUES(1);
CREATE TABLE IF NOT EXISTS section_access (
 user_id INTEGER PRIMARY KEY, newsstand INTEGER NOT NULL DEFAULT 1,
 reference INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS section_visibility (
 user_id INTEGER PRIMARY KEY, newsstand INTEGER NOT NULL DEFAULT 1,
 reference INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS collection_grant (
 user_id INTEGER NOT NULL, collection TEXT NOT NULL,
 PRIMARY KEY(user_id, collection));
CREATE TABLE IF NOT EXISTS document (
 id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, collection TEXT NOT NULL,
 group_name TEXT NOT NULL, title TEXT NOT NULL, kind TEXT NOT NULL,
 source TEXT NOT NULL DEFAULT 'scan', size INTEGER NOT NULL, mtime INTEGER NOT NULL,
 active INTEGER NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS document_collection ON document(collection, active);
CREATE TABLE IF NOT EXISTS progress (
 user_id INTEGER NOT NULL, document_id TEXT NOT NULL, page INTEGER NOT NULL,
 pages INTEGER NOT NULL, touched TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(user_id,document_id));
"""


@contextmanager
def connect(path):
    db = sqlite3.connect(str(path), timeout=15)
    db.row_factory = sqlite3.Row
    try:
        db.executescript(SCHEMA)
        with db:
            yield db
    finally:
        db.close()


def flags(db, user_id, admin=False):
    row = db.execute("SELECT newsstand,reference FROM section_access WHERE user_id=?", (user_id,)).fetchone()
    return dict(newsstand=True if admin or row is None else bool(row["newsstand"]),
                reference=True if admin else bool(row and row["reference"]))


def visibility(db, user_id):
    row = db.execute("SELECT newsstand,reference FROM section_visibility WHERE user_id=?", (user_id,)).fetchone()
    return {key: bool(row[key]) if row else True for key in ("newsstand","reference")}


def collections(db):
    return [r[0] for r in db.execute("SELECT DISTINCT collection FROM document WHERE active=1 ORDER BY collection COLLATE NOCASE")]


def grants(db, user_id):
    return {r[0] for r in db.execute("SELECT collection FROM collection_grant WHERE user_id=?", (user_id,))}


def set_access(db, user_id, newsstand, reference, allowed):
    allowed = set(allowed)
    if not allowed.issubset(set(collections(db))):
        raise ValueError("Unknown collection. Rescan and reload.")
    db.execute("""INSERT INTO section_access(user_id,newsstand,reference) VALUES(?,?,?)
        ON CONFLICT(user_id) DO UPDATE SET newsstand=excluded.newsstand,reference=excluded.reference""",
        (user_id, bool(newsstand), bool(reference)))
    db.execute("DELETE FROM collection_grant WHERE user_id=?", (user_id,))
    db.executemany("INSERT INTO collection_grant(user_id,collection) VALUES(?,?)",
                   ((user_id, key) for key in sorted(allowed)))


def set_visibility(db, user_id, newsstand, reference):
    db.execute("""INSERT INTO section_visibility(user_id,newsstand,reference) VALUES(?,?,?)
        ON CONFLICT(user_id) DO UPDATE SET newsstand=excluded.newsstand,reference=excluded.reference""",
        (user_id, bool(newsstand), bool(reference)))


def can_read(db, user_id, admin, collection=None):
    if not db.execute("SELECT enabled FROM settings WHERE id=1").fetchone()[0]:
        return False
    if admin:
        return True
    if not flags(db,user_id)["reference"]:
        return False
    if collection is None:
        return db.execute("""SELECT 1 FROM collection_grant g JOIN document d
            ON d.collection=g.collection AND d.active=1 WHERE g.user_id=? LIMIT 1""",(user_id,)).fetchone() is not None
    return db.execute("SELECT 1 FROM collection_grant WHERE user_id=? AND collection=?",
                      (user_id, collection)).fetchone() is not None


def kind_for(name):
    name = name.casefold()
    for kind, terms in (
        ("Solutions", ("solution","lösung","loesung","corrigé","corrige","answer key")),
        ("Teacher resources", ("teacher","lehrer","enseignant","professeur")),
        ("Workbook", ("workbook","arbeitsheft","cahier")),
        ("Textbook", ("textbook","schulbuch","manuel")),
    ):
        if any(term in name for term in terms):
            return kind
    return "Reference"


def scan(db, mount, subdir):
    mount = Path(mount).resolve()
    root = contained(mount,subdir)
    if not root.is_dir():
        raise ValueError("Reference directory is unavailable. Check the read-only mount.")
    records = []
    def fail(error):
        raise error
    for parent, dirs, names in os.walk(root, followlinks=False, onerror=fail):
        dirs[:] = [d for d in dirs if not d.startswith(".") and not (Path(parent)/d).is_symlink()]
        for name in names:
            p = Path(parent)/name
            if name.startswith(".") or p.suffix.lower() != ".pdf" or p.is_symlink() or not p.is_file():
                continue
            rel = p.relative_to(mount).as_posix()
            local = p.relative_to(root)
            # The mount-relative collection key also scopes grants across subdirectory changes.
            collection = (root/local.parts[0]).relative_to(mount).as_posix() if len(local.parts)>1 else root.relative_to(mount).as_posix()
            group = "/".join(local.parts[1:-1]) if len(local.parts)>2 else p.stem
            stat = p.stat()
            records.append((hashlib.sha256(rel.encode()).hexdigest()[:32],rel,collection,group,p.stem,kind_for(p.stem),stat.st_size,stat.st_mtime_ns))
    db.execute("UPDATE document SET active=0")
    db.executemany("""INSERT INTO document(id,path,collection,group_name,title,kind,size,mtime)
        VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET active=1,size=excluded.size,mtime=excluded.mtime,
        collection=excluded.collection,
        group_name=CASE WHEN document.source='scan' THEN excluded.group_name ELSE document.group_name END,
        title=CASE WHEN document.source='scan' THEN excluded.title ELSE document.title END,
        kind=CASE WHEN document.source='scan' THEN excluded.kind ELSE document.kind END""", records)
    return len(records)


def catalogue(db, user_id, admin=False, query=""):
    if not can_read(db,user_id,admin):
        return []
    rows = db.execute("""SELECT d.*,p.page,p.pages,p.touched FROM document d
        LEFT JOIN progress p ON p.document_id=d.id AND p.user_id=?
        WHERE d.active=1 AND (? OR EXISTS (SELECT 1 FROM collection_grant g
          WHERE g.user_id=? AND g.collection=d.collection))
        ORDER BY d.collection COLLATE NOCASE,d.group_name COLLATE NOCASE,d.title COLLATE NOCASE""",
        (user_id,admin,user_id))
    q = query.strip().casefold()
    return [dict(r) for r in rows if not q or q in " ".join((r["collection"],r["group_name"],r["title"],r["kind"])).casefold()]


def edit(db, doc_id, title, group, kind):
    title, group = title.strip(), group.strip()
    if not title or not group or len(title)>250 or len(group)>250 or kind not in KINDS:
        raise ValueError("Enter a title, resource group and valid resource type.")
    cur = db.execute("UPDATE document SET title=?,group_name=?,kind=?,source='manual' WHERE id=? AND active=1",
                     (title,group,kind,doc_id))
    if not cur.rowcount:
        raise ValueError("Document not found. Rescan and reload.")
