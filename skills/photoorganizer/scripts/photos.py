#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy"]
# ///
"""Index photo folders, score the photos offline and group similar shots.

Only reads the photo folders. All results go to a SQLite index in --state, so
every command can be stopped and run again.
"""
import argparse
import base64
import csv
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
PHOTO_EXTENSIONS = {".heic", ".heif", ".jpg", ".jpeg", ".png", ".webp", ".avif", ".tif", ".tiff", ".dng"}
# Raise this number when analyze.swift changes its output, to redo every photo.
ANALYSIS_VERSION = 1
# Vision labels for pictures of text. Two pages of a book look alike but are
# not two takes of one shot, so these photos stay out of the groups.
TEXT_LABELS = ("document", "printed_page", "screenshot", "handwriting")

SCHEMA = """
CREATE TABLE IF NOT EXISTS files(
  path TEXT PRIMARY KEY, root TEXT, size INT, mtime REAL, hash TEXT,
  favorite INT, hidden INT, trashed INT, created TEXT);
CREATE INDEX IF NOT EXISTS files_hash ON files(hash);
CREATE TABLE IF NOT EXISTS analysis(
  hash TEXT PRIMARY KEY, version INT, error TEXT, width INT, height INT,
  taken TEXT, aesthetic REAL, utility INT, faces INT, face_quality REAL,
  labels TEXT, print BLOB);
CREATE TABLE IF NOT EXISTS groups(hash TEXT PRIMARY KEY, group_id INT, rank INT);
"""


def open_index(state):
    state.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(state / "index.sqlite")
    db.executescript(SCHEMA)
    return db


def icloud_flags(root):
    """Return {(export part, file name): CSV row} from iCloud "Photo Details" files."""
    flags = {}
    for path in root.rglob("Photo Details*.csv"):
        if path.name.startswith("._"):
            continue
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                flags[(path.parent.parent, row["imgName"])] = row
    return flags


def icloud_date(text):
    try:
        return datetime.strptime(text, "%A %B %d,%Y %I:%M %p GMT").isoformat()
    except (TypeError, ValueError):
        return None


def content_hash(path, size):
    """Return an ID from the file size and the first and last 64 KB.

    Reading whole files takes minutes on a USB drive. Compare the full bytes
    before treating two files with the same ID as copies to delete.
    """
    digest = hashlib.blake2b(str(size).encode(), digest_size=16)
    with open(path, "rb") as f:
        digest.update(f.read(1 << 16))
        f.seek(max(0, size - (1 << 16)))
        digest.update(f.read(1 << 16))
    return digest.hexdigest()


def scan(db, args):
    for root in args.folders:
        root = root.resolve()
        if not root.is_dir():
            raise SystemExit(f"not a folder: {root}")
        known = {p: (s, m) for p, s, m in db.execute(
            "SELECT path, size, mtime FROM files WHERE root = ?", (str(root),))}
        flags = icloud_flags(root)
        seen, added = set(), 0
        for folder, _, names in os.walk(root):
            for name in names:
                path = Path(folder, name)
                # macOS writes "._" companion files on exFAT drives.
                if name.startswith("._") or path.suffix.lower() not in PHOTO_EXTENSIONS:
                    continue
                seen.add(str(path))
                stat = path.stat()
                if known.get(str(path)) == (stat.st_size, stat.st_mtime):
                    continue
                row = flags.get((path.parent.parent, name), {})
                db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?,?,?,?)", (
                    str(path), str(root), stat.st_size, stat.st_mtime, content_hash(path, stat.st_size),
                    row.get("favorite") == "yes", row.get("hidden") == "yes",
                    row.get("deleted") == "yes" or "Recently Deleted" in path.parts,
                    icloud_date(row.get("originalCreationDate"))))
                added += 1
                if added % 100 == 0:
                    db.commit()
        gone = known.keys() - seen
        db.executemany("DELETE FROM files WHERE path = ?", [(p,) for p in gone])
        db.commit()
        print(f"{root.name}: {len(seen)} photos, {added} new or changed, {len(gone)} gone")


def pending(db):
    """Return {path: hash} with one path for each photo content not analyzed yet."""
    return dict(db.execute("""
        SELECT MIN(f.path), f.hash FROM files f LEFT JOIN analysis a ON a.hash = f.hash
        WHERE a.hash IS NULL OR a.version != ? GROUP BY f.hash""", (ANALYSIS_VERSION,)))


def analyzer_binary(state):
    source, binary = HERE / "analyze.swift", state / "analyze"
    if not binary.exists() or binary.stat().st_mtime < source.stat().st_mtime:
        subprocess.run(["swiftc", "-O", source, "-o", binary], check=True)
    return binary


def analyze(db, args):
    todo = pending(db)
    paths = sorted(todo)[:args.limit]
    if not paths:
        print("nothing to analyze")
        return
    process = subprocess.Popen(
        [analyzer_binary(args.state), str(args.workers)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    # Write from a thread: a full output pipe would otherwise block both sides.
    def feed():
        try:
            process.stdin.write("\n".join(paths) + "\n")
            process.stdin.close()
        except BrokenPipeError:
            pass
    threading.Thread(target=feed, daemon=True).start()

    start, done, failed = time.time(), 0, 0
    try:
        for line in process.stdout:
            r = json.loads(line)
            db.execute("INSERT OR REPLACE INTO analysis VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
                todo[r["path"]], ANALYSIS_VERSION, r.get("error"), r.get("width"),
                r.get("height"), r.get("taken"), r.get("aesthetic"), r.get("utility"),
                r.get("faces"), r.get("face_quality"), json.dumps(r.get("labels", {})),
                base64.b64decode(r["print"]) if r.get("print") else None))
            done += 1
            failed += "error" in r
            if done % 25 == 0:
                db.commit()
            if done % 500 == 0:
                print(f"{done}/{len(paths)}, {done / (time.time() - start):.1f} photos/s", flush=True)
    except KeyboardInterrupt:
        print("paused; run analyze again to continue")
    finally:
        db.commit()
        process.terminate()
    seconds = time.time() - start
    print(f"analyzed {done} in {seconds:.0f} s ({done / seconds:.1f} photos/s), {failed} failed")


def timestamp(taken, created):
    """Return seconds for the EXIF date, else the iCloud date, else None."""
    if taken and re.match(r"\d{4}:\d\d:\d\d ", taken):
        try:
            return datetime.strptime(taken[:19], "%Y:%m:%d %H:%M:%S").timestamp()
        except ValueError:
            pass
    return datetime.fromisoformat(created).timestamp() if created else None


def group(db, args):
    """Group look-alikes taken close together and rank each group, best first."""
    rows = []
    for h, blob, taken, created, favorite, faces, quality, score, labels in db.execute("""
            SELECT a.hash, a.print, a.taken, MIN(f.created), MAX(f.favorite), a.faces,
                   a.face_quality, a.aesthetic, a.labels
            FROM analysis a JOIN files f ON f.hash = a.hash
            WHERE a.print IS NOT NULL GROUP BY a.hash"""):
        when = timestamp(taken, created)
        found = json.loads(labels)
        is_text = any(found.get(name, 0) >= 0.5 for name in TEXT_LABELS)
        if when is not None and not is_text:
            face = quality if faces and quality is not None else 0
            rows.append((when, h, np.frombuffer(blob, np.float32), (favorite, score + face)))
    rows.sort(key=lambda r: r[0])

    # Compare with the first photo of the group: comparing with the previous
    # photo would chain a slow pan into one group.
    groups = []
    for row in rows:
        for members in reversed(groups[-args.lookback:]):
            first = members[0]
            if (row[0] - members[-1][0] <= args.gap
                    and np.linalg.norm(row[2] - first[2]) <= args.distance):
                members.append(row)
                break
        else:
            groups.append([row])

    db.execute("DELETE FROM groups")
    for number, members in enumerate(groups):
        ranked = sorted(members, key=lambda r: r[3], reverse=True)
        db.executemany("INSERT INTO groups VALUES(?,?,?)",
                       [(m[1], number, rank) for rank, m in enumerate(ranked)])
    db.commit()
    multi = [len(g) for g in groups if len(g) > 1]
    print(f"{len(rows)} dated photos without text: {len(multi)} groups of similar shots hold "
          f"{sum(multi)} photos; {sum(multi) - len(multi)} are not the top pick")


def status(db, args):
    one = lambda sql: db.execute(sql).fetchone()[0]
    print("files indexed     ", one("SELECT COUNT(*) FROM files"))
    print("distinct photos   ", one("SELECT COUNT(DISTINCT hash) FROM files"))
    print("waiting to analyze", len(pending(db)))
    print("failed to decode  ", one("SELECT COUNT(*) FROM analysis WHERE error IS NOT NULL"))
    print("hidden in iCloud  ", one("SELECT COUNT(*) FROM files WHERE hidden"))
    print("deleted in iCloud ", one("SELECT COUNT(*) FROM files WHERE trashed"))
    print("utility images    ", one("SELECT COUNT(*) FROM analysis WHERE utility"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=Path.home() / ".photoorganizer",
                        help="folder for the index (default: %(default)s)")
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("scan", help="index new, changed and removed photos")
    p.add_argument("folders", type=Path, nargs="+")
    p.set_defaults(run=scan)
    p = commands.add_parser("analyze", help="score photos that have no result yet")
    p.add_argument("--limit", type=int)
    p.add_argument("--workers", type=int, default=6)
    p.set_defaults(run=analyze)
    p = commands.add_parser("group", help="group similar shots and rank them")
    p.add_argument("--gap", type=float, default=120, help="longest gap in seconds")
    p.add_argument("--distance", type=float, default=0.6, help="largest feature print distance")
    p.add_argument("--lookback", type=int, default=5, help="recent groups to compare with")
    p.set_defaults(run=group)
    commands.add_parser("status", help="show progress").set_defaults(run=status)
    args = parser.parse_args()
    args.run(open_index(args.state), args)


if __name__ == "__main__":
    main()
