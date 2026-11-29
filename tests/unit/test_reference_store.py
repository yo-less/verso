from pathlib import Path
import pytest
from cps import reference_store as store

pytestmark = pytest.mark.unit


def test_permissions_default_and_collection_isolation(tmp_path):
    root = tmp_path / "reference"
    for name in ("Math/Textbook", "Solutions/Teacher", "English"):
        folder = root / name
        folder.mkdir(parents=True)
        (folder / "arbitrary name.pdf").write_bytes(b"%PDF")
    with store.connect(tmp_path/"reference.db") as db:
        assert store.flags(db,2)==dict(newsstand=True,reference=False)
        assert store.scan(db,root,"")==3
        assert not store.can_read(db,1,True)
        db.execute("UPDATE settings SET enabled=1")
        assert len(store.catalogue(db,1,True))==3
        assert not store.catalogue(db,2)
        store.set_access(db,2,False,True,["Math"])
        assert store.flags(db,2)==dict(newsstand=False,reference=True)
        assert store.can_read(db,2,False,"Math")
        assert not store.can_read(db,2,False,"Solutions")
        assert [r["collection"] for r in store.catalogue(db,2)]==["Math"]
        assert not store.catalogue(db,2,query="Solutions")
        assert not store.catalogue(db,3)
        store.set_visibility(db,2,False,False)
        assert not store.visibility(db,2)["reference"]
        assert store.can_read(db,2,False,"Math")
        store.set_access(db,2,True,False,["Math"])
        assert not store.catalogue(db,2)


def test_scan_metadata_and_new_collections(tmp_path):
    root=tmp_path/"reference"
    folder=root/"Math"/"Analysis"
    folder.mkdir(parents=True)
    (folder/"Lösungen.pdf").write_bytes(b"%PDF")
    with store.connect(tmp_path/"reference.db") as db:
        store.scan(db,root,"")
        db.execute("UPDATE settings SET enabled=1")
        store.set_access(db,2,True,True,["Math"])
        row=store.catalogue(db,2)[0]
        assert row["kind"]=="Solutions" and row["group_name"]=="Analysis"
        store.edit(db,row["id"],"Solutions manual","Analysis","Solutions")
        (root/"New").mkdir()
        (root/"New"/"text.pdf").write_bytes(b"%PDF")
        store.scan(db,root,"")
        assert len(store.catalogue(db,2))==1
        assert store.catalogue(db,2)[0]["title"]=="Solutions manual"
        with pytest.raises(ValueError):
            store.set_access(db,2,True,True,["Unknown"])
        with pytest.raises(ValueError):
            store.scan(db,root,"../")
        assert (folder/"Lösungen.pdf").read_bytes()==b"%PDF"


def test_route_auth_and_document_scope():
    import ast
    source=(Path(__file__).resolve().parents[2]/"cps/reference.py").read_text()
    functions={n.name:n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef)}
    for name in ("manage","access"):
        assert "admin_required" in {d.id for d in functions[name].decorator_list if isinstance(d,ast.Name)}
    for name in ("read","pdf","progress"):
        node=functions[name]
        assert "viewer_required" in {d.id for d in node.decorator_list if isinstance(d,ast.Name)}
        assert any(isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=="document_file" for n in ast.walk(node))

def test_direct_document_access(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from werkzeug.exceptions import Forbidden, NotFound
    from cps import reference as routes

    root = tmp_path / "reference"
    for name in ("Math", "Private"):
        folder = root / name
        folder.mkdir(parents=True)
        (folder / "document.pdf").write_bytes(b"%PDF")
    monkeypatch.setattr(routes,"mount",lambda:root)
    user = SimpleNamespace(id=2,is_authenticated=True,is_anonymous=False,
                           role_viewer=lambda:True,role_admin=lambda:False)
    monkeypatch.setattr(routes,"current_user",user)
    with store.connect(tmp_path/"reference.db") as db:
        store.scan(db,root,"")
        db.execute("UPDATE settings SET enabled=1")
        ids = {r["collection"]:r["id"] for r in store.catalogue(db,1,True)}
        with pytest.raises(Forbidden):
            routes.document_file(db,ids["Math"])
        store.set_access(db,2,True,True,["Math"])
        assert routes.document_file(db,ids["Math"])[1] == root/"Math"/"document.pdf"
        with pytest.raises(NotFound):
            routes.document_file(db,ids["Private"])
        with pytest.raises(NotFound):
            routes.document_file(db,"missing")
        store.set_access(db,2,True,False,["Math"])
        with pytest.raises(Forbidden):
            routes.document_file(db,ids["Math"])


def test_selected_folders_and_linked_reference(tmp_path):
    root=tmp_path/"reference"
    for folder,name in [("Math/Year 1","Textbook.pdf"),("Private","Solutions.pdf"),("Math/Year 2","Other.pdf")]:
        path=root/folder
        path.mkdir(parents=True)
        (path/name).write_bytes(b"%PDF")
    with store.connect(tmp_path/"reference.db") as db:
        assert store.scan(db,root,"")==3
        db.execute("UPDATE settings SET enabled=1")
        rows=store.catalogue(db,1,True)
        ids={r["title"]:r["id"] for r in rows}
        assert len(store.discover_folders(root,""))==3
        store.save_metadata(db,ids["Textbook"],{"authors":"Jane Smith","isbn":"9781234567890","edition":"2"})
        store.save_set(db,ids["Textbook"],[ids["Solutions"]])
        store.set_access(db,2,True,True,["Math"])
        assert len(store.catalogue(db,2,query="Jane 978123"))==1
        assert not store.visible_sets(db,store.catalogue(db,2))[ids["Textbook"]]["members"]
        assert len(store.visible_sets(db,store.catalogue(db,1,True))[ids["Textbook"]]["members"])==1
        assert store.select_folders(db,root,"",["Math/Year 1","Private"])==2
        (root/"New").mkdir()
        (root/"New"/"New.pdf").write_bytes(b"%PDF")
        assert store.scan(db,root,"")==2
        assert store.select_folders(db,root,"",["Math/Year 1"])==1
        assert not store.visible_sets(db,store.catalogue(db,1,True))[ids["Textbook"]]["members"]
        assert store.select_folders(db,root,"",["Math/Year 1","Private"])==2
        assert len(store.visible_sets(db,store.catalogue(db,1,True))[ids["Textbook"]]["members"])==1
        assert store.metadata(db,ids["Textbook"])["authors"]=="Jane Smith"
        with pytest.raises(ValueError):
            store.select_folders(db,root,"",["../outside"])
