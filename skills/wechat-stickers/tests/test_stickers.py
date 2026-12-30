# /// script
# requires-python = ">=3.10"
# dependencies = ["cryptography", "pytest"]
# ///
"""Test stickers.py on a made-up WeChat folder. Run: uv run --script tests/test_stickers.py"""
import hashlib
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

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
    return stickers.main([str(out), "--data", str(data), *extra])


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


def test_no_wechat_folder(tmp_path):
    with pytest.raises(SystemExit):
        run(tmp_path, tmp_path / "out")


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
