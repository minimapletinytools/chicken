#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "pillow", "pillow-heif"]
# ///
"""Send the photos that offline analysis cannot settle to agents as contact sheets.

Reads the index that photos.py builds and stores every verdict in it. Never
changes the photo folders and never makes a sheet of a hidden photo.
"""
import argparse
import csv
import filecmp
import html
import json
import os
import random
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pillow_heif
from PIL import Image, ImageDraw, ImageFont, ImageOps

import photos

pillow_heif.register_heif_opener()

DECISIONS = ("keep", "archive", "delete", "unsure")
CATEGORIES = ("people", "pets", "food", "nature", "projects", "home", "travel",
              "art", "memes", "screenshots", "documents", "shopping",
              "everyday", "duplicate", "accidental", "other")
# The owner's rules: the only decision an agent may give in these categories,
# besides "unsure". Agents may not delete photos in any other category.
FIXED_DECISIONS = {"screenshots": "delete", "shopping": "delete",
                   "everyday": "delete", "duplicate": "delete",
                   "accidental": "delete", "memes": "archive", "documents": "keep"}
# The largest feature print distance at which a shot that no agent saw counts as
# a duplicate of a kept shot in its group.
NEAR_DUPLICATE = 0.2
# The largest distance at which an agent may call a shot a duplicate. Shots
# further from every kept shot show another pose or angle.
MAX_DUPLICATE = 0.25
NOT_SHORTLISTED = "similar shot, not shortlisted"
# Later sources override earlier ones.
SOURCES = ("offline", "agent", "second", "user")
# Vision labels that name a category on their own.
CLEAR_LABELS = {"cat": "pets", "dog": "pets", "people": "people", "food": "food",
                "plant": "nature", "flower": "nature"}
# (tiles per sheet, columns, tile size in pixels) for each kind of task.
LAYOUT = {"single": (20, 5, 256), "group": (6, 3, 512), "second": (4, 2, 768), "name": (20, 5, 256)}
# The share of the single photos in a trial that comes from each route.
TRIAL_MIX = {"text": 20, "clear": 20, "category": 15, "maybe-text": 15, "low": 15, "value": 35}

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY, kind TEXT, items TEXT, rest TEXT, sheet TEXT, done INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS verdicts(
  hash TEXT, source TEXT, task INT, decision TEXT, category TEXT, note TEXT,
  PRIMARY KEY(hash, source));
CREATE TABLE IF NOT EXISTS names(hash TEXT PRIMARY KEY, name TEXT);
"""


def load(db):
    """Return ({hash: photo}, {group id: hashes, best first}) without hidden or deleted photos."""
    found = {}
    for h, path, labels, utility, score, group, rank in db.execute("""
            SELECT a.hash, MIN(f.path), a.labels, a.utility, a.aesthetic, g.group_id, g.rank
            FROM analysis a JOIN files f ON f.hash = a.hash LEFT JOIN groups g ON g.hash = a.hash
            WHERE a.error IS NULL AND a.hash NOT IN
              (SELECT hash FROM files WHERE hidden OR trashed)
            GROUP BY a.hash ORDER BY a.hash"""):
        found[h] = dict(path=path, labels=json.loads(labels), utility=utility,
                        score=score, group=group, rank=rank)
    groups = defaultdict(list)
    for h, p in found.items():
        if p["group"] is not None:
            groups[p["group"]].append(h)
    groups = {g: sorted(m, key=lambda h: found[h]["rank"]) for g, m in groups.items() if len(m) > 1}
    for h, p in found.items():
        p["route"] = "group" if p["group"] in groups else route(p)
    return found, groups


def route(photo):
    """Return the reason a photo without similar shots is settled offline or reviewed."""
    labels = photo["labels"]
    text = max(labels.get(name, 0) for name in photos.TEXT_LABELS)
    if text >= 0.8:
        return "text"
    if text >= 0.5:
        return "maybe-text"
    if photo["score"] < 0:
        return "low"
    if photo["utility"] or photo["score"] < 0.3:
        return "value"
    return "clear" if clear_category(photo) else "category"


def clear_category(photo):
    names = {c for label, c in CLEAR_LABELS.items() if photo["labels"].get(label, 0) >= 0.6}
    return names.pop() if len(names) == 1 else None


def shortlist(members):
    """Return the shots to show for a group: the top 4 plus 2 spread over the rest."""
    if len(members) <= 6:
        return members
    rest = members[4:]
    return members[:4] + [rest[len(rest) // 3], rest[2 * len(rest) // 3]]


def draw_sheet(db_paths, kind, hashes, out):
    _, columns, size = LAYOUT[kind]
    columns = min(columns, len(hashes))
    rows = -(-len(hashes) // columns)
    sheet = Image.new("RGB", (columns * size, rows * size), "white")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=22)
    for i, h in enumerate(hashes):
        x, y = i % columns * size, i // columns * size
        with Image.open(db_paths[h]) as image:
            image.draft("RGB", (size * 2, size * 2))
            tile = ImageOps.exif_transpose(image).convert("RGB")
        tile.thumbnail((size - 4, size - 4))
        sheet.paste(tile, (x, y))
        draw.rectangle((x, y, x + 34, y + 28), fill="black")
        draw.text((x + 4, y + 2), str(i + 1), fill="white", font=font)
    sheet.save(out, quality=88)


def add_tasks(db, state, specs, paths):
    """Draw a sheet for each (kind, hashes, remaining group members) and queue it."""
    # Drawing takes minutes: release the write lock so agents can record.
    db.commit()
    folder = state / "sheets"
    folder.mkdir(exist_ok=True)
    start = db.execute("SELECT COALESCE(MAX(id), 0) FROM tasks").fetchone()[0] + 1
    rows = [(start + i, kind, items, rest, folder / f"{start + i}-{kind}.jpg")
            for i, (kind, items, rest) in enumerate(specs)]
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda r: draw_sheet(paths, r[1], r[2], r[4]), rows))
    db.executemany("INSERT INTO tasks(id, kind, items, rest, sheet) VALUES(?,?,?,?,?)",
                   [(n, k, json.dumps(i), json.dumps(r), str(s)) for n, k, i, r, s in rows])
    db.commit()
    print(f"added {len(rows)} sheets")


def chunks(items, size):
    return [items[i:i + size] for i in range(0, len(items), size)]


def save(db, h, source, task, decision, category, note=""):
    db.execute("INSERT OR REPLACE INTO verdicts VALUES(?,?,?,?,?,?)",
               (h, source, task, decision, category, note))


def plan(db, args):
    """Settle the clear photos offline and make sheets of the others."""
    found, groups = load(db)
    for h, p in found.items():
        if p["route"] == "clear":
            save(db, h, "offline", None, "keep", clear_category(p))
    queued = {h for i, r in db.execute("SELECT items, rest FROM tasks WHERE kind != 'name'")
              for h in json.loads(i) + json.loads(r)}
    singles = [h for h, p in found.items() if p["route"] != "group" and h not in queued]
    open_groups = [m for m in groups.values() if not queued & set(m)]
    rng = random.Random(1)
    rng.shuffle(singles)
    rng.shuffle(open_groups)
    if args.trial:
        scale = args.trial * 0.6 / sum(TRIAL_MIX.values())
        singles = [h for name, count in TRIAL_MIX.items()
                   for h in [s for s in singles if found[s]["route"] == name][:round(count * scale)]]
        rng.shuffle(singles)
        picked, total = [], 0
        for members in open_groups:
            if total + len(members) <= args.trial - len(singles):
                picked.append(members)
                total += len(members)
        open_groups = picked
    else:
        singles = [h for h in singles if found[h]["route"] != "clear"]
    specs = [("single", c, []) for c in chunks(singles, LAYOUT["single"][0])]
    for members in open_groups:
        shown = shortlist(members)
        specs.append(("group", shown, [h for h in members if h not in shown]))
    print(f"{len(singles)} single photos, {len(open_groups)} groups "
          f"with {sum(map(len, open_groups))} photos")
    add_tasks(db, args.state, specs, {h: p["path"] for h, p in found.items()})


def tasks(db, args):
    """Print the open tasks. Refuse if an API key would be billed instead of the plan."""
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        if os.environ.get(name):
            raise SystemExit(f"{name} is set: agents could bill the API. Unset it first.")
    for n, kind, items, sheet in db.execute("SELECT id, kind, items, sheet FROM tasks WHERE NOT done"):
        print(n, kind, f"{len(json.loads(items))} tiles", sheet)


def parse(text, count):
    """Return [(decision, category, note)] in tile order, or raise ValueError."""
    lines = {}
    for line in filter(None, map(str.strip, text.splitlines())):
        parts = line.split(maxsplit=3)
        if len(parts) < 3 or not parts[0].isdigit():
            raise ValueError(f"expected NUMBER DECISION CATEGORY NOTE: {line}")
        number, decision, category = int(parts[0]), parts[1], parts[2]
        note = parts[3] if len(parts) > 3 else ""
        if decision not in DECISIONS or category not in CATEGORIES:
            raise ValueError(f"unknown decision or category: {line}")
        if decision in ("delete", "unsure") and not note:
            raise ValueError(f"{decision} needs a note: {line}")
        if decision != "unsure":
            fixed = FIXED_DECISIONS.get(category)
            if fixed and decision != fixed:
                raise ValueError(f"{category} must be {fixed}: {line}")
            if decision == "delete" and not fixed:
                raise ValueError(f"cannot delete {category}: {line}")
        if number in lines:
            raise ValueError(f"tile {number} appears twice")
        lines[number] = (decision, category, note)
    if set(lines) != set(range(1, count + 1)):
        raise ValueError(f"need exactly one line for each tile 1 to {count}")
    return [lines[n] for n in sorted(lines)]


def parse_names(text, count):
    """Return the descriptions in tile order, or raise ValueError."""
    lines = {}
    for line in filter(None, map(str.strip, text.splitlines())):
        match = re.fullmatch(r"(\d+) ([a-z0-9][a-z0-9 -]{2,59})", line)
        if not match or not 2 <= len(match[2].split()) <= 6:
            raise ValueError(f"expected NUMBER and two to six lower case words: {line}")
        if int(match[1]) in lines:
            raise ValueError(f"tile {match[1]} appears twice")
        lines[int(match[1])] = " ".join(match[2].split())
    if set(lines) != set(range(1, count + 1)):
        raise ValueError(f"need exactly one line for each tile 1 to {count}")
    return [lines[n] for n in sorted(lines)]


def name(db, args):
    """Make sheets of the kept and archived photos that have no name yet.

    Shows one shot of each similar group: the group shares its name.
    """
    settle(db)
    found, groups = load(db)
    verdicts = final(db)
    known = {h for h, in db.execute("SELECT hash FROM names")}
    known |= {h for items, in db.execute("SELECT items FROM tasks WHERE kind = 'name' AND NOT done")
              for h in json.loads(items)}
    stays = [h for h in found if h in verdicts and verdicts[h][2] in ("keep", "archive")]
    singles = [h for h in stays if found[h]["route"] != "group"]
    shown = [h for h in singles if h not in known]
    for members in groups.values():
        left = [h for h in members if h in verdicts and verdicts[h][2] in ("keep", "archive")]
        if left and not known & set(members):
            shown.append(min(left, key=lambda h: verdicts[h][2] != "keep"))
    # Neighbours in time help an agent to recognize a subject.
    shown.sort(key=lambda h: found[h]["path"])
    add_tasks(db, args.state, [("name", c, []) for c in chunks(shown, LAYOUT["name"][0])],
              {h: p["path"] for h, p in found.items()})


def record(db, args):
    """Store the verdicts for one task, read from standard input."""
    row = db.execute("SELECT kind, items, rest FROM tasks WHERE id = ?", (args.task,)).fetchone()
    if not row:
        raise SystemExit(f"no task {args.task}")
    items, rest = json.loads(row[1]), json.loads(row[2])
    if row[0] == "name":
        try:
            found_names = parse_names(sys.stdin.read(), len(items))
        except ValueError as error:
            raise SystemExit(f"nothing stored: {error}")
        db.executemany("INSERT OR REPLACE INTO names VALUES(?,?)", zip(items, found_names))
        db.execute("UPDATE tasks SET done = 1 WHERE id = ?", (args.task,))
        db.commit()
        print(f"stored {len(items)} names for task {args.task}")
        return
    try:
        verdicts = parse(sys.stdin.read(), len(items))
        open_categories = [d for d, c, _ in verdicts if c not in FIXED_DECISIONS]
        if row[0] == "group" and open_categories and not {"keep", "unsure"} & set(open_categories):
            raise ValueError("keep the nicest shot of a group")
        if any(c == "duplicate" for _, c, _ in verdicts) and (
                row[0] == "single" or not {"keep", "unsure"} & {d for d, _, _ in verdicts}):
            raise ValueError("duplicate needs a kept shot on the same sheet")
    except ValueError as error:
        raise SystemExit(f"nothing stored: {error}")
    source = "second" if row[0] == "second" else "agent"
    for h, verdict in zip(items, verdicts):
        save(db, h, source, args.task, *verdict)
        # A new first verdict replaces an earlier second look.
        if source == "agent":
            db.execute("DELETE FROM verdicts WHERE hash = ? AND source = 'second'", (h,))
    category = next((c for d, c, _ in verdicts if d in ("keep", "unsure")), "other")
    for h in rest:
        save(db, h, "agent", args.task, "archive", category, NOT_SHORTLISTED)
    db.execute("UPDATE tasks SET done = 1 WHERE id = ?", (args.task,))
    db.commit()
    print(f"stored {len(items) + len(rest)} verdicts for task {args.task}")


def second(db, args):
    """Make larger sheets of the photos that an agent marked unsure."""
    found, _ = load(db)
    waiting = {h for items, in db.execute("SELECT items FROM tasks WHERE kind = 'second' AND NOT done")
               for h in json.loads(items)}
    waiting |= {h for h, in db.execute("SELECT hash FROM verdicts WHERE source = 'second'")}
    singles, groups = [], defaultdict(list)
    for h, task, kind in db.execute("""
            SELECT v.hash, v.task, t.kind FROM verdicts v JOIN tasks t ON t.id = v.task
            WHERE v.source = 'agent' AND v.decision = 'unsure'"""):
        if h in found and h not in waiting:
            (groups[task] if kind == "group" else singles).append(h)
    size = LAYOUT["second"][0]
    specs = [("second", c, []) for g in [singles, *groups.values()] for c in chunks(g, size)]
    add_tasks(db, args.state, specs, {h: p["path"] for h, p in found.items()})


def final(db):
    """Return {hash: (source, task, decision, category, note)} from the strongest source."""
    result = {}
    for row in db.execute("SELECT hash, source, task, decision, category, note FROM verdicts"):
        h, source = row[0], row[1]
        if h not in result or SOURCES.index(source) > SOURCES.index(result[h][0]):
            result[h] = row[1:]
    return result


def settle(db):
    """Check duplicates against the kept shots of their group by feature print.

    Delete shots that no agent saw if they nearly equal a kept shot. Archive
    shots that an agent called duplicates if they differ too much.
    """
    found, groups = load(db)
    verdicts = final(db)
    prints = {h: np.frombuffer(blob, np.float32) for h, blob in db.execute(
        "SELECT hash, print FROM analysis WHERE print IS NOT NULL")}
    for members in groups.values():
        members = [h for h in members if h in prints]
        kept = [h for h in members if h in verdicts and verdicts[h][2] == "keep"]
        for h in members:
            if not kept or h not in verdicts or verdicts[h][0] == "user":
                continue
            source, task, _, category, note = verdicts[h]
            nearest = min(kept, key=lambda k: np.linalg.norm(prints[h] - prints[k]))
            distance = np.linalg.norm(prints[h] - prints[nearest])
            if note == NOT_SHORTLISTED and distance <= NEAR_DUPLICATE:
                save(db, h, source, task, "delete", "duplicate", "nearly equals the kept shot")
            elif category == "duplicate" and distance > MAX_DUPLICATE:
                save(db, h, source, task, "archive", verdicts[nearest][3], "similar, not a duplicate")
    db.commit()


def live_video(path):
    """Return the video of a Live Photo, or None."""
    return next((v for v in (path.with_suffix(".MOV"), path.with_suffix(".mov")) if v.exists()), None)


def deletions(db, args):
    """Write deletion-list.csv. List files only: this command deletes nothing."""
    settle(db)
    verdicts = final(db)
    copies, rows = defaultdict(list), []
    for path, h, favorite, trashed in db.execute(
            "SELECT path, hash, favorite, trashed FROM files ORDER BY path"):
        path = Path(path)
        if favorite:
            continue
        if trashed:
            rows.append((path, "already deleted in iCloud"))
        elif h in verdicts and verdicts[h][2] == "delete":
            rows.append((path, f"{verdicts[h][3]}: {verdicts[h][4] or ''}".rstrip(": ")))
        else:
            copies[h].append(path)
    for paths in copies.values():
        # The full library is in "Photos"; other export folders repeat it.
        first, *others = sorted(paths, key=lambda p: (p.parent.name != "Photos", str(p)))
        for path in others:
            videos = live_video(first), live_video(path)
            same_video = not videos[1] or (videos[0] and filecmp.cmp(*videos, shallow=False))
            if same_video and filecmp.cmp(first, path, shallow=False):
                rows.append((path, f"exact copy of {first}"))
    rows += [(v, "video of a Live Photo on this list") for p, _ in rows if (v := live_video(p))]
    out = args.state / "deletion-list.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(("path", "reason", "bytes"))
        writer.writerows((p, reason, p.stat().st_size) for p, reason in rows)
    total = sum(p.stat().st_size for p, _ in rows)
    print(f"{len(rows)} files, {total / 1e9:.2f} GB: {out}")
    for reason, count in Counter(r.split(":")[0].split(" of /")[0] for _, r in rows).most_common():
        print(f"  {count:5} {reason}")


def stats(db, args):
    found, _ = load(db)
    table = defaultdict(Counter)
    for h, (source, _, decision, _, _) in final(db).items():
        if h in found and source != "offline":
            table[found[h]["route"]][decision] += 1
    print(f"{'route':12}" + "".join(f"{d:>9}" for d in DECISIONS))
    for name, counts in sorted(table.items()):
        print(f"{name:12}" + "".join(f"{counts[d]:9}" for d in DECISIONS))
    print("tasks open:", db.execute("SELECT COUNT(*) FROM tasks WHERE NOT done").fetchone()[0])
    for a, b in (("offline", "agent"), ("agent", "user"), ("second", "user")):
        same, total = db.execute("""
            SELECT SUM(x.decision = y.decision), COUNT(*) FROM verdicts x
            JOIN verdicts y ON y.hash = x.hash AND x.source = ? AND y.source = ?""", (a, b)).fetchone()
        if total:
            print(f"{a} and {b} agree on {same} of {total} decisions")


def instructions(db, args):
    """Print the reviewer instructions, with the owner's corrections as examples."""
    if args.naming:
        print((photos.HERE / "namer.md").read_text())
        return
    print((photos.HERE / "reviewer.md").read_text())
    rows = db.execute("""
        SELECT a.decision, a.category, a.note, u.decision, u.category, u.note
        FROM verdicts u JOIN verdicts a ON a.hash = u.hash AND a.source = 'agent'
        WHERE u.source = 'user' AND (a.decision != u.decision OR a.category != u.category)
        LIMIT 40""").fetchall()
    if rows:
        print("## Corrections the owner made\n")
        for a, ac, an, u, uc, un in rows:
            print(f"- {ac}, {a} ({an or 'no note'}) -> {uc}, {u} {un}".rstrip())


PAGE = """<!doctype html><meta charset="utf-8"><title>Photo review</title>
<style>
body{font:15px system-ui;margin:0 auto;max-width:1500px;padding:16px;background:Canvas;color:CanvasText;color-scheme:light dark}
header{position:sticky;top:0;background:Canvas;padding:8px 0;z-index:1}
.row{display:flex;flex-wrap:wrap;gap:12px;margin:12px 0 28px}
figure{margin:0;width:230px;padding:6px;border:3px solid #8886;border-radius:8px}
figure[data-d=keep]{border-color:#2a9d5c}figure[data-d=delete]{border-color:#d1495b}figure[data-d=unsure]{border-color:#e0a100}
img{width:100%;height:210px;object-fit:contain}figcaption{min-height:2.6em;font-size:13px}
</style><header><b>Photo review</b> Change anything that is wrong, then
<button id="save">Download corrections</button> <span id="count"></span></header>
__BODY__
<script>
const key='photo-review',edits=JSON.parse(localStorage.getItem(key)||'{}');
const show=()=>document.getElementById('count').textContent=Object.keys(edits).length+' changed';
document.querySelectorAll('figure').forEach(f=>{
  const [d,c]=f.querySelectorAll('select'),h=f.dataset.h;
  if(edits[h]){d.value=edits[h].decision;c.value=edits[h].category}
  f.dataset.d=d.value;
  f.onchange=()=>{f.dataset.d=d.value;edits[h]={decision:d.value,category:c.value};
    localStorage.setItem(key,JSON.stringify(edits));show()}});
show();
document.getElementById('save').onclick=()=>{const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob([JSON.stringify(edits)],{type:'application/json'}));
  a.download='photo-corrections.json';a.click()};
</script>"""


def page(db, args):
    """Write review.html with every photo that has a verdict."""
    settle(db)
    found, _ = load(db)
    verdicts = {h: v for h, v in final(db).items() if h in found}
    thumbs = args.state / "thumbs"
    thumbs.mkdir(exist_ok=True)

    def thumb(h):
        out = thumbs / f"{h}.jpg"
        if not out.exists():
            draw = Image.open(found[h]["path"])
            draw.draft("RGB", (900, 900))
            image = ImageOps.exif_transpose(draw).convert("RGB")
            image.thumbnail((450, 450))
            image.save(out, quality=82)
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(thumb, verdicts))

    def options(values, chosen):
        return "".join(f"<option{' selected' if v == chosen else ''}>{v}</option>" for v in values)

    def figure(h):
        _, _, decision, category, note = verdicts[h]
        name = html.escape(Path(found[h]["path"]).name)
        return (f'<figure data-h="{h}"><img loading="lazy" src="thumbs/{h}.jpg" alt="{name}">'
                f"<figcaption>{name}<br>{html.escape(note or '')}</figcaption>"
                f"<select aria-label='Decision'>{options(DECISIONS, decision)}</select> "
                f"<select aria-label='Category'>{options(CATEGORIES, category)}</select></figure>")

    sections = [(f"{title} ({len(hs)})", hs) for title, hs in (
        (f"Single photos: {d}", [h for h, v in verdicts.items()
                                 if v[2] == d and found[h]["route"] != "group"])
        for d in ("unsure", "delete", "keep", "archive")) if hs]
    similar = defaultdict(list)
    for h in verdicts:
        if found[h]["route"] == "group":
            similar[found[h]["group"]].append(h)
    for number, hs in enumerate(similar.values(), 1):
        sections.append((f"Similar shots {number}",
                         sorted(hs, key=lambda h: (DECISIONS.index(verdicts[h][2]), found[h]["rank"]))))
    body = "".join(f"<h2>{t}</h2><div class=row>{''.join(map(figure, hs))}</div>" for t, hs in sections)
    out = args.state / "review.html"
    out.write_text(PAGE.replace("__BODY__", body), encoding="utf-8")
    print(f"{len(verdicts)} photos: {out}")


def correct(db, args):
    """Store the corrections that the review page downloaded."""
    edits = json.loads(args.file.read_text())
    for h, edit in edits.items():
        if edit["decision"] not in DECISIONS or edit["category"] not in CATEGORIES:
            raise SystemExit(f"bad correction for {h}")
        save(db, h, "user", None, edit["decision"], edit["category"])
    db.commit()
    print(f"stored {len(edits)} corrections")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=Path.home() / ".photoorganizer")
    commands = parser.add_subparsers(dest="command", required=True)
    for command, run, text in (
            ("tasks", tasks, "list open sheets"),
            ("second", second, "make larger sheets of unsure photos"),
            ("stats", stats, "count verdicts by route"),
            ("name", name, "make sheets of photos that need a descriptive name"),
            ("deletions", deletions, "write the list of files to delete"),
            ("page", page, "write the review page for the user")):
        commands.add_parser(command, help=text).set_defaults(run=run)
    p = commands.add_parser("plan", help="settle clear photos and make sheets of the rest")
    p.add_argument("--trial", type=int, help="only make sheets of about this many photos")
    p.set_defaults(run=plan)
    p = commands.add_parser("instructions", help="print the instructions for agents")
    p.add_argument("--naming", action="store_true", help="for naming instead of reviewing")
    p.set_defaults(run=instructions)
    p = commands.add_parser("record", help="store the verdicts for a task from standard input")
    p.add_argument("task", type=int)
    p.set_defaults(run=record)
    p = commands.add_parser("correct", help="store corrections from the review page")
    p.add_argument("file", type=Path)
    p.set_defaults(run=correct)
    args = parser.parse_args()
    db = photos.open_index(args.state)
    db.execute("PRAGMA busy_timeout = 30000")
    db.executescript(SCHEMA)
    args.run(db, args)


if __name__ == "__main__":
    main()
