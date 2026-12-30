#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["cryptography", "pillow"]
# ///
"""Export the stickers of the WeChat 4 Mac app, and sort them into sets.

  export DESTINATION         decrypt the stickers that DESTINATION doesn't have yet
  sheets DESTINATION SHEETS  draw the stickers without a set on numbered sheets
  group SHEETS               move stickers to sets, read from standard input as
                             lines like "Green dino: 1 4 7-9"

DESTINATION/<account>/ holds custom/, store/ and cached/ for stickers without a
set, and sets/<set>/ for the others. Only reads WeChat's folder.
"""
import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from PIL import Image, ImageDraw, ImageFont, ImageSequence

DATA = Path.home() / "Library/Containers/com.tencent.xinWeChat/Data/Documents"

# Output folder -> pattern of the encrypted files inside an account folder.
# "cached" comes last so that export() can skip stickers found in the others.
SOURCES = {
    "custom": "business/emoticon/Persist/*/*",
    "store": "business/emoticon/PersistStore/*/*",
    "cached": "cache/*/Emoticon/*/*",
}
# WeChat names the files in these folders after the MD5 of the decrypted sticker.
NAMED_BY_MD5 = ("custom", "cached")

CELL = 150  # width and height of a sticker on a sheet, in pixels
COLUMNS = 8
PER_SHEET = 48
EXAMPLES = 4  # stickers of each existing set on the sheet of sets


def image_type(data):
    """Return the file extension for the image, or `None` if the format is unknown."""
    for magic, extension in ((b"\x89PNG", "png"), (b"GIF8", "gif"),
                             (b"\xff\xd8\xff", "jpg"), (b"wxgf", "wxgf")):
        if data.startswith(magic):
            return extension
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def make_key(number, wxid):
    """Return the AES key for the stickers of the account with this number and wxid."""
    return hashlib.md5(f"{number}{wxid}EMOTICON".encode()).digest()


def decrypt_blocks(data, key):
    # WeChat uses the key as the IV too.
    decryptor = Cipher(algorithms.AES(key), modes.CBC(key)).decryptor()
    return decryptor.update(data) + decryptor.finalize()


def decrypt(data, key):
    """Return the decrypted sticker. Raises ValueError if the key or the file is wrong."""
    if not data or len(data) % 16:
        raise ValueError("incomplete file")
    plain = decrypt_blocks(data, key)
    padding = plain[-1]
    if not 1 <= padding <= 16 or plain[-padding:] != bytes([padding]) * padding:
        raise ValueError("wrong padding")
    if image_type(plain) is None:
        raise ValueError("unknown image format")
    return plain[:-padding]


def find_accounts(data):
    """Return the account folders that contain stickers."""
    return sorted(p.parent.parent for p in (data / "xwechat_files").glob("*/business/emoticon"))


def sticker_files(account):
    """Yield (output folder, encrypted file) for every sticker of the account."""
    for folder, pattern in SOURCES.items():
        for path in sorted(account.glob(pattern)):
            if path.is_file() and not path.name.startswith("."):
                yield folder, path


def account_numbers(data):
    """Return the numbers in the names of WeChat's network log files.

    One of them is the account number, for example 1234567890 in
    key_1234567890_1111111111_1_..._input.statistic.
    """
    names = [p.name for p in (data / "app_data/net/kvcomm").glob("*")]
    return sorted({n for name in names for n in re.findall(r"\d{5,}", name)})


def find_key(account, numbers):
    """Return the key that decrypts the account's stickers, or `None`."""
    # The folder name is the wxid plus a suffix such as "_1a2b".
    wxid = account.name.rpartition("_")[0]
    # Try several files, because one of them could be damaged.
    samples = [path.read_bytes()[:16] for _, path in sticker_files(account)][:5]
    for number in numbers:
        key = make_key(number, wxid)
        if any(len(s) == 16 and image_type(decrypt_blocks(s, key)) for s in samples):
            return key
    return None


def export(account, key, destination):
    """Copy the account's stickers to the destination.

    Skips a sticker that is anywhere in the destination, so stickers stay in
    their set and the user can move them to other folders.

    Returns a Counter of (output folder, "new" or "existing"), and a list of
    (encrypted file, reason) for the stickers that failed.
    """
    counts, failed, seen = Counter(), [], set()
    existing = {p.stem for p in destination.rglob("*") if p.is_file()}
    for folder, path in sticker_files(account):
        if path.name in seen:
            continue
        if path.name in existing:
            seen.add(path.name)
            counts[folder, "existing"] += 1
            continue
        try:
            image = decrypt(path.read_bytes(), key)
            if folder in NAMED_BY_MD5 and hashlib.md5(image).hexdigest() != path.name:
                raise ValueError("content does not match the MD5 in the file name")
        except ValueError as error:
            failed.append((path, str(error)))
            continue
        seen.add(path.name)
        target = destination / folder / f"{path.name}.{image_type(image)}"
        target.parent.mkdir(parents=True, exist_ok=True)
        # Rename at the end, so that an interrupted run leaves no half sticker.
        partial = target.with_name(f".partial-{target.name}")
        partial.write_bytes(image)
        partial.rename(target)
        counts[folder, "new"] += 1
    return counts, failed


def source_document(path):
    """Return the ID of the Photoshop document the sticker was made from, or `None`."""
    found = re.search(rb'xmpMM:OriginalDocumentID(?:="|>)([^"<]+)', path.read_bytes())
    return found and found[1].decode(errors="replace")


def picture(path):
    """Return the frame of the sticker that shows the most, on white."""
    best, most = None, -1
    with Image.open(path) as image:
        step = max(1, getattr(image, "n_frames", 1) // 8)
        for number, frame in enumerate(ImageSequence.Iterator(image)):
            if number % step:
                continue
            frame = frame.convert("RGBA")
            frame.thumbnail((CELL - 6, CELL - 24))
            flat = Image.new("RGB", frame.size, "white")
            flat.paste(frame, mask=frame)
            # Count the pixels that are not white: many stickers start or end empty.
            shown = sum(flat.convert("L").histogram()[:245])
            if shown > most:
                best, most = flat, shown
    return best


def draw(cells, file):
    """Draw (label, sticker) cells to an image file. A `None` cell stays empty."""
    rows = -(-len(cells) // COLUMNS)
    sheet = Image.new("RGB", (COLUMNS * CELL, rows * CELL), "white")
    pen, font = ImageDraw.Draw(sheet), ImageFont.load_default(16)
    for i, cell in enumerate(cells):
        if cell is None:
            continue
        x, y = i % COLUMNS * CELL, i // COLUMNS * CELL
        pen.rectangle((x, y, x + CELL - 1, y + CELL - 1), outline="#cccccc")
        pen.text((x + 4, y + 1), cell[0], fill="red", font=font)
        try:
            sheet.paste(picture(cell[1]), (x + 3, y + 21))
        except OSError:
            pen.text((x + 4, y + 60), "can't open", fill="black", font=font)
    sheet.save(file)


def visible_files(folder):
    return sorted(p for p in folder.glob("*") if p.is_file() and not p.name.startswith("."))


def make_sheets(destination, sheets):
    """Draw the stickers without a set, and print what the agent needs to group them."""
    documents = defaultdict(list)
    for account in sorted(p for p in destination.iterdir() if p.is_dir()):
        for folder in SOURCES:
            for path in visible_files(account / folder):
                documents[account, source_document(path) or path].append(path)
    # Put stickers from the same document next to each other, largest group first.
    groups = sorted(documents.values(), key=len, reverse=True)
    stickers = [path for group in groups for path in group]
    if not stickers:
        print("every sticker has a set")
        return
    sheets.mkdir(parents=True, exist_ok=True)
    for old in sheets.glob("sheet-*.png"):
        old.unlink()
    (sheets / "stickers.json").write_text(json.dumps([str(p.resolve()) for p in stickers]))

    sets = sorted(p for p in destination.glob("*/sets/*") if p.is_dir())
    if sets:
        cells = []
        for number, folder in enumerate(sets, 1):
            examples = [(f"S{number}", p) for p in visible_files(folder)[:EXAMPLES]]
            cells += examples + [None] * (EXAMPLES - len(examples))
            print(f"S{number} = {folder.name}")
        draw(cells, sheets / "sheet-sets.png")
        print(sheets / "sheet-sets.png")
    cells = [(str(i), path) for i, path in enumerate(stickers, 1)]
    for start in range(0, len(cells), PER_SHEET):
        file = sheets / f"sheet-{start // PER_SHEET + 1:02}.png"
        draw(cells[start:start + PER_SHEET], file)
        print(file)
    first = 1
    for group in groups:
        if len(group) > 1:
            print(f"same Photoshop document: {first}-{first + len(group) - 1}")
        first += len(group)


def parse_sets(text, count):
    """Return {set name: [sticker numbers]} from lines like "Green dino: 1 4 7-9"."""
    sets, used = {}, set()
    for line in filter(str.strip, text.splitlines()):
        name, colon, numbers = line.rpartition(":")
        name = name.strip()
        if not colon or not name or "/" in name or name.startswith("."):
            raise SystemExit(f"not a set: {line}")
        for part in numbers.split():
            if not re.fullmatch(r"\d+(-\d+)?", part):
                raise SystemExit(f"not a number: {part} in {line}")
            first, _, last = part.partition("-")
            for number in range(int(first), int(last or first) + 1):
                if not 1 <= number <= count:
                    raise SystemExit(f"no sticker {number}")
                if number in used:
                    raise SystemExit(f"sticker {number} is listed twice")
                used.add(number)
                sets.setdefault(name, []).append(number)
    return sets


def group(sheets, text):
    """Move the stickers to their sets. Moves nothing if a line is wrong."""
    stickers = [Path(p) for p in json.loads((sheets / "stickers.json").read_text())]
    sets = parse_sets(text, len(stickers))
    moves = []
    for name, numbers in sets.items():
        for number in numbers:
            source = stickers[number - 1]
            target = source.parent.parent / "sets" / name / source.name
            if not source.exists():
                raise SystemExit(f"sticker {number} has moved. Run sheets again.")
            if target.exists():
                raise SystemExit(f"already exists: {target}")
            moves.append((source, target))
    for source, target in moves:
        target.parent.mkdir(parents=True, exist_ok=True)
        source.rename(target)
    for name, numbers in sets.items():
        print(f"{name}: {len(numbers)}")
    grouped = {n for numbers in sets.values() for n in numbers}
    left = [str(n) for n in range(1, len(stickers) + 1) if n not in grouped]
    print(f"without a set: {' '.join(left) or 'none'}")


def export_all(args):
    """Export every account. Returns the exit code."""
    accounts = find_accounts(args.data)
    if not accounts:
        raise SystemExit(f"no WeChat 4 stickers in {args.data}")
    numbers = [args.number] if args.number else account_numbers(args.data)
    problems = False
    for account in accounts:
        if not any(sticker_files(account)):
            print(f"{account.name}: no stickers")
            continue
        key = find_key(account, numbers)
        if key is None:
            print(f"{account.name}: no key found. Open WeChat, log in to this account "
                  "and run this again.", file=sys.stderr)
            problems = True
            continue
        target = args.destination / account.name
        counts, failed = export(account, key, target)
        print(f"{account.name} -> {target}")
        for folder in SOURCES:
            print(f"  {folder}: {counts[folder, 'new']} new, "
                  f"{counts[folder, 'existing']} already there")
        for path, reason in failed:
            print(f"  failed: {path}: {reason}", file=sys.stderr)
        if any(target.rglob("*.wxgf")):
            print("  Some stickers are .wxgf, a WeChat format that image viewers can't open.")
        problems = problems or bool(failed)
    return int(problems)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("export")
    command.add_argument("destination", type=Path)
    command.add_argument("--number", help="account number, if WeChat's log files don't have it")
    command.add_argument("--data", type=Path, default=DATA, help="WeChat's Documents folder")
    command = commands.add_parser("sheets")
    command.add_argument("destination", type=Path)
    command.add_argument("sheets", type=Path)
    command = commands.add_parser("group")
    command.add_argument("sheets", type=Path)
    args = parser.parse_args(argv)
    if args.command == "export":
        return export_all(args)
    if args.command == "sheets":
        make_sheets(args.destination, args.sheets)
    else:
        group(args.sheets, sys.stdin.read())
    return 0


if __name__ == "__main__":
    sys.exit(main())
