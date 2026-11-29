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


def test_inline_edits_atomic_and_preserved(tmp_path):
    mount = tmp_path / "magazines"
    pub = mount / "Example"
    pub.mkdir(parents=True)
    for name in ["Example - 1.pdf", "Example - 2.pdf"]:
        (pub / name).write_bytes(b"%PDF")
    with store.connect(tmp_path / "catalogue.db") as db:
        store.scan(db, mount, "")
        fields = ("publication", "issue", "year", "month", "label", "source")
        rows = store.catalogue(db, 1)
        def edit(row, **changes):
            original = {field: row[field] for field in fields}
            return {**original, "id":row["id"], "original":original, **changes}
        first = edit(rows[0], year=2025, month=4, label="Spring")
        bad = edit(rows[1], year=2025, month=14)
        with pytest.raises(ValueError):
            store.edit_issues(db, [first, bad])
        assert all(r["year"] is None for r in store.catalogue(db, 1))
        valid = edit(rows[1], publication="Renamed", issue="Special", year=2024, month=12)
        result, count = store.edit_issues(db, [first, valid])
        assert count == 2 and all(r["source"] == "manual" for r in result)
        store.scan(db, mount, "")
        saved = {r["id"]: r for r in store.catalogue(db, 1)}
        assert saved[rows[1]["id"]]["publication"] == "Renamed"
        assert saved[rows[0]["id"]]["label"] == "Spring"
        with pytest.raises(ValueError):
            store.edit_issues(db, [first])
        current = saved[rows[0]["id"]]
        assert store.edit_issues(db, [edit(current)])[1] == 0

def test_issue_title():
    base = dict(publication="Example", issue="42", year=2026, month=12, label="Christmas")
    assert store.issue_title(base) == "Example Christmas 2026"
    assert store.issue_title(dict(base, label="Christmas 2026")) == "Example Christmas 2026"
    assert store.issue_title(dict(base, label="")) == "Example December 2026"
    assert store.issue_title(dict(base, label="", month=None, year=None)) == "Example — 42"
    assert store.issue_title(dict(base, label="", month=None)) == "Example 42 (2026)"

def test_issue_progress():
    assert store.issue_progress(None, None) is None
    assert store.issue_progress(1, 0) is None
    assert store.issue_progress(5, 4) is None
    assert store.issue_progress(1, 132) == 1
    assert store.issue_progress(66, 132) == 50
    assert store.issue_progress(131, 132) == 99
    assert store.issue_progress(132, 132) == 100
