"""Permission-aware Reference section. Originals stay on a read-only mount."""
import os
import sqlite3
import subprocess
import tempfile
import threading
from pathlib import Path

from flask import Blueprint, abort, flash, redirect, request, send_file, url_for
from . import cli_param, ub, reference_store as store
from .admin import admin_required
from .cw_login import current_user
from .render_template import render_title_template
from .usermanagement import user_login_required
from .web import viewer_required
from .newsstand_store import contained

reference = Blueprint("reference", __name__, url_prefix="/reference")
_cover_slots = threading.BoundedSemaphore(2)


def db_path():
    return Path(cli_param.settings_path).resolve().parent / "reference.db"


def mount():
    return Path(os.environ.get("VERSO_REFERENCE_ROOT","/reference")).resolve()


def user_ok(user):
    return user.is_authenticated and not user.is_anonymous and user.role_viewer()


def optional_section(user, section, visible=False):
    """Existing Newsstand users retain access; Reference is opt-in. Fail closed on DB errors."""
    if not user_ok(user):
        return False
    if not db_path().is_file():
        return section == "newsstand"
    try:
        with store.connect(db_path()) as db:
            access = store.flags(db,int(user.id),user.role_admin())[section]
            return access and (not visible or store.visibility(db,int(user.id))[section])
    except (OSError,sqlite3.Error):
        return False


@reference.app_context_processor
def navigation_context():
    enabled = False
    if user_ok(current_user) and db_path().is_file():
        try:
            with store.connect(db_path()) as db:
                uid = int(current_user.id)
                enabled = store.can_read(db,uid,current_user.role_admin()) and store.visibility(db,uid)["reference"]
        except (OSError,sqlite3.Error):
            pass
    return dict(reference_enabled=enabled)


@reference.after_request
def prevent_private_caching(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response


def permitted_root(db):
    if not user_ok(current_user) or not store.can_read(db,int(current_user.id),current_user.role_admin()):
        abort(403)
    state = db.execute("SELECT subdir FROM settings WHERE id=1").fetchone()
    try:
        root = contained(mount(),state["subdir"])
    except ValueError:
        abort(404)
    if not root.is_dir():
        abort(404,"Reference mount is unavailable.")
    return root


def document_file(db, doc_id):
    root = permitted_root(db)
    row = db.execute("SELECT * FROM document WHERE id=? AND active=1",(doc_id,)).fetchone()
    # Do not distinguish nonexistent and inaccessible IDs.
    if not row or not store.can_read(db,int(current_user.id),current_user.role_admin(),row["collection"]):
        abort(404)
    try:
        path = contained(mount(),row["path"])
        if not path.is_relative_to(root) or path.suffix.lower() != ".pdf" or not path.is_file():
            abort(404)
    except (OSError,ValueError):
        abort(404)
    return row,path


@reference.get("/")
@user_login_required
@viewer_required
def index():
    query = request.args.get("q","")[:250]
    collection = request.args.get("collection","")[:1000]
    with store.connect(db_path()) as db:
        permitted_root(db)
        rows = store.catalogue(db,int(current_user.id),current_user.role_admin())
        sets = store.visible_sets(db,rows)
    names = sorted({r["collection"] for r in rows},key=str.casefold)
    if collection and collection not in names:
        abort(404)
    q = query.strip().casefold()
    groups = {}
    for row in rows:
        if collection and row["collection"] != collection:
            continue
        if q and not store.matches(row,q):
            continue
        groups.setdefault(row["collection"],{}).setdefault(row["group_name"],[]).append(row)
    return render_title_template("reference.html",title="Reference",page="reference",
        groups=groups,collections=names,collection=collection,query=query,
        sets=[value for value in sets.values() if
              (not collection or value["anchor"]["collection"]==collection) and
              (not q or any(store.matches(doc,q) for doc in [value["anchor"],*value["members"]]))])


@reference.get("/document/<doc_id>")
@user_login_required
@viewer_required
def detail(doc_id):
    with store.connect(db_path()) as db:
        row,_ = document_file(db,doc_id)
        rows = store.catalogue(db,int(current_user.id),current_user.role_admin())
        doc = next(d for d in rows if d["id"]==row["id"])
        sets = store.visible_sets(db,rows)
        linked = [v for v in sets.values() if v["anchor"]["id"]==doc_id or any(m["id"]==doc_id for m in v["members"])]
        assigned = {m["id"] for m in sets.get(doc_id,{}).get("members",[])}
    return render_title_template("reference_detail.html",title=doc["title"],page="reference",
        doc=doc,linked=linked,assigned=assigned,choices=[r for r in rows if r["id"]!=doc_id],
        kinds=store.KINDS,has_set=doc_id in sets)


@reference.get("/work/<doc_id>")
@user_login_required
@viewer_required
def work(doc_id):
    with store.connect(db_path()) as db:
        document_file(db,doc_id)
        rows = store.catalogue(db,int(current_user.id),current_user.role_admin())
        linked = store.visible_sets(db,rows).get(doc_id)
        if not linked:
            abort(404)
    return render_title_template("reference_work.html",title=linked["anchor"]["title"],page="reference",work=linked)


@reference.post("/document/<doc_id>/edit")
@user_login_required
@admin_required
def edit_document(doc_id):
    with store.connect(db_path()) as db:
        try:
            store.edit(db,doc_id,request.form.get("title",""),request.form.get("group_name",""),request.form.get("kind",""))
            store.save_metadata(db,doc_id,request.form)
            flash("Document metadata saved.","success")
        except ValueError as exc:
            db.rollback()
            flash(str(exc),"error")
    return redirect(url_for("reference.detail",doc_id=doc_id))


@reference.post("/work/<doc_id>/edit")
@user_login_required
@admin_required
def edit_work(doc_id):
    with store.connect(db_path()) as db:
        try:
            store.save_set(db,doc_id,request.form.getlist("member"))
            flash("Reference page saved.","success")
        except ValueError as exc:
            db.rollback()
            flash(str(exc),"error")
            return redirect(url_for("reference.detail",doc_id=doc_id))
    return redirect(url_for("reference.work",doc_id=doc_id))


@reference.get("/cover/<doc_id>")
@user_login_required
@viewer_required
def cover(doc_id):
    with store.connect(db_path()) as db:
        _,path = document_file(db,doc_id)
    stat = path.stat()
    cache = db_path().parent/"reference-covers"
    cache.mkdir(exist_ok=True)
    target = cache/f"{doc_id}-{stat.st_mtime_ns}-{stat.st_size}.jpg"
    if not target.is_file():
        if not _cover_slots.acquire(timeout=15):
            abort(503)
        try:
            if not target.is_file():
                with tempfile.TemporaryDirectory(dir=cache) as temp:
                    prefix = str(Path(temp)/"cover")
                    try:
                        subprocess.run(["pdftoppm","-f","1","-l","1","-scale-to","600","-singlefile","-jpeg",str(path),prefix],
                            check=True,timeout=45,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                        os.replace(prefix+".jpg",target)
                    except (OSError,subprocess.SubprocessError):
                        abort(404)
                for old in cache.glob(f"{doc_id}-*.jpg"):
                    if old != target:
                        old.unlink(missing_ok=True)
        finally:
            _cover_slots.release()
    return send_file(target,mimetype="image/jpeg",conditional=True)


@reference.get("/read/<doc_id>")
@user_login_required
@viewer_required
def read(doc_id):
    with store.connect(db_path()) as db:
        row,_ = document_file(db,doc_id)
        progress = db.execute("SELECT page FROM progress WHERE user_id=? AND document_id=?",
                              (int(current_user.id),doc_id)).fetchone()
    return render_title_template("readpdf.html",title=row["title"],magazine_title=row["title"],
        magazine_pdf=True,pdf_url=url_for("reference.pdf",doc_id=doc_id),
        pdf_back=url_for("reference.detail",doc_id=doc_id),
        pdf_progress_url=url_for("reference.progress",doc_id=doc_id),
        pdf_resume_page=progress["page"] if progress else 1,page="reference")


@reference.get("/pdf/<doc_id>")
@user_login_required
@viewer_required
def pdf(doc_id):
    with store.connect(db_path()) as db:
        _,path = document_file(db,doc_id)
    response = send_file(path,mimetype="application/pdf",conditional=True,etag=True)
    response.headers["Accept-Ranges"] = "bytes"
    return response


@reference.post("/progress/<doc_id>")
@user_login_required
@viewer_required
def progress(doc_id):
    data = request.get_json(silent=True)
    if not isinstance(data,dict):
        abort(400)
    page,pages = data.get("page"),data.get("pages")
    if type(page) is not int or type(pages) is not int or not 1<=page<=pages<=100000:
        abort(400)
    with store.connect(db_path()) as db:
        document_file(db,doc_id)
        db.execute("""INSERT INTO progress(user_id,document_id,page,pages) VALUES(?,?,?,?)
            ON CONFLICT(user_id,document_id) DO UPDATE SET page=excluded.page,pages=excluded.pages,touched=CURRENT_TIMESTAMP""",
            (int(current_user.id),doc_id,page,pages))
    return "",204


@reference.route("/manage",methods=["GET","POST"])
@user_login_required
@admin_required
def manage():
    with store.connect(db_path()) as db:
        if request.method == "POST":
            try:
                action = request.form.get("action")
                if action == "settings":
                    subdir = request.form.get("subdir","").strip()
                    root = contained(mount(),subdir)
                    enabled = request.form.get("enabled") == "1"
                    if enabled and not root.is_dir():
                        raise ValueError("Mount the reference directory first.")
                    old = db.execute("SELECT subdir FROM settings WHERE id=1").fetchone()[0]
                    if old != subdir:
                        db.execute("UPDATE document SET active=0")
                        # A changed scan root changes the meaning of collection boundaries.
                        db.execute("DELETE FROM collection_grant")
                        db.execute("DELETE FROM selected_folder")
                        db.execute("UPDATE folder_policy SET configured=0 WHERE id=1")
                    db.execute("UPDATE settings SET enabled=?,subdir=? WHERE id=1",(enabled,subdir))
                    flash("Reference settings saved.","success")
                elif action == "folders":
                    state = db.execute("SELECT subdir FROM settings WHERE id=1").fetchone()
                    count = store.select_folders(db,mount(),state["subdir"],request.form.getlist("folder"))
                    flash(f"Folder selection saved. {count} PDFs available.","success")
                elif action == "scan":
                    state = db.execute("SELECT subdir FROM settings WHERE id=1").fetchone()
                    count = store.scan(db,mount(),state["subdir"])
                    flash(f"Indexed {count} PDF documents.","success")
                elif action == "edit":
                    store.edit(db,request.form.get("doc_id",""),request.form.get("title",""),
                               request.form.get("group_name",""),request.form.get("kind",""))
                    flash("Resource details saved.","success")
                else:
                    abort(400)
            except (OSError,ValueError,sqlite3.Error) as exc:
                db.rollback()
                flash(str(exc),"error")
            return redirect(url_for("reference.manage"))
        state = dict(db.execute("SELECT * FROM settings WHERE id=1").fetchone())
        rows = [dict(r) for r in db.execute("SELECT * FROM document WHERE active=1 ORDER BY collection,group_name,title")]
        configured, selected = store.folder_selection(db)
        try:
            folders = store.discover_folders(mount(),state["subdir"])
        except (OSError,ValueError):
            folders = []
        for folder in folders:
            folder["selected"] = not configured or folder["path"] in selected
    users = ub.session.query(ub.User).order_by(ub.User.name).all()
    return render_title_template("reference_manage.html",title="Manage Reference",page="reference-manage",
        state=state,rows=rows,folders=folders,configured=configured,kinds=store.KINDS,mount_path=str(mount()),users=[u for u in users if not u.role_anonymous()])


@reference.route("/access/<int:user_id>",methods=["GET","POST"])
@user_login_required
@admin_required
def access(user_id):
    user = ub.session.query(ub.User).filter(ub.User.id==user_id).first()
    if not user or user.role_anonymous():
        abort(404)
    with store.connect(db_path()) as db:
        if request.method=="POST":
            if user.role_admin():
                abort(400,"Administrators have access to all enabled collections.")
            try:
                store.set_access(db,user_id,request.form.get("newsstand")=="1",
                    request.form.get("reference")=="1",request.form.getlist("collection"))
                flash("Section access saved.","success")
            except ValueError as exc:
                db.rollback()
                flash(str(exc),"error")
            return redirect(url_for("reference.access",user_id=user_id))
        flags = store.flags(db,user_id,user.role_admin())
        names = store.collections(db)
        allowed = store.grants(db,user_id)
    return render_title_template("section_access.html",title="Section access",page="section-access",
        target=user,flags=flags,collections=names,allowed=allowed,personal=False)


@reference.route("/navigation",methods=["GET","POST"])
@user_login_required
def navigation_preferences():
    if not user_ok(current_user):
        abort(403)
    uid = int(current_user.id)
    with store.connect(db_path()) as db:
        flags = store.flags(db,uid,current_user.role_admin())
        if request.method=="POST":
            store.set_visibility(db,uid,request.form.get("newsstand")=="1" if flags["newsstand"] else False,
                                 request.form.get("reference")=="1" if flags["reference"] else False)
            flash("Navigation preferences saved.","success")
            return redirect(url_for("reference.navigation_preferences"))
        visible = store.visibility(db,uid)
    return render_title_template("section_access.html",title="Navigation preferences",page="section-access",
        target=current_user,flags=flags,visible=visible,personal=True)
