#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "pillow", "pillow-heif"]
# ///
"""Sort videos from sampled frames, and let the user keep, archive or delete each one.

  scan FOLDERS     index the videos (needs ffmpeg)
  sheets           draw frame sheets for videos without a verdict
  tasks            list open sheets
  instructions     print the instructions for agents
  record ID        store an agent's verdicts from standard input
  page             write a page where the user chooses keep, archive or delete
  choices FILE     load the choices that the page saved
  delete           list the videos that the user chose to delete; --apply deletes them

keep: organize.py copies it. archive: it stays where it is.
delete: the original files are removed, never without a choice by the user.
"""
import argparse
import csv
import hashlib
import html
import io
import json
import re
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

from PIL import Image, ImageDraw

import photos

VIDEO = {".mov", ".mp4", ".m4v", ".avi", ".3gp", ".mkv", ".webm"}
STILL = {".heic", ".jpg", ".jpeg", ".png"}
CATEGORIES = ("animals", "woodworking", "accidental", "other")
CHOICES = ("keep", "archive", "delete")
SUGGESTED = {"animals": "keep", "accidental": "delete"}
FRAMES, ROWS, SHORT = 6, 8, 10
# A longer accidental video may have sound worth keeping, so it is not suggested for deletion.
LONG_ACCIDENT = 20
SCHEMA = """
CREATE TABLE IF NOT EXISTS videos(
  hash TEXT PRIMARY KEY, paths TEXT, size INT, seconds REAL, taken TEXT,
  category TEXT, sure INT, name TEXT, choice TEXT);
CREATE TABLE IF NOT EXISTS video_sheets(
  id INTEGER PRIMARY KEY, items TEXT, done INT DEFAULT 0);
"""


def fingerprint(path):
    """Hash the size and both ends of a file: enough to match copies of a video."""
    size = path.stat().st_size
    with open(path, "rb") as file:
        data = file.read(65536)
        file.seek(max(0, size - 65536))
        data += file.read()
    return hashlib.blake2b(data + str(size).encode(), digest_size=16).hexdigest()


def probe(path):
    """Return (seconds, recording date), or None for a file that ffprobe can't read."""
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", str(path)],
                         capture_output=True, text=True).stdout
    try:
        info = json.loads(out)["format"]
        tags = info.get("tags", {})
        taken = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time") or ""
        return float(info["duration"]), taken[:10]
    except (KeyError, ValueError):
        return None


def scan(db, args):
    skipped, found, private = Counter(), {}, set()
    for root in args.folders:
        root = root.resolve()
        details = {}
        for file in root.rglob("Photo Details*.csv"):
            if not file.name.startswith("._"):
                with open(file, encoding="utf-8-sig") as text:
                    for row in csv.DictReader(text):
                        details[file.parent, row["imgName"]] = row
        files = [p for p in root.rglob("*") if p.is_file() and not p.name.startswith("._")]
        stills = {(p.parent, p.stem.lower()) for p in files if p.suffix.lower() in STILL}
        for path in sorted(files):
            if path.suffix.lower() not in VIDEO:
                continue
            row = details.get((path.parent, path.name))
            if (path.parent, path.stem.lower()) in stills:
                skipped["part of a Live Photo"] += 1
            elif details and row is None:
                skipped["hidden status unknown"] += 1
            elif row and (row.get("hidden") == "yes" or row.get("deleted") == "yes") \
                    or "Recently Deleted" in path.parts:
                skipped["hidden or already deleted"] += 1
                private.add(fingerprint(path))
            else:
                found.setdefault(fingerprint(path), []).append(str(path))
    found = {h: p for h, p in found.items() if h not in private}
    known = {h for h, in db.execute("SELECT hash FROM videos")}
    for h, paths in found.items():
        db.execute("UPDATE videos SET paths = ? WHERE hash = ?", (json.dumps(paths), h))
    new = [h for h in found if h not in known]
    with ThreadPoolExecutor(8) as pool:
        for h, info in zip(new, pool.map(lambda h: probe(found[h][0]), new)):
            if info is None:
                skipped["unreadable"] += 1
                continue
            db.execute("INSERT INTO videos(hash, paths, size, seconds, taken) VALUES(?,?,?,?,?)",
                       (h, json.dumps(found[h]), Path(found[h][0]).stat().st_size, *info))
    db.commit()
    print(f"{len(found)} different videos, {len(new)} new; skipped: {dict(skipped)}")


def frame(path, second):
    out = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{second:.2f}", "-i", path, "-frames:v", "1",
                          "-vf", "scale=240:200:force_original_aspect_ratio=decrease",
                          "-f", "image2pipe", "-c:v", "mjpeg", "-"], capture_output=True).stdout
    return Image.open(io.BytesIO(out)).convert("RGB") if out else None


def draw_strip(folder, h, path, seconds):
    """Save six frames of a video side by side, unless that was done before."""
    target = folder / f"{h}.jpg"
    if not target.exists():
        strip = Image.new("RGB", (1450, 200), "white")
        for n in range(FRAMES):
            image = frame(path, seconds * (n + 0.5) / FRAMES)
            if image:
                strip.paste(image, (n * 241 + 2, 0))
        partial = target.with_suffix(".partial")
        strip.save(partial, "JPEG", quality=85)
        partial.replace(target)
    return target


def sheets(db, args):
    folder = args.state / "videos"
    folder.mkdir(exist_ok=True)
    waiting = {h for items, in db.execute("SELECT items FROM video_sheets WHERE NOT done")
               for h in json.loads(items)}
    todo = [r for r in db.execute("SELECT hash, paths, seconds FROM videos WHERE category IS NULL "
                                  "ORDER BY taken, paths") if r[0] not in waiting]
    with ThreadPoolExecutor(6) as pool:
        strips = list(pool.map(lambda r: draw_strip(folder, r[0], json.loads(r[1])[0], r[2]), todo))
    for start in range(0, len(todo), ROWS):
        rows = todo[start:start + ROWS]
        sheet = Image.new("RGB", (1450, len(rows) * 218), "white")
        draw = ImageDraw.Draw(sheet)
        for n, row in enumerate(rows):
            draw.text((4, n * 218 + 1), f"VIDEO {n + 1}   {row[2]:.0f} seconds", fill="red", font_size=13)
            sheet.paste(Image.open(strips[start + n]), (0, n * 218 + 17))
        task = db.execute("INSERT INTO video_sheets(items) VALUES(?)",
                          (json.dumps([r[0] for r in rows]),)).lastrowid
        sheet.save(folder / f"sheet-{task}.jpg", quality=85)
    db.commit()
    tasks(db, args)


def tasks(db, args):
    rows = db.execute("SELECT id, items FROM video_sheets WHERE NOT done ORDER BY id").fetchall()
    print(f"{len(rows)} open sheets")
    for task, items in rows:
        print(task, len(json.loads(items)), args.state / "videos" / f"sheet-{task}.jpg")


def instructions(db, args):
    print((photos.HERE / "video-reviewer.md").read_text())


def parse(text, count):
    """Return [(category, sure, name)] in row order, or raise ValueError."""
    rows = {}
    for line in filter(None, map(str.strip, text.splitlines())):
        match = re.fullmatch(r"(\d+)\|(\w+)\|(sure|unsure)\|([a-z0-9][a-z0-9 -]{2,69})", line)
        if not match or match[2] not in CATEGORIES or not 2 <= len(match[4].split()) <= 6:
            raise ValueError(f"not NUMBER|CATEGORY|sure or unsure|two to six lower case words: {line}")
        if int(match[1]) in rows:
            raise ValueError(f"video {match[1]} appears twice")
        rows[int(match[1])] = (match[2], match[3] == "sure", " ".join(match[4].split()))
    if set(rows) != set(range(1, count + 1)):
        raise ValueError(f"need exactly one line for each video 1 to {count}")
    return [rows[n] for n in sorted(rows)]


def record(db, args):

    row = db.execute("SELECT items FROM video_sheets WHERE id = ?", (args.task,)).fetchone()
    if not row:
        raise SystemExit(f"no sheet {args.task}")
    items = json.loads(row[0])
    try:
        verdicts = parse(sys.stdin.read(), len(items))
    except ValueError as error:
        raise SystemExit(f"nothing stored: {error}")
    db.executemany("UPDATE videos SET category = ?, sure = ?, name = ? WHERE hash = ?",
                   [(*v, h) for v, h in zip(verdicts, items)])
    db.execute("UPDATE video_sheets SET done = 1 WHERE id = ?", (args.task,))
    db.commit()
    print(f"stored {len(items)} verdicts for sheet {args.task}")


SECTIONS = (
    ("Accidental", lambda c, sure, s: c == "accidental"),
    ("Very short woodworking clips: false starts?", lambda c, sure, s: c == "woodworking" and s < SHORT),
    ("Animals, less certain", lambda c, sure, s: c == "animals" and not sure),
    ("Animals", lambda c, sure, s: c == "animals"),
    ("Other", lambda c, sure, s: c == "other"),
    ("Woodworking", lambda c, sure, s: True),
)

PAGE = """<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>Video review</title>
<style>
body{font:15px system-ui;margin:0 24px 80px;max-width:1150px}
header{position:sticky;top:0;background:#fff;padding:12px 0;border-bottom:1px solid #ccc;z-index:1}
img{width:100%;aspect-ratio:1450/200;display:block;background:#eee}
article{margin:14px 0;padding:8px;border-left:8px solid #999}
article[data-c=keep]{border-color:#2a8a3e}article[data-c=delete]{border-color:#c62828;background:#fdecec}
label{margin-right:14px;cursor:pointer}button{font:inherit;margin-right:6px;padding:4px 10px}
.meta{color:#555}h2{margin-top:36px}
</style>
<header><b id="sum"></b> <button id="save">Download choices</button></header>
<p><b>Keep</b> copies the video to organized_photos. <b>Archive</b> leaves it where it is.
<b>Delete</b> removes the original file for good, after you confirm the final list in the chat.
Click a name to play the video.</p>
BODY
<script>
const key='video-choices',A=[...document.querySelectorAll('article')];
let saved=JSON.parse(localStorage.getItem(key)||'{}');
function set(a,c){a.dataset.c=c;a.querySelector(`input[value=${c}]`).checked=true}
function sum(){const n={keep:[0,0],archive:[0,0],delete:[0,0]};
 A.forEach(a=>{n[a.dataset.c][0]++;n[a.dataset.c][1]+=+a.dataset.size});
 document.getElementById('sum').textContent=Object.entries(n).map(([k,v])=>`${k} ${v[0]} (${(v[1]/1e9).toFixed(1)} GB)`).join('  ·  ')}
function store(a){saved[a.id]=a.dataset.c;localStorage.setItem(key,JSON.stringify(saved))}
A.forEach(a=>{if(saved[a.id])set(a,saved[a.id]);
 a.addEventListener('change',e=>{set(a,e.target.value);store(a);sum()})});
document.querySelectorAll('[data-all]').forEach(b=>b.onclick=()=>{
 b.closest('section').querySelectorAll('article').forEach(a=>{set(a,b.dataset.all);store(a)});sum()});
document.getElementById('save').onclick=()=>{const l=document.createElement('a');
 l.href=URL.createObjectURL(new Blob([JSON.stringify(Object.fromEntries(A.map(a=>[a.id,a.dataset.c])))],{type:'application/json'}));
 l.download='video-choices.json';l.click()};
sum();
</script></html>"""


def page(db, args):
    groups = {title: [] for title, _ in SECTIONS}
    for row in db.execute("SELECT hash, paths, size, seconds, taken, category, sure, name, choice "
                          "FROM videos WHERE category IS NOT NULL ORDER BY taken, paths"):
        title = next(t for t, test in SECTIONS if test(row[5], row[6], row[3]))
        groups[title].append(row)
    body = []
    for title, rows in groups.items():
        if not rows:
            continue
        buttons = "".join(f'<button data-all="{c}">{c} all</button>' for c in CHOICES)
        body.append(f"<section><h2>{title} ({len(rows)})</h2><p>{buttons}</p>")
        for h, paths, size, seconds, taken, category, sure, name, choice in rows:
            paths = json.loads(paths)
            listen = category == "accidental" and seconds >= LONG_ACCIDENT
            chosen = choice or ("archive" if listen else SUGGESTED.get(category, "archive"))
            radios = "".join(
                f'<label><input type="radio" name="{h}" value="{c}"{" checked" if c == chosen else ""}> {c}</label>'
                for c in CHOICES)
            note = ("" if sure else " · unsure") + (" · <b>listen first</b>" if listen else "")
            copies = f" · {len(paths)} copies" if len(paths) > 1 else ""
            body.append(
                f'<article id="{h}" data-c="{chosen}" data-size="{size * len(paths)}">{radios}'
                f'<a target="_blank" href="file://{quote(paths[0])}">{html.escape(name)}</a> '
                f'<span class="meta">{taken} · {int(seconds // 60)}:{int(seconds % 60):02} · '
                f'{size / 1e6:.0f} MB · {html.escape(Path(paths[0]).name)}{copies}{note}</span>'
                f'<img loading="lazy" alt="" src="videos/{h}.jpg"></article>')
        body.append("</section>")
    target = args.state / "video-review.html"
    target.write_text(PAGE.replace("BODY", "\n".join(body)))
    print(target, {t: len(r) for t, r in groups.items()})


def choices(db, args):
    chosen = json.loads(args.file.read_text())
    known = {h for h, in db.execute("SELECT hash FROM videos")}
    if not set(chosen) <= known or not set(chosen.values()) <= set(CHOICES):
        raise SystemExit("nothing stored: the file has unknown videos or choices")
    db.executemany("UPDATE videos SET choice = ? WHERE hash = ?", [(c, h) for h, c in chosen.items()])
    db.commit()
    print(f"stored {len(chosen)} choices: {dict(Counter(chosen.values()))}")


def delete(db, args):
    rows = [(h, Path(p), name) for h, paths, name in db.execute(
        "SELECT hash, paths, name FROM videos WHERE choice = 'delete' ORDER BY taken")
        for p in json.loads(paths) if Path(p).exists()]
    for _, path, name in rows:
        print(f"{path.stat().st_size / 1e6:7.1f} MB  {name}  {path}")
    print(f"{len(rows)} files, {sum(p.stat().st_size for _, p, _ in rows) / 1e9:.2f} GB")
    if not args.apply:
        print("list only: nothing was deleted")
        return
    if args.files != len(rows):
        raise SystemExit(f"nothing deleted: pass --files {len(rows)} after the user confirmed this list")
    changed = [p for h, p, _ in rows if fingerprint(p) != h]
    if changed:
        raise SystemExit(f"nothing deleted: these files changed since the scan: {changed}")
    with open(args.state / "deleted-videos.csv", "a", newline="") as file:
        log = csv.writer(file)
        for h, path, name in rows:
            log.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), h, path.stat().st_size, name, path])
            file.flush()
            path.unlink()
    print(f"deleted {len(rows)} files; log: {args.state / 'deleted-videos.csv'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--state", type=Path, default=Path.home() / ".photoorganizer")
    commands = parser.add_subparsers(required=True)
    for run in (scan, sheets, tasks, instructions, record, page, choices, delete):
        p = commands.add_parser(run.__name__)
        p.set_defaults(run=run)
        if run is scan:
            p.add_argument("folders", type=Path, nargs="+")
        elif run is record:
            p.add_argument("task", type=int)
        elif run is choices:
            p.add_argument("file", type=Path)
        elif run is delete:
            p.add_argument("--apply", action="store_true")
            p.add_argument("--files", type=int, help="number of files the user confirmed")
    args = parser.parse_args()
    db = photos.open_index(args.state)
    db.executescript(SCHEMA)
    args.run(db, args)


if __name__ == "__main__":
    main()
