"""Independent, publication-neutral catalogue. Never writes to the magazine tree."""
import csv
import calendar
import hashlib
import io
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 0, subdir TEXT NOT NULL DEFAULT '');
INSERT OR IGNORE INTO settings(id) VALUES(1);
CREATE TABLE IF NOT EXISTS issue (
 id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, publication TEXT NOT NULL,
 issue TEXT NOT NULL, year INTEGER, month INTEGER, label TEXT NOT NULL DEFAULT '',
 source TEXT NOT NULL DEFAULT 'scan', size INTEGER NOT NULL, mtime INTEGER NOT NULL,
 active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS progress (
 user_id INTEGER NOT NULL, issue_id TEXT NOT NULL, page INTEGER NOT NULL,
 pages INTEGER NOT NULL, touched TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(user_id, issue_id));
"""
LIMIT = 2 * 1024 * 1024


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


def contained(root, relative):
    root = Path(root).resolve()
    path = Path(relative)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError("Use a relative path inside the magazine mount.")
    candidate = root / path
    if candidate.resolve() != candidate or not candidate.is_relative_to(root):
        raise ValueError("Symbolic links and paths outside the magazine mount are not supported.")
    return candidate


def key(value):
    value = str(value).strip().casefold()
    return str(int(value)) if re.fullmatch(r"[0-9]{1,12}", value) else value


def filename_metadata(publication, stem):
    # Strip only an exact publication prefix separated by whitespace/punctuation.
    issue = re.sub(r"^" + re.escape(publication) + r"[\s._-]+", "", stem, flags=re.I).strip() or stem
    issue = re.sub(r"^issue[\s._-]+", "", issue, flags=re.I)
    date = re.search(r"(?<!\d)((?:19|20)\d{2})[-_. ](0?[1-9]|1[0-2])(?!\d)", issue)
    year, month = (int(date[1]), int(date[2])) if date else (None, None)
    return issue, year, month


def scan(db, mount, subdir):
    root = contained(mount, subdir)
    if not root.is_dir():
        raise ValueError("Magazine directory is unavailable. Check the read-only mount.")
    records = []
    def failed(error):
        raise error
    for parent, dirs, names in os.walk(root, followlinks=False, onerror=failed):
        dirs[:] = [d for d in dirs if not (Path(parent) / d).is_symlink() and not d.startswith(".")]
        for name in names:
            p = Path(parent) / name
            if p.suffix.lower() != ".pdf" or p.is_symlink() or name.startswith("."):
                continue
            if not p.is_file():
                continue
            rel = p.relative_to(Path(mount).resolve()).as_posix()
            local = p.relative_to(root)
            publication = local.parts[0] if len(local.parts) > 1 else "Unsorted"
            issue, year, month = filename_metadata(publication, p.stem)
            stat = p.stat()
            records.append((hashlib.sha256(rel.encode()).hexdigest()[:32], rel,
                            publication, issue, year, month, stat.st_size, stat.st_mtime_ns))
    db.execute("UPDATE issue SET active=0")
    db.executemany("""INSERT INTO issue(id,path,publication,issue,year,month,size,mtime)
        VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET active=1,size=excluded.size,
        mtime=excluded.mtime,
        publication=CASE WHEN issue.source='scan' THEN excluded.publication ELSE issue.publication END,
        issue=CASE WHEN issue.source='scan' THEN excluded.issue ELSE issue.issue END,
        year=CASE WHEN issue.source='scan' THEN excluded.year ELSE issue.year END,
        month=CASE WHEN issue.source='scan' THEN excluded.month ELSE issue.month END""", records)
    return len(records)


def parse_import(raw, fmt):
    if not raw or len(raw.encode("utf-8")) > LIMIT:
        raise ValueError("Metadata must be nonempty and at most 2 MiB.")
    if fmt == "json":
        rows = json.loads(raw)
        if not isinstance(rows, list):
            raise ValueError("JSON must be an array of issue records.")
    elif fmt == "csv":
        reader = csv.DictReader(io.StringIO(raw.lstrip("\ufeff")))
        if not reader.fieldnames or not {"publication", "issue"}.issubset(reader.fieldnames):
            raise ValueError("CSV requires publication and issue columns.")
        rows = list(reader)
    else:
        raise ValueError("Choose CSV or JSON.")
    if len(rows) > 20000:
        raise ValueError("Import at most 20,000 records at a time.")
    result = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"Row {index}: expected an object.")
        def string(name, required=False):
            v = row.get(name)
            if v is not None and not isinstance(v, (str, int)):
                raise ValueError(f"Row {index}: invalid {name}.")
            value = str(v if v is not None else "").strip()
            if len(value) > 250 or (required and not value):
                raise ValueError(f"Row {index}: invalid {name}.")
            return value
        def number(name, low, high):
            v = string(name)
            if not v:
                return None
            if not v.isdecimal() or not low <= int(v) <= high:
                raise ValueError(f"Row {index}: invalid {name}.")
            return int(v)
        year, month = number("year", 1000, 2999), number("month", 1, 12)
        if month and not year:
            raise ValueError(f"Row {index}: a month requires a year.")
        result.append(dict(publication=string("publication", True), issue=string("issue", True),
                           year=year, month=month, label=string("label")))
    return result


def plan_import(db, rows):
    index = {}
    for row in db.execute("SELECT * FROM issue WHERE active=1"):
        index.setdefault((key(row["publication"]), key(row["issue"])), []).append(row)
    counts = {}
    for row in rows:
        k = (key(row["publication"]), key(row["issue"]))
        counts[k] = counts.get(k, 0) + 1
    result = []
    for row in rows:
        k = (key(row["publication"]), key(row["issue"]))
        matches = index.get(k, [])
        target = matches[0] if len(matches) == 1 else None
        status = ("Duplicate import" if counts[k] > 1 else "Unmatched" if not matches else
                  "Ambiguous" if target is None else "Manual override" if target["source"] == "manual" else "Matched")
        result.append(dict(row=row, status=status, id=target["id"] if target else None))
    return result


def apply_import(db, plan):
    count = 0
    for item in plan:
        if item["status"] != "Matched":
            continue
        row = item["row"]
        db.execute("UPDATE issue SET year=?,month=?,label=?,source='import' WHERE id=? AND source!='manual'",
                   (row["year"], row["month"], row["label"], item["id"]))
        count += 1
    return count


def sort_key(row):
    # Dated issues first, numeric issue order within dates; unknown dates remain unknown.
    parts = tuple((0, int(s)) if s.isdecimal() else (1, s.casefold())
                  for s in re.split(r"(\d+)", row["issue"]))
    return (row["year"] or 0, row["month"] or 0, parts)


def catalogue(db, user_id):
    rows = [dict(row) for row in db.execute("""SELECT i.*, p.page AS current_page, p.pages AS pages, p.touched
        FROM issue i LEFT JOIN progress p ON i.id=p.issue_id AND p.user_id=?
        WHERE i.active=1""", (user_id,))]
    return sorted(rows, key=sort_key, reverse=True)


def edit_issues(db, edits):
    if not isinstance(edits, list) or not 1 <= len(edits) <= 500:
        raise ValueError("Submit between 1 and 500 edited issues.")
    seen, updates, result = set(), [], []
    fields = ("publication", "issue", "year", "month", "label")
    for edit in edits:
        if not isinstance(edit, dict) or not isinstance(edit.get("id"), str):
            raise ValueError("Invalid issue edit.")
        issue_id = edit["id"]
        if issue_id in seen:
            raise ValueError("Duplicate issue edit.")
        seen.add(issue_id)
        target = db.execute("SELECT * FROM issue WHERE id=? AND active=1", (issue_id,)).fetchone()
        if not target:
            raise ValueError("Issue no longer exists. Rescan or reload.")
        if not all(field in edit for field in fields):
            raise ValueError("All editable fields are required.")
        # Prevent lost changes if another administrator imported/edited metadata.
        original = edit.get("original")
        if not isinstance(original, dict) or any(
            original.get(field) != target[field] for field in fields
        ) or original.get("source") != target["source"]:
            raise ValueError("Metadata changed since this page was opened. Reload before saving.")
        row = parse_import(json.dumps([{field: edit[field] for field in fields}]), "json")[0]
        changed = any(row[field] != target[field] for field in fields)
        if changed:
            updates.append(tuple(row[field] for field in fields) + (issue_id,))
        result.append(dict(row, id=issue_id, source="manual" if changed else target["source"]))
    db.executemany("UPDATE issue SET publication=?,issue=?,year=?,month=?,label=?,source='manual' WHERE id=?", updates)
    return result, len(updates)


def issue_title(row):
    """Display catalogue metadata rather than the PDF filename."""
    label = row["label"] or (calendar.month_name[row["month"]] if row["month"] else "")
    year = str(row["year"]) if row["year"] else ""
    if label:
        suffix = label
        if year and not re.search(r"\b" + re.escape(year) + r"\b", label):
            suffix += " " + year
    elif year:
        suffix = f'{row["issue"]} ({year})'
    else:
        suffix = f'— {row["issue"]}'
    return f'{row["publication"]} {suffix}'


def issue_progress(page, pages):
    """Current reading position, not a count of pages actually read."""
    if type(page) is not int or type(pages) is not int or not 1 <= page <= pages:
        return None
    return max(1, page * 100 // pages)
