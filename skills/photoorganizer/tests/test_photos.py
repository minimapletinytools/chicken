# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "pytest"]
# ///
"""Test the index and grouping in photos.py. Run: uv run --script tests/test_photos.py"""
import json
import sys
from argparse import Namespace
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import photos


@pytest.fixture
def db(tmp_path):
    return photos.open_index(tmp_path / "state")


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "export" / "Photos"
    folder.mkdir(parents=True)
    for name in ("a.jpg", "b.HEIC", "._a.jpg", "clip.mov"):
        (folder / name).write_bytes(name.encode())
    return folder


def scan(db, folder):
    photos.scan(db, Namespace(folders=[folder.parent]))


def record(db, h, vector=(0, 0), taken="2025:01:01 10:00:00", score=0.5, labels=None):
    db.execute("INSERT INTO analysis VALUES(?,?,NULL,1,1,?,?,0,0,NULL,?,?)", (
        h, photos.ANALYSIS_VERSION, taken, score, json.dumps(labels or {}),
        np.array(vector, np.float32).tobytes()))


def test_rescan_only_queues_new_photos(db, folder):
    scan(db, folder)
    assert {Path(p).name for p in photos.pending(db)} == {"a.jpg", "b.HEIC"}
    for h in photos.pending(db).values():
        record(db, h)
    (folder / "a.jpg").rename(folder / "moved.jpg")
    (folder / "new.jpg").write_bytes(b"new")
    scan(db, folder)
    assert [Path(p).name for p in photos.pending(db)] == ["new.jpg"]
    assert db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 3


def test_scan_reads_icloud_flags(db, folder):
    (folder / "Photo Details.csv").write_text(
        "imgName,favorite,hidden,deleted,originalCreationDate\n"
        'a.jpg,yes,yes,no,"Sunday May 4,2025 11:41 PM GMT"\n')
    scan(db, folder)
    assert db.execute("SELECT favorite, hidden, trashed, created FROM files "
                      "WHERE path LIKE '%/a.jpg'").fetchone() == (1, 1, 0, "2025-05-04T23:41:00")


def test_group_ranks_similar_shots_and_skips_text(db, folder):
    for name in "cdefg":
        (folder / f"{name}.jpg").write_bytes(name.encode())
    scan(db, folder)
    h = {Path(p).stem: v for p, v in photos.pending(db).items()}
    record(db, h["a"], score=0.1)
    record(db, h["b"], score=0.9, taken="2025:01:01 10:00:05")
    record(db, h["c"], vector=(5, 5), taken="2025:01:01 10:00:06")
    record(db, h["d"], taken="2025:01:02 10:00:00")
    record(db, h["e"], labels={"document": 0.9})
    photos.group(db, Namespace(gap=120, distance=0.6, lookback=5))
    rows = {k: (g, r) for k, g, r in db.execute("SELECT * FROM groups")}
    assert rows[h["a"]][0] == rows[h["b"]][0]
    assert (rows[h["b"]][1], rows[h["a"]][1]) == (0, 1)
    assert len({rows[h[k]][0] for k in "bcd"}) == 3
    assert h["e"] not in rows


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
