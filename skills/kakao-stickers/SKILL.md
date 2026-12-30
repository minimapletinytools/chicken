---
name: kakao-stickers
description: Export emoticons (stickers, 이모티콘) from the KakaoTalk Mac desktop app as normal GIF, WebP and PNG files, one folder per pack. Use when the user wants to extract, save, back up or reuse their KakaoTalk or Kakao emoticons.
---
<!-- 🤖🤖🤖🤖🤖🤖 -->

# KakaoTalk emoticon export

`scripts/stickers.py` decodes the emoticons that the KakaoTalk Mac app stores on
disk and copies them to a folder. It needs `uv`, and was tested with KakaoTalk
26.11.0. The script works while KakaoTalk is running. Only `download` uses the internet.

```
T="skills/kakao-stickers/scripts/stickers.py"
$T export ~/Pictures/kakao_stickers
$T download ~/Pictures/kakao_stickers         # ask the user first
$T gif ~/Pictures/kakao_stickers
$T sheet ~/Pictures/kakao_stickers SHEET.png   # SHEET.png is a temporary file
```

Ask the user where to put the emoticons if they haven't said.

## Export

`export` makes one folder per pack:

| Folder | Emoticons |
| --- | --- |
| `<pack>` | animated emoticons, as WebP, 360 pixels wide in the packs tested |
| `<pack>/stills` | a still picture of each emoticon, as PNG, at most 210 pixels wide in the packs tested |

| `<pack>/gifs` | the animated emoticons that `gif` converted |

A new pack's folder is named after the first 8 characters of KakaoTalk's folder
name, such as `1a2b3c4d`. Each file keeps KakaoTalk's name, which is a hash,
until `download` numbers it.

Run `export` again later to add new emoticons. It skips every emoticon whose
content is anywhere in the destination, and finds a pack by the emoticons in its
folder, so the user can rename folders and files. An emoticon that the user
deleted comes back.

## Name the packs

1. Tell the user that reading the sheet uploads the pictures to Anthropic.
2. Run `sheet`. It draws up to six emoticons of every pack next to the name of
   the pack's folder.
3. Read the sheet, and rename the folders that still have a hash as their name
   after the characters in them, such as `Yellow leaf chick`. Don't rename a
   folder that already has a normal name.

## Download the missing animations

KakaoTalk saves the stills of a pack when the user opens the pack in the emoticon
panel, but not all of its animations: the test Mac had stills for 13 packs and
animations for only 2 of them. `export` prints how many of each a pack has.

`download` gets the missing animations from `item.kakaocdn.net`, the server that
KakaoTalk uses. It needs no login.

- Tell the user how many packs miss animations, and get a yes before you run it.
  An animation is about 250 KB.
- It downloads only emoticons whose still is in the destination. The server has
  more emoticons than KakaoTalk shows for some packs, and the user may not have
  those. Don't remove this limit.
- It reads the pack IDs from KakaoTalk's web cache, `Cache.db`. If a pack is
  missing from the output, have the user open it in KakaoTalk and run `export`
  and `download` again.
- It renames the stills and animations to their number in the pack, so
  `stills/003.png` is the still of `003.webp`. It keeps names that the user chose.
- Some packs have no animations, such as the first Kakao Friends pack and the
  mini emoticons.

## Convert to GIF

`gif` converts every animation without a GIF, and keeps the WebP file. The GIFs
have the same size, frames and timing, with these differences:

- They repeat forever. The WebP files stop after 4 loops in the packs tested.
- Each frame has at most 255 colors, and the edges have no half-transparent pixels.

## Rules

- **Never change KakaoTalk's folder.** The script only reads it.
- **Don't publish the emoticons.** Their artists hold the copyright, and most
  packs are sold.

## File format

KakaoTalk stores the emoticons in
`~/Library/Containers/com.kakao.KakaoTalkMac/Data/Library/Caches/Items/<hash>/Packages/<pack hash>/`.
The PNG files are normal images with a different extension. In the animated WebP
files, the first 128 bytes are XORed with the output of three linear-feedback
shift registers. The registers start from a key that is the same for every account.

The algorithm comes from
[kakaotalk-emoticon-decrypter](https://github.com/naijun0403/kakaotalk-emoticon-decrypter)
(MIT license) and
[kakao_emoticon_decrypt](https://github.com/7k1nx34b/kakao_emoticon_decrypt).

## Tests

```
uv run --script skills/kakao-stickers/tests/test_stickers.py
```
