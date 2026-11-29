"""Newsstand routes. Authenticated viewer access; admin-only catalogue changes."""
import calendar
import csv
import io
import json
import os
import sqlite3
import subprocess
import tempfile
import threading
from pathlib import Path

from flask import Blueprint, abort, flash, jsonify, redirect, request, send_file, url_for, Response
from . import cli_param
from .admin import admin_required
from .cw_login import current_user
from .render_template import render_title_template
from .usermanagement import user_login_required
from .web import viewer_required
from . import newsstand_store as store

newsstand = Blueprint("newsstand", __name__, url_prefix="/newsstand")
_cover_slots = threading.BoundedSemaphore(2)


@newsstand.after_request
def prevent_private_caching(response):
    # Section access is revocable: do not cache restricted pages or document bytes.
    response.headers["Cache-Control"] = "private, no-store"
    return response


def directory():
    return Path(cli_param.settings_path).resolve().parent


def db_path():
    return directory() / "newsstand.db"


def mount():
    return Path(os.environ.get("VERSO_MAGAZINES_ROOT", "/magazines")).resolve()


def settings(db):
    return db.execute("SELECT * FROM settings WHERE id=1").fetchone()


@newsstand.app_context_processor
def navigation():
    enabled = False
    from .reference import optional_section
    if optional_section(current_user,"newsstand",visible=True) and db_path().is_file():
        try:
            with store.connect(db_path()) as db:
                enabled = bool(settings(db)["enabled"])
        except (OSError, sqlite3.Error):
            pass
    return dict(newsstand_enabled=enabled)


def available(db):
    from .reference import optional_section
    if not optional_section(current_user,"newsstand"):
        abort(403)
    state = settings(db)
    if not state["enabled"]:
        abort(404)
    try:
        root = store.contained(mount(), state["subdir"])
    except ValueError:
        abort(404)
    if not root.is_dir():
        abort(404, "Magazine mount is unavailable.")
    return root


def issue_file(db, issue_id):
    root = available(db)
    row = db.execute("SELECT * FROM issue WHERE id=? AND active=1", (issue_id,)).fetchone()
    if not row:
        abort(404)
    try:
        path = store.contained(mount(), row["path"])
        if not path.is_relative_to(root) or not path.is_file() or path.suffix.lower() != ".pdf":
            abort(404)
    except (ValueError, OSError):
        abort(404)
    return row, path


def decorate(row):
    row["progress_percent"] = store.issue_progress(row.get("current_page"), row.get("pages"))
    row["date_label"] = row["label"] or (calendar.month_name[row["month"]] if row["month"] else "") or row["issue"]
    return row


@newsstand.get("/")
@user_login_required
@viewer_required
def index():
    with store.connect(db_path()) as db:
        available(db)
        issues = [decorate(r) for r in store.catalogue(db, int(current_user.id))]
    publications = {}
    for row in issues:
        pub = publications.setdefault(row["publication"], {"name":row["publication"], "latest":row, "count":0})
        pub["count"] += 1
    recent = sorted([r for r in issues if r["touched"]], key=lambda r:r["touched"], reverse=True)[:5]
    return render_title_template("newsstand.html", title="Newsstand", page="newsstand",
                                 publications=sorted(publications.values(), key=lambda p:p["name"].casefold()),
                                 recent=recent, groups=None, publication=None)


@newsstand.get("/publication")
@user_login_required
@viewer_required
def publication():
    name = request.args.get("name", "")
    with store.connect(db_path()) as db:
        available(db)
        rows = [decorate(r) for r in store.catalogue(db, int(current_user.id)) if r["publication"] == name]
    if not rows:
        abort(404)
    groups = {}
    for row in rows:
        groups.setdefault(str(row["year"]) if row["year"] else "Undated", []).append(row)
    return render_title_template("newsstand.html", title=name, page="newsstand",
                                 publication=name, groups=groups, recent=[], publications=[])


@newsstand.get("/read/<issue_id>")
@user_login_required
@viewer_required
def read(issue_id):
    with store.connect(db_path()) as db:
        row, _ = issue_file(db, issue_id)
        progress = db.execute("SELECT page FROM progress WHERE user_id=? AND issue_id=?",
                              (int(current_user.id), issue_id)).fetchone()
    return render_title_template("readpdf.html", title=store.issue_title(row), magazine_title=store.issue_title(row),
        magazine_pdf=True, pdf_url=url_for("newsstand.pdf", issue_id=issue_id),
        pdf_back=url_for("newsstand.publication", name=row["publication"]),
        pdf_progress_url=url_for("newsstand.progress", issue_id=issue_id),
        pdf_resume_page=progress["page"] if progress else 1, page="newsstand")


@newsstand.get("/pdf/<issue_id>")
@user_login_required
@viewer_required
def pdf(issue_id):
    with store.connect(db_path()) as db:
        _, path = issue_file(db, issue_id)
    response = send_file(path, mimetype="application/pdf", conditional=True, etag=True, max_age=3600)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Accept-Ranges"] = "bytes"
    return response


@newsstand.get("/cover/<issue_id>")
@user_login_required
@viewer_required
def cover(issue_id):
    with store.connect(db_path()) as db:
        _, path = issue_file(db, issue_id)
    stat = path.stat()
    cache = directory() / "newsstand-covers"
    cache.mkdir(exist_ok=True)
    target = cache / f"{issue_id}-{stat.st_mtime_ns}-{stat.st_size}.jpg"
    if not target.is_file():
        # Only render the first page, bound concurrent work, never write next to PDFs.
        if not _cover_slots.acquire(timeout=20):
            return "", 503
        try:
            if not target.is_file():
                with tempfile.TemporaryDirectory(dir=cache) as temp:
                    prefix = str(Path(temp) / "cover")
                    try:
                        subprocess.run(["pdftoppm","-f","1","-l","1","-scale-to","600","-singlefile","-jpeg",
                                        str(path),prefix], check=True, timeout=45,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        os.replace(prefix + ".jpg", target)
                    except (OSError, subprocess.SubprocessError):
                        return "", 404
                for old in cache.glob(f"{issue_id}-*.jpg"):
                    if old != target:
                        old.unlink(missing_ok=True)
        finally:
            _cover_slots.release()
    response = send_file(target, mimetype="image/jpeg", conditional=True, max_age=86400)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@newsstand.post("/progress/<issue_id>")
@user_login_required
@viewer_required
def progress(issue_id):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        abort(400)
    page, pages = data.get("page"), data.get("pages")
    if type(page) is not int or type(pages) is not int or not 1 <= page <= pages <= 100000:
        abort(400)
    with store.connect(db_path()) as db:
        issue_file(db, issue_id)
        db.execute("""INSERT INTO progress(user_id,issue_id,page,pages) VALUES(?,?,?,?)
            ON CONFLICT(user_id,issue_id) DO UPDATE SET page=excluded.page,pages=excluded.pages,touched=CURRENT_TIMESTAMP""",
            (int(current_user.id), issue_id, page, pages))
    return "", 204


@newsstand.route("/manage", methods=["GET","POST"])
@user_login_required
@admin_required
def manage():
    preview, raw, fmt = None, "", "csv"
    with store.connect(db_path()) as db:
        if request.method == "POST":
            action = request.form.get("action")
            try:
                if action == "settings":
                    subdir = request.form.get("subdir", "").strip()
                    root = store.contained(mount(), subdir)
                    enabled = request.form.get("enabled") == "1"
                    if enabled and not root.is_dir():
                        raise ValueError("Magazine directory is unavailable. Mount it first.")
                    if subdir != settings(db)["subdir"]:
                        db.execute("UPDATE issue SET active=0")
                    db.execute("UPDATE settings SET enabled=?,subdir=? WHERE id=1", (enabled,subdir))
                    flash("Newsstand settings saved.", "success")
                elif action == "scan":
                    count = store.scan(db,mount(),settings(db)["subdir"])
                    flash(f"Indexed {count} PDF issues.", "success")
                elif action in ("preview","apply"):
                    fmt = request.form.get("format","csv")
                    upload = request.files.get("metadata")
                    raw = upload.stream.read(store.LIMIT + 1).decode("utf-8-sig") if upload and upload.filename else request.form.get("metadata_text","")
                    rows = store.parse_import(raw,fmt)
                    preview = store.plan_import(db,rows)
                    if action == "apply":
                        count = store.apply_import(db,preview)
                        flash(f"Imported metadata for {count} issues; all other rows skipped.", "success")
                        preview, raw = None, ""
                elif action == "manual":
                    issue_id = request.form.get("issue_id","")
                    target = db.execute("SELECT * FROM issue WHERE id=? AND active=1",(issue_id,)).fetchone()
                    if not target:
                        raise ValueError("Issue not found.")
                    row = store.parse_import(json.dumps([dict(publication=target["publication"],issue=target["issue"],
                        year=request.form.get("year"),month=request.form.get("month"),label=request.form.get("label"))]),"json")[0]
                    db.execute("UPDATE issue SET year=?,month=?,label=?,source='manual' WHERE id=?",
                               (row["year"],row["month"],row["label"],issue_id))
                    flash("Manual metadata saved.", "success")
                else:
                    abort(400)
            except (ValueError, OSError, csv.Error) as exc:
                db.rollback()
                flash(str(exc),"error")
        state = dict(settings(db))
        rows = store.catalogue(db,int(current_user.id))
    if request.method == "POST" and request.form.get("action") not in ("preview",):
        return redirect(url_for("newsstand.manage"))
    return render_title_template("newsstand_manage.html",title="Manage Newsstand",page="newsstand-manage",
        state=state,mount_path=str(mount()),rows=rows,preview=preview,raw=raw,fmt=fmt)


@newsstand.post("/manage/metadata")
@user_login_required
@admin_required
def update_metadata():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Expected an object containing issue edits."), 400
    try:
        with store.connect(db_path()) as db:
            # Serialize changes across administrators and import/scan writers.
            db.execute("BEGIN IMMEDIATE")
            rows, count = store.edit_issues(db, data.get("edits"))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(rows=rows, count=count)


@newsstand.get("/metadata.csv")
@user_login_required
@admin_required
def export_metadata():
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["publication","issue","year","month","label"])
    with store.connect(db_path()) as db:
        for row in store.catalogue(db,int(current_user.id)):
            writer.writerow([row[k] for k in ("publication","issue","year","month","label")])
    return Response(output.getvalue(),mimetype="text/csv",headers={"Content-Disposition":"attachment; filename=newsstand-metadata.csv"})
