# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "pillow", "pillow-heif", "pytest"]
# ///
"""Test the agent review in review.py. Run: uv run --script tests/test_review.py"""
import io
import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import photos
import review


@pytest.fixture
def db(tmp_path):
    db = photos.open_index(tmp_path)
    db.executescript(review.SCHEMA)

    def add(h, group=None, rank=0, hidden=0, score=0.5, labels=None, utility=1):
        path = tmp_path / f"{h}.jpg"
        Image.new("RGB", (60, 40), "red").save(path)
        db.execute("INSERT INTO files VALUES(?,'',1,1,?,0,?,0,NULL)", (str(path), h, hidden))
        db.execute("INSERT INTO analysis VALUES(?,1,NULL,1,1,NULL,?,?,0,NULL,?,NULL)",
                   (h, score, utility, json.dumps(labels or {})))
        if group is not None:
            db.execute("INSERT INTO groups VALUES(?,?,?)", (h, group, rank))
    add("single")
    add("secret", hidden=1)
    add("doc", labels={"document": 0.9})
    add("cat", labels={"cat": 0.9}, utility=0)
    for i in range(8):
        add(f"g{i}", group=1, rank=i)
    return db


def run(db, tmp_path, monkeypatch, task, text):
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))
    review.record(db, Namespace(task=task, state=tmp_path))


def test_plan_queues_only_unsettled_visible_photos(db, tmp_path):
    args = Namespace(state=tmp_path, trial=None)
    review.plan(db, args)
    rows = db.execute("SELECT kind, items, rest FROM tasks ORDER BY id").fetchall()
    assert [(k, sorted(json.loads(i))) for k, i, _ in rows] == [
        ("single", ["doc", "single"]), ("group", ["g0", "g1", "g2", "g3", "g5", "g6"])]
    assert json.loads(rows[1][2]) == ["g4", "g7"]
    assert review.final(db)["cat"][2:4] == ("keep", "pets")
    assert "secret" not in review.final(db)
    review.plan(db, args)
    assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 2


def test_verdicts_escalate_and_user_wins(db, tmp_path, monkeypatch):
    review.plan(db, Namespace(state=tmp_path, trial=None))
    with pytest.raises(SystemExit):
        run(db, tmp_path, monkeypatch, 2, "1 keep food")
    with pytest.raises(SystemExit):
        run(db, tmp_path, monkeypatch, 2, "\n".join(f"{i} archive food" for i in range(1, 7)))
    run(db, tmp_path, monkeypatch, 1, "1 unsure other too small\n2 unsure other too small")
    review.second(db, Namespace(state=tmp_path))
    run(db, tmp_path, monkeypatch, 3, "1 delete accidental floor\n2 delete accidental floor")
    assert review.final(db)["single"][2] == "delete"
    edits = tmp_path / "edits.json"
    edits.write_text('{"single": {"decision": "keep", "category": "home"}}')
    review.correct(db, Namespace(file=edits))
    assert review.final(db)["single"][:3] == ("user", None, "keep")


def test_settle_checks_duplicates_by_distance(db):
    vectors = {"g0": 0.0, "g1": 0.1, "g2": 0.4, "g3": 0.1, "g4": 0.4}
    for h, x in vectors.items():
        db.execute("UPDATE analysis SET print = ? WHERE hash = ?",
                   (review.np.array([x, 0], review.np.float32).tobytes(), h))
    db.execute("DELETE FROM groups WHERE hash IN ('g5', 'g6', 'g7')")
    review.save(db, "g0", "agent", 1, "keep", "pets")
    for h in ("g1", "g2"):
        review.save(db, h, "agent", 1, "delete", "duplicate", "same pose")
    for h in ("g3", "g4"):
        review.save(db, h, "agent", 1, "archive", "pets", review.NOT_SHORTLISTED)
    review.settle(db)
    result = {h: v[2:4] for h, v in review.final(db).items()}
    assert result["g1"] == result["g3"] == ("delete", "duplicate")
    assert result["g2"] == result["g4"] == ("archive", "pets")


def test_deletion_list_covers_copies_and_live_videos(db, tmp_path):
    def file(name, h, content, trashed=0, favorite=0):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(content)
        db.execute("INSERT INTO files VALUES(?,'',1,1,?,?,0,?,NULL)", (str(path), h, favorite, trashed))
    file("Photos/x.HEIC", "x", b"same")
    file("Albums/x.HEIC", "x", b"same")
    file("Photos/y.HEIC", "y", b"one")
    file("Albums/y.HEIC", "y", b"two")
    file("Recently Deleted/z.HEIC", "z", b"z", trashed=1)
    file("Photos/s.HEIC", "s", b"s")
    file("Photos/fav.HEIC", "fav", b"f", favorite=1)
    (tmp_path / "Photos/s.MOV").write_bytes(b"video")
    for h in ("s", "fav"):
        review.save(db, h, "agent", 1, "delete", "accidental", "floor")
    review.deletions(db, Namespace(state=tmp_path))
    listed = {str(Path(line.split(",")[0]).relative_to(tmp_path))
              for line in (tmp_path / "deletion-list.csv").read_text().splitlines()[1:]}
    assert listed == {"Albums/x.HEIC", "Recently Deleted/z.HEIC", "Photos/s.HEIC", "Photos/s.MOV"}


@pytest.mark.parametrize("text", [
    "1 keep food\n1 keep food", "1 maybe food", "1 delete food old", "1 delete documents old", "1 delete memes joke", "1 delete screenshots", "2 keep food"])
def test_parse_rejects_bad_lines(text):
    with pytest.raises(ValueError):
        review.parse(text, 1)


def test_names_cover_singles_and_one_shot_per_group(db, tmp_path, monkeypatch):
    for h in ("single", "g1", "g2"):
        review.save(db, h, "agent", 1, "archive" if h == "g1" else "keep", "pets")
    review.name(db, Namespace(state=tmp_path))
    task, items = db.execute("SELECT id, items FROM tasks WHERE kind = 'name'").fetchone()
    assert sorted(json.loads(items)) == ["g2", "single"]
    with pytest.raises(SystemExit):
        run(db, tmp_path, monkeypatch, task, "1 Cat/dog here\n2 black cat")
    run(db, tmp_path, monkeypatch, task, "1 grey cat\n2 black cat on chair")
    assert db.execute("SELECT COUNT(*) FROM names").fetchone()[0] == 2


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
