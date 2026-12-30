#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["cryptography"]
# ///
"""Decrypt the stickers of the WeChat 4 Mac app and copy them to DESTINATION.

Writes DESTINATION/<account>/{custom,store,cached}/<name>.<gif|png|...>.
Only reads WeChat's folder. Skips stickers that DESTINATION already has.
"""
import argparse
import hashlib
import re
import sys
from collections import Counter
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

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

    Returns a Counter of (output folder, "new" or "existing"), and a list of
    (encrypted file, reason) for the stickers that failed.
    """
    counts, failed, seen = Counter(), [], set()
    for folder, path in sticker_files(account):
        if path.name in seen:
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
        if target.exists() and target.stat().st_size == len(image):
            counts[folder, "existing"] += 1
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(image)
        counts[folder, "new"] += 1
    return counts, failed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("destination", type=Path)
    parser.add_argument("--number", help="account number, if WeChat's log files don't have it")
    parser.add_argument("--data", type=Path, default=DATA, help="WeChat's Documents folder")
    args = parser.parse_args(argv)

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
        target = args.destination.expanduser() / account.name
        counts, failed = export(account, key, target)
        print(f"{account.name} -> {target}")
        for folder in SOURCES:
            print(f"  {folder}: {counts[folder, 'new']} new, "
                  f"{counts[folder, 'existing']} already there")
        for path, reason in failed:
            print(f"  failed: {path}: {reason}", file=sys.stderr)
        if any(target.glob("*/*.wxgf")):
            print("  Some stickers are .wxgf, a WeChat format that image viewers can't open.")
        problems = problems or bool(failed)
    return int(problems)


if __name__ == "__main__":
    sys.exit(main())
