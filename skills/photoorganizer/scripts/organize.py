#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "pillow", "pillow-heif"]
# ///
"""Copy photos to DESTINATION/keep/<category>/ and DESTINATION/archive/<category>/.

Prints a preview unless --apply is given. Never changes the source folders.
Videos that the user chose to keep go to DESTINATION/videos/<category>/.
Stickers go to DESTINATION/stickers/<set>/ whatever their verdict.
Photos with the verdict "delete" are left out and stay in the source folders.
Run it again after verdicts change: it copies what is missing, and moves or
removes copies that it made itself.
"""
import argparse
import filecmp
import json
import os
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path

import photos
import review
import videos

SCHEMA = """
CREATE TABLE IF NOT EXISTS copies(source TEXT, destination TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS stickers(source TEXT PRIMARY KEY, name TEXT);
"""


def load_stickers(db, file):
    """Replace the stored sticker sets with the ones in a JSON file {set: [paths]}."""
    sets = json.loads(file.read_text())
    rows = [(path, name) for name, paths in sets.items() for path in paths]
    for path, name in rows:
        if not Path(path).is_file():
            raise SystemExit(f"no such file: {path}")
        if "/" in name or name.startswith("."):
            raise SystemExit(f"not usable as a folder name: {name}")
    db.execute("DELETE FROM stickers")
    db.executemany("INSERT INTO stickers VALUES(?,?)", rows)
    db.commit()


def wanted(db, destination):
    """Return {destination path: source path} for the kept and archived photos.

    Similar shots share a category, a date and a description, so they sort next
    to each other. Live Photo videos go with their photo.
    """
    found, groups = review.load(db)
    stickers = db.execute("SELECT source, name FROM stickers ORDER BY source").fetchall()
    hashes = dict(db.execute("SELECT path, hash FROM files"))
    moved = {hashes[s] for s, _ in stickers if s in hashes}
    verdicts = {h: v for h, v in review.final(db).items()
                if h in found and h not in moved and v[2] in ("keep", "archive")}
    names = dict(db.execute("SELECT hash, name FROM names"))
    paths, dates = {}, {}
    for path, h, taken, created in db.execute("""
            SELECT f.path, f.hash, a.taken, f.created FROM files f
            JOIN analysis a ON a.hash = f.hash ORDER BY f.path"""):
        if h in verdicts:
            path = Path(path)
            # The full library is in "Photos"; other export folders repeat it.
            if h not in paths or (path.parent.name == "Photos" and paths[h].parent.name != "Photos"):
                paths[h] = path
            dates[h] = photos.timestamp(taken, created)

    category = {h: v[3] for h, v in verdicts.items()}
    for members in groups.values():
        members = [h for h in members if h in verdicts]
        if not members:
            continue
        lead = min(members, key=lambda h: verdicts[h][2] != "keep")
        shared = next((names[h] for h in groups[found[lead]["group"]] if h in names), None)
        known = [dates[h] for h in members if dates[h] is not None]
        for h in members:
            if shared:
                names[h] = shared
            if known:
                dates[h] = min(known)
            # A category that the user chose for one photo stays.
            if verdicts[h][0] != "user":
                category[h] = category[lead]

    result, used = {}, set()
    for h, source in sorted(paths.items()):
        parts = [names.get(h, category[h]), source.stem]
        if dates[h] is not None:
            parts.insert(0, f"{datetime.fromtimestamp(dates[h]):%Y-%m-%d}")
        stem = " ".join(parts)
        folder = destination / verdicts[h][2] / category[h]
        # exFAT ignores case, so compare names in lower case.
        if (folder, stem.lower()) in used:
            stem = f"{stem} {h[:6]}"
        used.add((folder, stem.lower()))
        for file in (source, review.live_video(source)):
            if file:
                result[folder / (stem + file.suffix)] = file
    for source, name in stickers:
        source = Path(source)
        folder, stem, number = destination / "stickers" / name, source.stem, 2
        while (folder, (stem + source.suffix).lower()) in used:
            stem, number = f"{source.stem} {number}", number + 1
        used.add((folder, (stem + source.suffix).lower()))
        result[folder / (stem + source.suffix)] = source
    for h, sources, taken, category, name in db.execute(
            "SELECT hash, paths, taken, category, name FROM videos WHERE choice = 'keep' ORDER BY paths"):
        source = Path(json.loads(sources)[0])
        stem = " ".join(filter(None, (taken, name, source.stem)))
        target = destination / "videos" / category / (stem + source.suffix)
        if target in result:
            target = target.with_name(f"{stem} {h[:6]}{source.suffix}")
        result[target] = source
    return result


def copy_verified(source, target):
    """Copy a file, compare every byte, and only then give it its final name."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    with open(source, "rb") as a, open(partial, "wb") as b:
        shutil.copyfileobj(a, b, 1 << 20)
        b.flush()
        os.fsync(b.fileno())
    filecmp.clear_cache()
    if not filecmp.cmp(source, partial, shallow=False):
        partial.unlink()
        raise SystemExit(f"copy differs from the original: {source}")
    shutil.copystat(source, partial)
    os.replace(partial, target)


def same_size(source, target):
    return target.exists() and target.stat().st_size == source.stat().st_size


def organize(db, args):
    destination = args.destination.resolve()
    for root, in db.execute("SELECT DISTINCT root FROM files"):
        if destination == Path(root) or Path(root) in destination.parents:
            raise SystemExit(f"{destination} is inside the source folder {root}")
    review.settle(db)
    plan = wanted(db, destination)
    ours = {Path(d): Path(s) for d, s in db.execute("SELECT destination, source FROM copies")
            if destination in Path(d).parents}
    todo = {t: s for t, s in plan.items() if not (ours.get(t) == s and same_size(s, t))}
    outdated = [t for t, s in ours.items() if plan.get(t) != s and t.exists()]
    blocked = [t for t in todo if t.exists() and t not in ours]
    size = sum(s.stat().st_size for s in todo.values())

    print(f"destination: {destination}")
    for category, count in sorted(Counter(f"{t.parent.parent.name}/{t.parent.name}" for t in plan).items()):
        print(f"  {count:5} files in {category}")
    print(f"to copy: {len(todo)} files, {size / 1e9:.2f} GB; already there: {len(plan) - len(todo)}; "
          f"outdated copies to remove: {len(outdated)}")
    if blocked:
        raise SystemExit(f"{len(blocked)} files that this script did not make are in the way, "
                         f"such as {blocked[0]}")
    existing = next(p for p in (destination, *destination.parents) if p.exists())
    if size * 1.02 > shutil.disk_usage(existing).free:
        raise SystemExit("not enough free space")
    if not args.apply:
        print("preview only: nothing was copied")
        return

    # Remove a copy only while its original still exists with the same bytes.
    for target in outdated:
        source = ours[target]
        if source.exists() and filecmp.cmp(source, target, shallow=False):
            target.unlink()
            db.execute("DELETE FROM copies WHERE destination = ?", (str(target),))
        else:
            print(f"left in place, original missing or different: {target}")
            todo.pop(target, None)
    db.commit()
    for number, (target, source) in enumerate(todo.items(), 1):
        copy_verified(source, target)
        db.execute("INSERT OR REPLACE INTO copies VALUES(?,?)", (str(source), str(target)))
        db.commit()
        if number % 200 == 0:
            print(f"{number}/{len(todo)}", flush=True)
    print(f"copied and verified {len(todo)} files")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--apply", action="store_true", help="copy instead of printing a preview")
    parser.add_argument("--stickers", type=Path, help="JSON file {set: [paths]} to load first")
    parser.add_argument("--state", type=Path, default=Path.home() / ".photoorganizer")
    args = parser.parse_args()
    db = photos.open_index(args.state)
    db.executescript(review.SCHEMA + videos.SCHEMA + SCHEMA)
    if args.stickers:
        load_stickers(db, args.stickers)
    organize(db, args)


if __name__ == "__main__":
    main()
