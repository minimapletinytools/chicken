#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pillow"]
# ///
"""Export the emoticons of the KakaoTalk Mac app, one folder per pack.

  export DESTINATION       copy the emoticons that DESTINATION doesn't have yet
  download DESTINATION     fetch the animations that the exported packs miss from
                           Kakao's server, and number the files
  gif DESTINATION          convert the animations that have no GIF yet
  sheet DESTINATION FILE   draw examples of every pack on one image

DESTINATION/<pack>/ holds the animated emoticons, DESTINATION/<pack>/stills/ the
still pictures and DESTINATION/<pack>/gifs/ the GIFs. Only reads KakaoTalk's folder.
"""
import argparse
import hashlib
import io
import os
import re
import sqlite3
import sys
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageSequence

DATA = Path.home() / "Library/Containers/com.kakao.KakaoTalkMac/Data/Library/Caches/Items"

# KakaoTalk contains this key and uses it for every account.
KEY = b"a271730728cbe141e47fd9d677e9006d"
SCRAMBLED = 128  # number of bytes at the start of a file that KakaoTalk scrambles

ICON_SIZE = (78, 78)  # size of the pack's icon in the emoticon panel, in pixels
STILLS = "stills"
GIFS = "gifs"

SERVER = "https://item.kakaocdn.net/dw/"
PACKS_AT_ONCE = 4  # number of packs to download at the same time

CELL = 150  # width and height of an emoticon on the sheet, in pixels
EXAMPLES = 6  # emoticons of each pack on the sheet


def scramble(data):
    """Return the data with its start scrambled, or unscrambled if it already was.

    XORs the bytes with the output of three linear-feedback shift registers.
    The lowest bit of `a` selects which of `b` and `c` moves.
    """
    a, b, c = (int.from_bytes(KEY[i:i + 4], "big") for i in (0, 4, 8))
    out = bytearray(data)
    for i in range(min(SCRAMBLED, len(out))):
        mask, from_b, from_c = 0, 1, 0
        for _ in range(8):
            if a & 1:
                a = (a ^ 0x80000062) >> 1 | 0x80000000
                from_b = b & 1
                b = (b ^ 0x40000020) >> 1 | 0xC0000000 if from_b else b >> 1 & 0x3FFFFFFF
            else:
                a >>= 1
                from_c = c & 1
                c = (c ^ 0x10000002) >> 1 | 0xF0000000 if from_c else c >> 1 & 0x0FFFFFFF
            mask = mask << 1 | from_b ^ from_c
        out[i] ^= mask
    return bytes(out)


def image_type(data):
    """Return the file extension for the image, or `None` if the format is unknown."""
    if data.startswith(b"\x89PNG"):
        return "png"
    if data.startswith(b"GIF8"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def decode(data):
    """Return (image, extension, size, True if animated).

    Raises ValueError if the format is unknown or the file is incomplete.
    """
    image = data if image_type(data) else scramble(data)
    extension = image_type(image)
    if extension is None:
        raise ValueError("unknown image format")
    try:
        with Image.open(io.BytesIO(image)) as opened:
            frames = getattr(opened, "n_frames", 1)
            for frame in ImageSequence.Iterator(opened):
                frame.load()
            return image, extension, opened.size, frames > 1
    except (OSError, EOFError, SyntaxError) as error:
        raise ValueError(f"incomplete or damaged image: {error}") from error


def visible_files(folder):
    return sorted(p for p in folder.glob("*") if p.is_file() and not p.name.startswith("."))


def digest(image):
    return hashlib.md5(image).hexdigest()


def find_existing(destination):
    """Return {MD5 of the content: path} for the files in the destination."""
    return {digest(p.read_bytes()): p for p in destination.rglob("*")
            if p.is_file() and not p.name.startswith(".")}


def pack_of(path):
    """Return the pack folder that an exported emoticon is in."""
    return path.parent.parent if path.parent.name in (STILLS, GIFS) else path.parent


def save(image, target):
    """Write the file. Renames it at the end, so an interrupted run leaves no half file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f".partial-{target.name}")
    partial.write_bytes(image)
    partial.rename(target)


def export_pack(pack, destination, existing):
    """Copy the pack's emoticons to the destination.

    Skips an emoticon if `existing`, the result of find_existing(), has its
    content. Finds the pack's folder the same way, so the user can rename
    folders and files.

    Returns the pack's output folder, a Counter of (kind, "new" or "existing")
    with the kinds "animated", "still" and "icon", and a list of
    (KakaoTalk's file, reason) for the emoticons that failed.
    """
    counts, failed, emoticons = Counter(), [], []
    for path in visible_files(pack):
        try:
            image, extension, size, animated = decode(path.read_bytes())
        except ValueError as error:
            failed.append((path, str(error)))
            continue
        if size == ICON_SIZE:
            counts["icon", "existing"] += 1
        else:
            emoticons.append((path, image, extension, animated))
    known = [existing[digest(image)] for _, image, _, _ in emoticons if digest(image) in existing]
    folder = pack_of(known[0]) if known else destination / pack.name[:8]
    for path, image, extension, animated in emoticons:
        kind = "animated" if animated else "still"
        if digest(image) in existing:
            counts[kind, "existing"] += 1
            continue
        save(image, (folder if animated else folder / STILLS) / f"{path.stem}.{extension}")
        counts[kind, "new"] += 1
    return folder, counts, failed


def export(data, destination):
    """Export every pack of every account, and print the result. Returns the exit code."""
    packs = sorted(p for p in data.glob("*/Packages/*") if p.is_dir())
    if not packs:
        raise SystemExit(f"no KakaoTalk emoticons in {data}. Log in to KakaoTalk and "
                         "open the emoticon panel first.")
    existing = find_existing(destination)
    total, unopened, problems = Counter(), 0, False
    for pack in packs:
        folder, counts, failed = export_pack(pack, destination, existing)
        for path, reason in failed:
            print(f"failed: {path}: {reason}", file=sys.stderr)
        problems = problems or bool(failed)
        animated, stills = (counts[kind, "new"] + counts[kind, "existing"]
                            for kind in ("animated", "still"))
        if not animated and not stills:
            unopened += not failed
            continue
        total += counts
        print(f"{folder.relative_to(destination)}: {animated} animated, {stills} stills")
    print(f"new: {total['animated', 'new']} animated, {total['still', 'new']} stills")
    if unopened:
        print(f"packs with only an icon, not opened in KakaoTalk yet: {unopened}")
    return int(problems)


def pack_ids(data):
    """Return the IDs of the packs in KakaoTalk's web cache, such as "1234567"."""
    cache = data.parent / "Cache.db"
    if not cache.exists():
        return []
    database = sqlite3.connect(f"{cache.resolve().as_uri()}?mode=ro", uri=True)
    try:
        addresses = database.execute("select request_key from cfurl_cache_response").fetchall()
    finally:
        database.close()
    pattern = re.compile(re.escape(SERVER) + r"(\d+)\.")
    return sorted({m[1] for (address,) in addresses if (m := pattern.match(str(address)))})


def fetch(name, method="GET"):
    """Return the file from Kakao's server, or `None` if the server doesn't have it.

    Returns the length of the file instead if the method is HEAD.
    """
    request = urllib.request.Request(
        SERVER + name, method=method, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return int(response.headers["Content-Length"]) if method == "HEAD" else response.read()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def number_file(path, number):
    """Rename an exported file to its number, unless the user has renamed it."""
    target = path.with_name(f"{number:03}{path.suffix}")
    if re.fullmatch(r"[0-9a-f]{40}_v2", path.stem) and not target.exists():
        path.rename(target)


def download_pack(pack, folder):
    """Fetch the animations that the pack's folder misses, and number its files.

    Skips an emoticon without a still in the folder: the server has emoticons of
    some packs that KakaoTalk doesn't show to the user. Compares lengths first,
    to fetch only files that the folder doesn't have.
    Returns the number of new animations and a list of (name, reason) for the
    animations that failed.
    """
    new, failed, number = 0, [], 0
    left = len(visible_files(folder / STILLS))
    while left:
        number += 1
        length = fetch(f"{pack}.thum_{number:03}.png", "HEAD")
        if length is None:
            break
        same = [p for p in visible_files(folder / STILLS) if p.stat().st_size == length]
        if not same:
            continue
        left -= 1
        if len(same) > 1:
            still = fetch(f"{pack}.thum_{number:03}.png")
            same = [p for p in same if p.read_bytes() == still]
        if same:
            number_file(same[0], number)
        name = f"{pack}.emot_{number:03}.webp"
        try:
            length = fetch(name, "HEAD")
            if length is None:
                continue
            same = [p for p in visible_files(folder) if p.stat().st_size == length]
            if len(same) == 1:
                number_file(same[0], number)
                continue
            image, extension, _, _ = decode(fetch(name) or b"")
            copies = [p for p in same if p.read_bytes() == image]
            if copies:
                number_file(copies[0], number)
                continue
            target = folder / f"{number:03}.{extension}"
            if target.exists():
                raise ValueError(f"{target} is a different file")
            save(image, target)
            new += 1
        except (OSError, ValueError) as error:
            failed.append((name, str(error)))
    return new, failed


def download(data, destination):
    """Complete every exported pack, and print the result. Returns the exit code."""
    existing, folders = find_existing(destination), {}
    for pack in pack_ids(data):
        # The server's still is the same file as KakaoTalk's, so it identifies the folder.
        still = fetch(f"{pack}.thum_001.png")
        if still and digest(still) in existing:
            folders[pack] = pack_of(existing[digest(still)])
    if not folders:
        raise SystemExit("KakaoTalk's web cache has no exported pack. Open the packs in "
                         "KakaoTalk, and run export and this again.")
    problems = False
    with ThreadPoolExecutor(PACKS_AT_ONCE) as pool:
        results = pool.map(download_pack, folders, folders.values())
        for folder, (new, failed) in zip(folders.values(), results):
            print(f"{folder.relative_to(destination)}: {new} new, "
                  f"{len(visible_files(folder))} animated, "
                  f"{len(visible_files(folder / STILLS))} stills")
            for name, reason in failed:
                print(f"failed: {name}: {reason}", file=sys.stderr)
            problems = problems or bool(failed)
    return int(problems)


def gif_frame(frame):
    """Return the frame with 255 colors, and color 255 for transparent pixels.

    A GIF pixel is either opaque or transparent, so this blends half-transparent
    pixels with white. Drops the pixels that are less than half opaque at the
    edges of the drawing, which would look like a white line around it, but keeps
    them in larger areas, such as a background that fades in.
    """
    frame = frame.convert("RGBA")
    alpha = frame.getchannel("A")
    flat = Image.new("RGB", frame.size, "white")
    flat.paste(frame, mask=alpha)
    flat = flat.quantize(255)
    faint = alpha.point(lambda a: 255 if 8 <= a < 128 else 0)
    # Shrink and grow the faint parts, which removes the ones thinner than 7 pixels.
    areas = faint.filter(ImageFilter.MinFilter(7)).filter(ImageFilter.MaxFilter(7))
    shown = ImageChops.lighter(alpha.point(lambda a: 255 if a >= 128 else 0), areas)
    flat.paste(255, mask=ImageChops.invert(shown))
    return flat


def convert(source, target):
    """Save the animation as a GIF that repeats forever. KakaoTalk's files stop after a few loops."""
    with Image.open(source) as image:
        frames, durations, time = [], [], 0
        for frame in ImageSequence.Iterator(image):
            frames.append(gif_frame(frame))
            # GIF counts in steps of 10 ms. Round the time at which the frame ends,
            # so that the rounding errors don't add up.
            end = time + frame.info["duration"]
            durations.append(round(end / 10) * 10 - round(time / 10) * 10)
            time = end
    file = io.BytesIO()
    frames[0].save(file, "GIF", save_all=True, append_images=frames[1:], loop=0,
                   duration=durations, transparency=255, disposal=2, optimize=False)
    save(file.getvalue(), target)


def make_gifs(destination):
    """Convert the animations that have no GIF yet, and print how many."""
    jobs = [(path, path.parent / GIFS / f"{path.stem}.gif")
            for path in sorted(destination.glob("*/*.webp")) if not path.name.startswith(".")]
    jobs = [(source, target) for source, target in jobs if not target.exists()]
    if jobs:
        # Leave half of the processor cores free.
        with ProcessPoolExecutor(max(1, (os.cpu_count() or 2) // 2)) as pool:
            list(pool.map(convert, *zip(*jobs)))
    print(f"new GIFs: {len(jobs)}")


def picture(path):
    """Return the middle frame of the emoticon, on white."""
    with Image.open(path) as image:
        image.seek(getattr(image, "n_frames", 1) // 2)
        frame = image.convert("RGBA")
    frame.thumbnail((CELL - 6, CELL - 6))
    flat = Image.new("RGB", frame.size, "white")
    flat.paste(frame, mask=frame)
    return flat


def make_sheet(destination, file):
    """Draw one row of examples per pack, with the name of the pack's folder."""
    packs = sorted(p for p in destination.glob("*") if p.is_dir())
    rows = [(p.name, (visible_files(p / STILLS) or visible_files(p))[:EXAMPLES]) for p in packs]
    rows = [(name, examples) for name, examples in rows if examples]
    if not rows:
        raise SystemExit(f"no emoticons in {destination}")
    height = CELL + 22
    sheet = Image.new("RGB", (EXAMPLES * CELL, len(rows) * height), "white")
    pen, font = ImageDraw.Draw(sheet), ImageFont.load_default(16)
    for row, (name, examples) in enumerate(rows):
        pen.text((4, row * height + 1), name, fill="red", font=font)
        for column, path in enumerate(examples):
            sheet.paste(picture(path), (column * CELL + 3, row * height + 25))
    sheet.save(file)
    print(file)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("export", "download"):
        command = commands.add_parser(name)
        command.add_argument("destination", type=Path)
        command.add_argument("--data", type=Path, default=DATA, help="KakaoTalk's Items folder")
    command = commands.add_parser("gif")
    command.add_argument("destination", type=Path)
    command = commands.add_parser("sheet")
    command.add_argument("destination", type=Path)
    command.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    if args.command == "export":
        return export(args.data, args.destination)
    if args.command == "download":
        return download(args.data, args.destination)
    if args.command == "gif":
        make_gifs(args.destination)
    else:
        make_sheet(args.destination, args.file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
