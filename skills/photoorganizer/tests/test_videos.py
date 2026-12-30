# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "pillow", "pillow-heif", "pytest"]
# ///
"""Test videos.py with small generated clips. Run: uv run --script tests/test_videos.py"""
import io
import json
import subprocess
import sys
from argparse import Namespace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import organize
import photos
import review
import videos


def clip(path, color):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=64x48:d=1",
                    str(path)], check=True)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    root = tmp_path / "Photos"
    root.mkdir()
    for name, color in (("cat", "red"), ("floor", "blue"), ("secret", "green"), ("live", "white"), ("new", "gray")):
        clip(root / f"{name}.mov", color)
    (root / "live.heic").write_bytes(b"still")
    (root / "cat copy.mov").write_bytes((root / "cat.mov").read_bytes())
    (root / "Photo Details.csv").write_text(
        "imgName,hidden,deleted\ncat.mov,no,no\ncat copy.mov,no,no\nfloor.mov,no,no\nsecret.mov,yes,no\nlive.mov,no,no\n")
    state = tmp_path / "state"
    db = photos.open_index(state)
    db.executescript(review.SCHEMA + videos.SCHEMA + organize.SCHEMA)
    videos.scan(db, Namespace(folders=[root]))
    videos.sheets(db, Namespace(state=state))
    items = json.loads(db.execute("SELECT items FROM video_sheets").fetchone()[0])
    names = [Path(json.loads(db.execute("SELECT paths FROM videos WHERE hash = ?", (h,)).fetchone()[0])[0]).stem
             for h in items]
    text = "\n".join(f"{n}|{'accidental' if x == 'floor' else 'animals'}|sure|some video here"
                     for n, x in enumerate(names, 1))
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    videos.record(db, Namespace(task=1))
    return db, root, state, tmp_path


def choose(setup, **kinds):
    db, _, _, tmp = setup
    rows = db.execute("SELECT hash, category FROM videos").fetchall()
    (tmp / "c.json").write_text(json.dumps({h: kinds[c] for h, c in rows}))
    videos.choices(db, Namespace(file=tmp / "c.json"))


def remaining(root):
    return sorted(p.name for p in root.glob("*.mov"))


def test_scan_leaves_out_hidden_live_and_unknown(setup):
    db, *_ = setup
    paths = [json.loads(p) for p, in db.execute("SELECT paths FROM videos")]
    assert sorted(sorted(Path(x).stem for x in p) for p in paths) == [["cat", "cat copy"], ["floor"]]


def test_suggestions_never_delete(setup):
    db, root, state, _ = setup
    before = remaining(root)
    videos.page(db, Namespace(state=state))
    videos.delete(db, Namespace(state=state, apply=True, files=0))
    assert remaining(root) == before


def test_delete_needs_the_confirmed_number_and_unchanged_files(setup):
    db, root, state, _ = setup
    choose(setup, animals="delete", accidental="archive")
    before = remaining(root)
    videos.delete(db, Namespace(state=state, apply=False, files=None))
    with pytest.raises(SystemExit):
        videos.delete(db, Namespace(state=state, apply=True, files=1))
    original = (root / "cat.mov").read_bytes()
    (root / "cat.mov").write_bytes(b"other")
    with pytest.raises(SystemExit):
        videos.delete(db, Namespace(state=state, apply=True, files=2))
    assert remaining(root) == before
    (root / "cat.mov").write_bytes(original)
    videos.delete(db, Namespace(state=state, apply=True, files=2))
    assert remaining(root) == ["floor.mov", "live.mov", "new.mov", "secret.mov"]


def test_keep_is_copied(setup):
    db, _, _, tmp = setup
    choose(setup, animals="keep", accidental="delete")
    organize.organize(db, Namespace(destination=tmp / "out", apply=True))
    assert [p.name for p in (tmp / "out").rglob("*.mov")] in (["some video here cat.mov"], ["some video here cat copy.mov"])


def test_parse_rejects_bad_lines():
    for text in ("1|cats|sure|black cat", "1|animals|maybe|black cat", "1|animals|sure|Black Cat!", ""):
        with pytest.raises(ValueError):
            videos.parse(text, 1)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
