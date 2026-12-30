# /// script
# requires-python = ">=3.10"
# dependencies = ["pillow", "pytest"]
# ///
"""Test stickers.py on a made-up KakaoTalk folder. Run: uv run --script tests/test_stickers.py"""
import io
import sqlite3
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import stickers


def picture(color, size=(210, 210)):
    file = io.BytesIO()
    Image.new("RGB", size, color).save(file, "PNG")
    return file.getvalue()


def animation(*colors):
    file = io.BytesIO()
    first, *rest = [Image.new("RGB", (360, 360), color) for color in colors]
    first.save(file, "WEBP", save_all=True, append_images=rest)
    return file.getvalue()


MOVING = animation("red", "blue")
PACK = "a" * 40


@pytest.fixture
def data(tmp_path):
    data = tmp_path / "Items"
    add(data, PACK, "moving_v2.mr23", stickers.scramble(MOVING))
    add(data, PACK, "still_v2.mr23", picture("red"))
    add(data, PACK, "icon_v2.mr23", picture("red", stickers.ICON_SIZE))
    add(data, "b" * 40, "other_v2.mr23", picture("blue", stickers.ICON_SIZE))
    return data


def add(data, pack, name, content):
    path = data / "account/Packages" / pack / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def run(data, out):
    return stickers.main(["export", str(out), "--data", str(data)])


def exported(out):
    return sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file())


def test_unscrambles_the_start_of_a_real_file():
    # The first bytes of a real emoticon, and the WebP header they decode to.
    real = bytes.fromhex("b5e4041dde86811931077e14")
    assert stickers.scramble(real) == b"RIFF\xc8w\x00\x00WEBP"


def test_scrambles_only_the_start():
    data = bytes(300)
    assert stickers.scramble(data)[128:] == data[128:]
    assert stickers.scramble(stickers.scramble(data)) == data


def test_exports_a_pack(data, tmp_path, capsys):
    out = tmp_path / "out"
    assert run(data, out) == 0
    assert exported(out) == ["aaaaaaaa/moving_v2.webp", "aaaaaaaa/stills/still_v2.png"]
    assert (out / "aaaaaaaa/moving_v2.webp").read_bytes() == MOVING
    assert "not opened in KakaoTalk yet: 1" in capsys.readouterr().out


def test_second_run_adds_nothing(data, tmp_path, capsys):
    out = tmp_path / "out"
    run(data, out)
    before = exported(out)
    capsys.readouterr()
    assert run(data, out) == 0
    assert exported(out) == before
    assert "new: 0 animated, 0 stills" in capsys.readouterr().out


@pytest.mark.parametrize("kept", ["moving_v2.webp", "stills/still_v2.png"])
def test_adds_to_a_renamed_pack(data, tmp_path, kept):
    out = tmp_path / "out"
    run(data, out)
    (out / "aaaaaaaa").rename(out / "White bear")
    for name in exported(out):
        if name != f"White bear/{kept}":
            (out / name).unlink()
    run(data, out)
    assert exported(out) == ["White bear/moving_v2.webp", "White bear/stills/still_v2.png"]


@pytest.mark.parametrize("content", [
    b"not an image" * 20, stickers.scramble(MOVING)[:-40], picture("green")[:-60], b""])
def test_reports_a_damaged_file(data, tmp_path, capsys, content):
    add(data, PACK, "bad_v2.mr23", content)
    out = tmp_path / "out"
    assert run(data, out) == 1
    assert "bad_v2.mr23" in capsys.readouterr().err
    assert len(exported(out)) == 2


HASH = "c" * 40 + "_v2"


@pytest.fixture
def server(data, tmp_path, monkeypatch):
    """A pack with three emoticons on the server. KakaoTalk has stills of two."""
    files = {
        "123.thum_001.png": picture("green"), "123.emot_001.webp": stickers.scramble(MOVING),
        "123.thum_002.png": picture("gray", (99, 99)),
        "123.emot_002.webp": stickers.scramble(animation("green", "black", "white")),
        "123.thum_003.png": picture("gray", (300, 50)),
        "123.emot_003.webp": stickers.scramble(MOVING),
        "456.thum_001.png": picture("pink"), "456.emot_001.webp": stickers.scramble(MOVING)}
    add(data, "d" * 40, HASH + ".mr23", files["123.thum_001.png"])
    add(data, "d" * 40, "f" * 40 + "_v2.mr23", files["123.thum_002.png"])
    cache = sqlite3.connect(tmp_path / "Cache.db")
    cache.execute("create table cfurl_cache_response (request_key)")
    cache.executemany("insert into cfurl_cache_response values (?)", [
        (stickers.SERVER + "123.icon_on.png",), (stickers.SERVER + "456.icon_off.png",),
        ("https://example.com/789.png",)])
    cache.commit()
    cache.close()
    fetched = []

    def fetch(name, method="GET"):
        fetched.append((method, name))
        content = files.get(name)
        return len(content) if content and method == "HEAD" else content

    monkeypatch.setattr(stickers, "fetch", fetch)
    return files, fetched


def download(data, out):
    return stickers.main(["download", str(out), "--data", str(data)])


def test_downloads_only_exported_emoticons(data, server, tmp_path):
    out = tmp_path / "out"
    run(data, out)
    assert download(data, out) == 0
    assert [n for n in exported(out) if n.startswith("d")] == [
        "dddddddd/001.webp", "dddddddd/002.webp",
        "dddddddd/stills/001.png", "dddddddd/stills/002.png"]
    assert (out / "dddddddd/001.webp").read_bytes() == MOVING
    assert ("GET", "456.emot_001.webp") not in server[1]


def test_second_download_and_export_add_nothing(data, server, tmp_path):
    out = tmp_path / "out"
    run(data, out)
    download(data, out)
    before = exported(out)
    server[1].clear()
    assert download(data, out) == 0
    assert not [n for method, n in server[1] if method == "GET" and "emot" in n]
    assert run(data, out) == 0
    assert exported(out) == before


def test_numbers_an_animation_that_was_exported(data, server, tmp_path):
    add(data, "d" * 40, "e" * 40 + "_v2.mr23", server[0]["123.emot_001.webp"])
    out = tmp_path / "out"
    run(data, out)
    download(data, out)
    assert (out / "dddddddd/001.webp").read_bytes() == MOVING
    assert ("GET", "123.emot_001.webp") not in server[1]


def test_numbers_stills_of_the_same_length(data, server, tmp_path):
    first, second = picture("green"), picture("lime")
    assert len(first) == len(second) and first != second
    server[0]["123.thum_002.png"] = second
    add(data, "d" * 40, "f" * 40 + "_v2.mr23", second)
    out = tmp_path / "out"
    run(data, out)
    download(data, out)
    assert (out / "dddddddd/stills/001.png").read_bytes() == first
    assert (out / "dddddddd/stills/002.png").read_bytes() == second


def test_reports_a_damaged_download(data, server, tmp_path, capsys):
    server[0]["123.emot_001.webp"] = server[0]["123.emot_001.webp"][:-40]
    out = tmp_path / "out"
    run(data, out)
    assert download(data, out) == 1
    assert "123.emot_001.webp" in capsys.readouterr().err
    assert "dddddddd/002.webp" in exported(out)


def test_converts_to_gif(tmp_path):
    frames = []
    for left in (0, 20):
        frame = Image.new("RGBA", (60, 60), (0, 0, 0, 0))
        frame.paste((255, 0, 0, 255), (left, 0, left + 20, 60))
        frames.append(frame)
    # Pillow drops the transparency of these frames when it writes a WebP file.
    source = tmp_path / "001.png"
    frames[0].save(source, save_all=True, append_images=frames[1:], duration=[100, 250], loop=4)
    stickers.convert(source, tmp_path / "001.gif")
    with Image.open(tmp_path / "001.gif") as gif:
        assert (gif.n_frames, gif.info["loop"]) == (2, 0)
        for number, duration in enumerate((100, 250)):
            gif.seek(number)
            assert gif.info["duration"] == duration
            shown = gif.convert("RGBA")
            assert shown.getpixel((number * 20 + 5, 5)) == (255, 0, 0, 255)
            assert shown.getpixel((25 - number * 20, 5))[3] == 0


def test_gif_keeps_faint_areas_but_not_faint_edges():
    frame = Image.new("RGBA", (60, 60), (0, 0, 0, 0))
    frame.paste((0, 0, 0, 60), (0, 0, 30, 60))
    frame.paste((0, 0, 0, 60), (40, 0, 42, 60))
    frame.paste((0, 0, 0, 255), (42, 0, 60, 60))
    shown = stickers.gif_frame(frame)
    assert [shown.getpixel((x, 30)) == 255 for x in (10, 35, 41, 50)] == [False, True, True, False]


def test_gif_rounding_errors_do_not_add_up(tmp_path):
    frames = [Image.new("RGB", (9, 9), (i * 20, 0, 0)) for i in range(10)]
    frames[0].save(tmp_path / "a.webp", save_all=True, append_images=frames[1:], duration=84)
    stickers.convert(tmp_path / "a.webp", tmp_path / "a.gif")
    total = 0
    with Image.open(tmp_path / "a.gif") as gif:
        for number in range(gif.n_frames):
            gif.seek(number)
            total += gif.info["duration"]
    assert total == 840


def test_makes_missing_gifs(data, tmp_path, capsys):
    out = tmp_path / "out"
    run(data, out)
    stickers.main(["gif", str(out)])
    assert (out / "aaaaaaaa/gifs/moving_v2.gif").read_bytes().startswith(b"GIF89a")
    capsys.readouterr()
    stickers.main(["gif", str(out)])
    assert capsys.readouterr().out == "new GIFs: 0\n"


def test_no_emoticons(tmp_path):
    with pytest.raises(SystemExit, match="no KakaoTalk emoticons"):
        run(tmp_path, tmp_path / "out")


def test_sheet(data, tmp_path):
    out = tmp_path / "out"
    run(data, out)
    stickers.main(["sheet", str(out), str(tmp_path / "sheet.png")])
    with Image.open(tmp_path / "sheet.png") as sheet:
        assert sheet.size == (900, 172)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q", *sys.argv[1:]]))
