import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

spec = importlib.util.spec_from_file_location("newsstand_store", Path(__file__).resolve().parents[2] / "cps/newsstand_store.py")
store = importlib.util.module_from_spec(spec)
spec.loader.exec_module(store)


def test_scan_and_import(tmp_path):
    mount = tmp_path / "magazines"
    pub = mount / "Example"
    pub.mkdir(parents=True)
    for name in ["Example - 9.pdf", "Example - 10.pdf", "Example - 2025-03.pdf"]:
        (pub / name).write_bytes(b"%PDF")
    with store.connect(tmp_path / "catalogue.db") as db:
        assert store.scan(db, mount, "") == 3
        rows = store.catalogue(db, 1)
        assert [r["issue"] for r in rows] == ["2025-03", "10", "9"]
        data = store.parse_import("publication,issue,year,month,label\nexample,009,2024,12,Winter\nUnknown,1,2024,1,\n", "csv")
        plan = store.plan_import(db, data)
        assert [r["status"] for r in plan] == ["Matched", "Unmatched"]
        assert store.apply_import(db, plan) == 1
        store.scan(db, mount, "")
        row = next(r for r in store.catalogue(db, 1) if r["issue"] == "9")
        assert (row["year"], row["month"], row["label"]) == (2024,12,"Winter")
        db.execute("UPDATE issue SET source='manual' WHERE id=?", (row["id"],))
        assert store.plan_import(db,data)[0]["status"] == "Manual override"


def test_unsafe_and_invalid(tmp_path):
    with pytest.raises(ValueError):
        store.contained(tmp_path, "../outside")
    with pytest.raises(ValueError):
        store.parse_import('[{"publication":"A","issue":"1","month":12}]',"json")
    with pytest.raises(ValueError):
        store.parse_import('[{"publication":"A","issue":"1","year":2025,"month":13}]',"json")


def test_duplicates_and_missing_mount(tmp_path):
    mount = tmp_path / "magazines"
    pub = mount / "Example"
    pub.mkdir(parents=True)
    (pub / "Example - 1.pdf").write_bytes(b"%PDF")
    with store.connect(tmp_path / "catalogue.db") as db:
        store.scan(db,mount,"")
        data = store.parse_import("publication,issue,year\nExample,1,2025\nexample,01,2026\n","csv")
        assert all(r["status"] == "Duplicate import" for r in store.plan_import(db,data))
        with pytest.raises(ValueError):
            store.scan(db,mount,"missing")
        assert len(store.catalogue(db,1)) == 1
