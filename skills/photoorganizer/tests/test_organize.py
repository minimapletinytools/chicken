# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "pillow", "pillow-heif", "pytest"]
# ///
"""Test the copy step in organize.py. Run: uv run --script tests/test_organize.py"""
import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import organize
import photos
import review
import videos


@pytest.fixture
def setup(tmp_path):
    db = photos.open_index(tmp_path / "state")
    db.executescript(review.SCHEMA + videos.SCHEMA + organize.SCHEMA)
    root = tmp_path / "export"

    def add(name, h, decision, category="pets", hidden=0):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
        db.execute("INSERT INTO files VALUES(?,?,1,1,?,0,?,0,NULL)", (str(path), str(root), h, hidden))
        db.execute("INSERT INTO analysis VALUES(?,1,NULL,1,1,'2025:05:04 10:00:00',0,0,0,NULL,'{}',NULL)", (h,))
        review.save(db, h, "agent", 1, decision, category)
    add("Part 1/Photos/IMG_1.HEIC", "aaaaaaaa", "keep")
    (root / "Part 1/Photos/IMG_1.MOV").write_bytes(b"live")
    add("Part 2/Photos/IMG_1.HEIC", "bbbbbbbb", "keep")
    add("Part 1/Photos/IMG_2.HEIC", "cccccccc", "archive")
    add("Part 1/Photos/IMG_3.HEIC", "dddddddd", "keep", hidden=1)
    db.executemany("INSERT INTO names VALUES(?,?)", [
        ("aaaaaaaa", "black cat"), ("bbbbbbbb", "black cat"), ("cccccccc", "grey cat")])
    return db, root, tmp_path / "organized"


def run(db, out, apply=True):
    organize.organize(db, Namespace(destination=out, apply=apply))
    return sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file())


ARCHIVED = "archive/pets/2025-05-04 grey cat IMG_2.HEIC"
COPIES = [ARCHIVED, "keep/pets/2025-05-04 black cat IMG_1 bbbbbb.HEIC",
          "keep/pets/2025-05-04 black cat IMG_1.HEIC", "keep/pets/2025-05-04 black cat IMG_1.MOV"]


def test_preview_copies_nothing(setup):
    db, _, out = setup
    assert run(db, out, apply=False) == [] and not out.exists()


def test_copies_keepers_and_live_videos_and_resumes(setup):
    db, root, out = setup
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert run(db, out) == COPIES
    assert (out / COPIES[1]).read_bytes() == b"Part 2/Photos/IMG_1.HEIC"
    (out / COPIES[2]).unlink()
    assert run(db, out) == COPIES
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


def test_changed_verdicts_move_and_remove_copies(setup):
    db, _, out = setup
    run(db, out)
    review.save(db, "aaaaaaaa", "user", None, "keep", "home")
    review.save(db, "bbbbbbbb", "user", None, "delete", "pets")
    assert run(db, out) == [ARCHIVED, "keep/home/2025-05-04 black cat IMG_1.HEIC",
                            "keep/home/2025-05-04 black cat IMG_1.MOV"]


def test_similar_shots_share_name_date_and_category(setup):
    db, _, out = setup
    db.execute("INSERT INTO groups VALUES('aaaaaaaa', 1, 0), ('cccccccc', 1, 1)")
    db.execute("DELETE FROM names WHERE hash = 'cccccccc'")
    db.execute("UPDATE analysis SET taken = '2025:05:05 00:01:00' WHERE hash = 'cccccccc'")
    review.save(db, "cccccccc", "agent", 1, "archive", "home")
    assert "archive/pets/2025-05-04 black cat IMG_2.HEIC" in run(db, out)


def test_keeps_the_only_copy_when_the_original_is_gone(setup):
    db, root, out = setup
    run(db, out)
    review.save(db, "bbbbbbbb", "user", None, "delete", "pets")
    (root / "Part 2/Photos/IMG_1.HEIC").unlink()
    assert COPIES[1] in run(db, out)


def test_refuses_foreign_files_and_source_folders(setup):
    db, root, out = setup
    (out / "keep/pets").mkdir(parents=True)
    (out / COPIES[2]).write_bytes(b"mine")
    with pytest.raises(SystemExit):
        run(db, out)
    assert (out / COPIES[2]).read_bytes() == b"mine"
    with pytest.raises(SystemExit):
        run(db, root / "organized")


def test_stickers_go_to_their_set_and_leave_keep(setup, tmp_path):
    db, root, out = setup
    run(db, out)
    for part in ("a", "b"):
        (root / part).mkdir()
        (root / part / "1.gif").write_bytes(part.encode())
    still = root / "Part 2/Photos/IMG_1.HEIC"
    file = tmp_path / "stickers.json"
    file.write_text(json.dumps({"frog": [str(root / "a/1.gif"), str(root / "b/1.gif"), str(still)]}))
    organize.load_stickers(db, file)
    files = run(db, out)
    assert [f for f in files if f.startswith("stickers")] == [
        "stickers/frog/1 2.gif", "stickers/frog/1.gif", "stickers/frog/IMG_1.HEIC"]
    assert COPIES[1] not in files and still.exists()


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
