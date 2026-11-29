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
CREATE TABLE IF NOT EXISTS folder_policy (id INTEGER PRIMARY KEY CHECK(id=1), configured INTEGER NOT NULL DEFAULT 0);
INSERT OR IGNORE INTO folder_policy(id) VALUES(1);
CREATE TABLE IF NOT EXISTS selected_folder (path TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS document_metadata (
 document_id TEXT PRIMARY KEY, authors TEXT NOT NULL DEFAULT '', publisher TEXT NOT NULL DEFAULT '',
 published TEXT NOT NULL DEFAULT '', isbn TEXT NOT NULL DEFAULT '', language TEXT NOT NULL DEFAULT '',
 edition TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS reference_set (anchor_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS reference_member (
 anchor_id TEXT NOT NULL, document_id TEXT NOT NULL, PRIMARY KEY(anchor_id,document_id));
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


def discover_folders(mount, subdir):
    """List actual PDF-containing folders, not an inferred naming convention."""
    mount = Path(mount).resolve()
    root = contained(mount,subdir)
    if not root.is_dir():
        raise ValueError("Reference directory is unavailable. Check the read-only mount.")
    result = []
    def fail(error):
        raise error
    for parent, dirs, names in os.walk(root,followlinks=False,onerror=fail):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not (Path(parent)/d).is_symlink())
        count = sum(1 for name in names if not name.startswith(".") and
                    Path(name).suffix.lower()==".pdf" and not (Path(parent)/name).is_symlink() and (Path(parent)/name).is_file())
        if count:
            rel = Path(parent).relative_to(mount).as_posix()
            local = Path(parent).relative_to(root).as_posix()
            result.append(dict(path=rel,label=local,depth=0 if local=="." else len(Path(local).parts),count=count))
    return result


def folder_selection(db):
    configured = bool(db.execute("SELECT configured FROM folder_policy WHERE id=1").fetchone()[0])
    return configured, {r[0] for r in db.execute("SELECT path FROM selected_folder")}


def select_folders(db,mount,subdir,selected):
    known = {folder["path"] for folder in discover_folders(mount,subdir)}
    selected = set(selected)
    if not selected.issubset(known):
        raise ValueError("Folder list changed. Reload and select folders again.")
    db.execute("UPDATE folder_policy SET configured=1 WHERE id=1")
    db.execute("DELETE FROM selected_folder")
    db.executemany("INSERT INTO selected_folder(path) VALUES(?)",((p,) for p in sorted(selected)))
    return scan(db,mount,subdir)


def scan(db, mount, subdir):
    mount = Path(mount).resolve()
    root = contained(mount,subdir)
    if not root.is_dir():
        raise ValueError("Reference directory is unavailable. Check the read-only mount.")
    configured, selected = folder_selection(db)
    records = []
    def fail(error):
        raise error
    for parent, dirs, names in os.walk(root, followlinks=False, onerror=fail):
        dirs[:] = [d for d in dirs if not d.startswith(".") and not (Path(parent)/d).is_symlink()]
        if configured and Path(parent).relative_to(mount).as_posix() not in selected:
            continue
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
    rows = db.execute("""SELECT d.*,p.page,p.pages,p.touched,
        COALESCE(m.authors,'') AS authors, COALESCE(m.publisher,'') AS publisher,
        COALESCE(m.published,'') AS published, COALESCE(m.isbn,'') AS isbn,
        COALESCE(m.language,'') AS language, COALESCE(m.edition,'') AS edition,
        COALESCE(m.description,'') AS description
        FROM document d LEFT JOIN document_metadata m ON m.document_id=d.id
        LEFT JOIN progress p ON p.document_id=d.id AND p.user_id=?
        WHERE d.active=1 AND (? OR EXISTS (SELECT 1 FROM collection_grant g
          WHERE g.user_id=? AND g.collection=d.collection))
        ORDER BY d.collection COLLATE NOCASE,d.group_name COLLATE NOCASE,d.title COLLATE NOCASE""",
        (user_id,admin,user_id))
    q = query.strip().casefold()
    return [dict(r) for r in rows if not q or matches(dict(r),q)]


def edit(db, doc_id, title, group, kind):
    title, group = title.strip(), group.strip()
    if not title or not group or len(title)>250 or len(group)>250 or kind not in KINDS:
        raise ValueError("Enter a title, resource group and valid resource type.")
    cur = db.execute("UPDATE document SET title=?,group_name=?,kind=?,source='manual' WHERE id=? AND active=1",
                     (title,group,kind,doc_id))
    if not cur.rowcount:
        raise ValueError("Document not found. Rescan and reload.")


META_FIELDS = ("authors","publisher","published","isbn","language","edition","description")


def matches(row,query):
    haystack = " ".join(str(row.get(k) or "") for k in
        ("collection","group_name","title","kind","path",*META_FIELDS)).casefold()
    return all(term in haystack for term in query.casefold().split())


def metadata(db,doc_id):
    row = db.execute("SELECT * FROM document_metadata WHERE document_id=?",(doc_id,)).fetchone()
    return {k: row[k] if row else "" for k in META_FIELDS}


def save_metadata(db,doc_id,values):
    if not db.execute("SELECT 1 FROM document WHERE id=? AND active=1",(doc_id,)).fetchone():
        raise ValueError("Document not found.")
    clean = []
    for key in META_FIELDS:
        value = values.get(key,"").strip()
        if len(value) > (10000 if key=="description" else 500):
            raise ValueError("Metadata field is too long.")
        clean.append(value)
    db.execute("""INSERT INTO document_metadata(document_id,authors,publisher,published,isbn,language,edition,description)
      VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(document_id) DO UPDATE SET authors=excluded.authors,
      publisher=excluded.publisher,published=excluded.published,isbn=excluded.isbn,language=excluded.language,
      edition=excluded.edition,description=excluded.description""",(doc_id,*clean))


def save_set(db,anchor,members):
    members = set(members)-{anchor}
    active = {r[0] for r in db.execute("SELECT id FROM document WHERE active=1")}
    if anchor not in active or not members.issubset(active):
        raise ValueError("A selected document is no longer indexed.")
    db.execute("INSERT OR IGNORE INTO reference_set(anchor_id) VALUES(?)",(anchor,))
    # Retain inactive companions so folder re-enablement restores their links.
    db.execute("DELETE FROM reference_member WHERE anchor_id=? AND document_id IN (SELECT id FROM document WHERE active=1)",(anchor,))
    db.executemany("INSERT INTO reference_member(anchor_id,document_id) VALUES(?,?)",
                   ((anchor,doc) for doc in sorted(members)))


def visible_sets(db,rows):
    """Every set is anchored to a readable document; filter companions individually."""
    allowed = {row["id"]:row for row in rows}
    sets = {}
    for row in db.execute("SELECT anchor_id FROM reference_set"):
        anchor = row["anchor_id"]
        if anchor in allowed:
            sets[anchor] = dict(anchor=allowed[anchor],members=[])
    for row in db.execute("SELECT anchor_id,document_id FROM reference_member"):
        if row["anchor_id"] in sets and row["document_id"] in allowed:
            sets[row["anchor_id"]]["members"].append(allowed[row["document_id"]])
    for value in sets.values():
        value["members"].sort(key=lambda r:(r["kind"],r["title"].casefold()))
    return sets
