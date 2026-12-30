# /// script
# requires-python = ">=3.10"
# dependencies = ["cryptography", "pillow", "pytest"]
# ///
"""Test stickers.py on a made-up WeChat folder. Run: uv run --script tests/test_stickers.py"""
import hashlib
import io
import json
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import stickers

NUMBER = "1234567890"
WXID = "wxid_abc"
GIF = b"GIF89a" + b"cat" * 20
PNG = b"\x89PNG\r\n\x1a\n" + b"dog" * 20
JPG = b"\xff\xd8\xff\xe0" + b"owl" * 20


def encrypt(image, key):
    padding = 16 - len(image) % 16
    encryptor = Cipher(algorithms.AES(key), modes.CBC(key)).encryptor()
    return encryptor.update(image + bytes([padding]) * padding) + encryptor.finalize()


def md5(image):
    return hashlib.md5(image).hexdigest()


@pytest.fixture
def data(tmp_path):
    data = tmp_path / "Documents"
    logs = data / "app_data/net/kvcomm"
    logs.mkdir(parents=True)
    (logs / "key_0_1111111111_1_input.statistic").touch()
    (logs / f"key_{NUMBER}_1111111111_1_input.statistic").touch()
    add(data, "business/emoticon/Persist", md5(GIF), GIF)
    add(data, "business/emoticon/PersistStore", "f" * 32, PNG)
    add(data, "cache/2026-12/Emoticon", md5(JPG), JPG)
    add(data, "cache/2026-12/Emoticon", md5(GIF), GIF)
    return data


def add(data, folder, name, image):
    path = data / f"xwechat_files/{WXID}_1a2b" / folder / name[:2] / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encrypt(image, stickers.make_key(NUMBER, WXID)))
    return path


def run(data, out, *extra):
    return stickers.main(["export", str(out), "--data", str(data), *extra])


def exported(out):
    return {str(p.relative_to(out / f"{WXID}_1a2b")): p.read_bytes()
            for p in out.rglob("*") if p.is_file()}


def test_exports_each_sticker_once(data, tmp_path):
    out = tmp_path / "out"
    assert run(data, out) == 0
    assert exported(out) == {
        f"custom/{md5(GIF)}.gif": GIF,
        f"store/{'f' * 32}.png": PNG,
        f"cached/{md5(JPG)}.jpg": JPG,
    }


def test_second_run_adds_only_new_stickers(data, tmp_path, capsys):
    out = tmp_path / "out"
    run(data, out)
    new = GIF + b"new"
    add(data, "business/emoticon/Persist", md5(new), new)
    capsys.readouterr()
    assert run(data, out) == 0
    assert "custom: 1 new, 1 already there" in capsys.readouterr().out


def test_reports_damaged_files_and_exports_the_rest(data, tmp_path, capsys):
    out = tmp_path / "out"
    wrong_name = add(data, "business/emoticon/Persist", "0" * 32, GIF + b"x")
    cut = add(data, "business/emoticon/PersistStore", "1" * 32, PNG)
    cut.write_bytes(cut.read_bytes()[:-5])
    assert run(data, out) == 1
    errors = capsys.readouterr().err
    assert str(wrong_name) in errors and str(cut) in errors
    assert len(exported(out)) == 3


def test_reports_missing_key(data, tmp_path, capsys):
    for log in (data / "app_data/net/kvcomm").iterdir():
        log.unlink()
    out = tmp_path / "out"
    assert run(data, out) == 1
    assert "no key found" in capsys.readouterr().err
    assert not out.exists()
    assert run(data, out, "--number", NUMBER) == 0


@pytest.fixture
def album(tmp_path):
    """An export of six real GIFs. a and b come from the same Photoshop document."""
    album = tmp_path / "album"
    folder = album / "wxid/custom"
    folder.mkdir(parents=True)
    for name in "cdefab":
        frames = [Image.new("RGB", (40, 40), "white"), Image.new("RGB", (40, 40), "blue")]
        frames[0].save(folder / f"{name}.gif", save_all=True, append_images=frames[1:])
    for name in "ab":
        with open(folder / f"{name}.gif", "ab") as file:
            file.write(b'<x xmpMM:OriginalDocumentID="doc1"/>')
    return album


def group(sheets, text, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))
    return stickers.main(["group", str(sheets)])


def names(folder):
    return sorted(p.name for p in folder.glob("*"))


def test_group_moves_stickers_and_next_sheets_show_the_rest(album, tmp_path, capsys, monkeypatch):
    sheets = tmp_path / "sheets"
    stickers.main(["sheets", str(album), str(sheets)])
    assert "same Photoshop document: 1-2" in capsys.readouterr().out
    order = [Path(p).stem for p in json.loads((sheets / "stickers.json").read_text())]
    assert order == list("abcdef")
    group(sheets, "Blue: 1-2 4\n", monkeypatch)
    assert "without a set: 3 5 6" in capsys.readouterr().out
    assert names(album / "wxid/sets/Blue") == ["a.gif", "b.gif", "d.gif"]
    stickers.main(["sheets", str(album), str(sheets)])
    assert "S1 = Blue" in capsys.readouterr().out
    assert len(json.loads((sheets / "stickers.json").read_text())) == 3
    group(sheets, "Blue: 1\nRed: 2 3", monkeypatch)
    assert len(names(album / "wxid/sets/Blue")) == 4


@pytest.mark.parametrize("text", ["A: 1\nB: 1", "A: 7", "A: 0", "A: x", "a/b: 1", ".a: 1", "1 2"])
def test_group_moves_nothing_when_a_line_is_wrong(album, tmp_path, monkeypatch, text):
    sheets = tmp_path / "sheets"
    stickers.main(["sheets", str(album), str(sheets)])
    with pytest.raises(SystemExit):
        group(sheets, "Good: 2\n" + text, monkeypatch)
    assert len(names(album / "wxid/custom")) == 6


def test_picture_skips_the_empty_frame(album):
    assert stickers.picture(album / "wxid/custom/c.gif").getpixel((5, 5)) == (0, 0, 255)


def test_export_leaves_moved_stickers_in_their_set(data, tmp_path, capsys):
    out = tmp_path / "out"
    run(data, out)
    account = out / f"{WXID}_1a2b"
    (account / "sets/Cats").mkdir(parents=True)
    (account / f"custom/{md5(GIF)}.gif").rename(account / f"sets/Cats/{md5(GIF)}.gif")
    run(data, out)
    assert len(exported(out)) == 3 and not names(account / "custom")


def test_no_wechat_folder(tmp_path):
    with pytest.raises(SystemExit):
        run(tmp_path, tmp_path / "out")


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
