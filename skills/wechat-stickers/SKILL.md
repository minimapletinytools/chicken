---
name: wechat-stickers
description: Export stickers (custom emoji, 表情包) from the WeChat Mac desktop app as normal GIF and PNG files, and sort them into sets by character. Use when the user wants to extract, save, back up, group or reuse their WeChat or Weixin stickers.
---
<!-- 🤖🤖🤖🤖🤖🤖 -->

# WeChat sticker export

`scripts/stickers.py` decrypts the stickers that the WeChat Mac app stores on
disk, copies them to a folder, and sorts them into sets. It needs `uv`
and WeChat 4, and was tested with WeChat 4.2.1. The script works offline and while WeChat is running.

```
T="skills/wechat-stickers/scripts/stickers.py"
$T export ~/Pictures/wechat_stickers
$T sheets ~/Pictures/wechat_stickers SHEETS   # SHEETS is a temporary folder
$T group SHEETS                               # reads the sets from standard input
```

Ask the user where to put the stickers if they haven't said.

## Export

`export` makes one folder per WeChat account, with these folders inside:

| Folder | Stickers | Source in the account folder |
| --- | --- | --- |
| `custom` | individual stickers, which are not from a store pack | `business/emoticon/Persist` |
| `store` | stickers from store packs | `business/emoticon/PersistStore` |
| `cached` | other stickers in WeChat's monthly cache | `cache/<month>/Emoticon` |
| `sets/<set>` | stickers that `group` moved out of the other folders | |

Each file keeps the name WeChat gave it, which is a string of 32 hex digits.
Run `export` again later to add new stickers. It skips every sticker that is
anywhere in the account's folder, so the user can rename sets and move stickers
in Finder. A sticker that the user deleted comes back.

## Group into sets

WeChat's files don't say which pack a sticker is from, so you group the stickers
by looking at them.

1. Tell the user that reading the sheets uploads the stickers to Anthropic, and
   that custom stickers can include their own photos. Get a yes.
2. Run `sheets`. It draws the stickers without a set on numbered sheets of 48,
   and `sheet-sets.png` with examples of the existing sets. It also prints which
   stickers come from the same Photoshop document. Those are almost always from
   the same set, but most sets have several documents.
3. Read every sheet. Put stickers in one set when they show the same characters
   in the same drawing style. Enlarge the stickers that you can't tell apart.
4. Pass one line per set to `group`, such as `Green dino: 1 4 7-9`. Use the exact
   name of an existing set to add to it. `group` moves nothing if a line is wrong.
5. Leave stickers without a match where they are. `group` lists them; tell the
   user how many there are.

## Rules

- **Never change WeChat's folder.** The script only reads it.
- **Don't read WeChat's memory, re-sign the app or turn off System Integrity
  Protection** to get a key. The script doesn't need any of these.
- **Don't publish store stickers.** Their artists hold the copyright.

## Limits

- The script exports only stickers that WeChat has downloaded to this Mac. If
  one is missing, have the user scroll through the sticker panel in WeChat and
  run `export` again.
  If it is still missing, sending the sticker in a chat could make WeChat download it.
- Pack names, captions and the order of favorites are in `emoticon.db`, which
  WeChat encrypts with a different key. The script doesn't read it, so a
  set is a guess from the pictures, and the script can't tell favorites from
  other custom stickers.
- The script saves stickers in WeChat's own `wxgf` format as `.wxgf` files,
  without converting them.

## Encryption

WeChat encrypts each sticker with AES-128-CBC and PKCS#7 padding. The key is
also the IV:

```
key = md5(account number + wxid + "EMOTICON")
```

- The account number is in the file names in `app_data/net/kvcomm`, such as
  `key_<account number>_..._input.statistic`. The script tries every number it
  finds there. If none works, WeChat has probably removed those files; opening
  WeChat and logging in creates them again. `--number` sets the number by hand.
- The wxid is the name of the account folder without its last `_` part.
- WeChat names custom and cached stickers after the MD5 of the decrypted file.
  The script checks it, and reports a sticker that doesn't match as failed.

The key formula comes from
[Wechat-Emoticon-Export](https://github.com/Circumsized/Wechat-Emoticon-Export),
a Windows tool that finds the account number in WeChat's memory.

## Tests

```
uv run --script skills/wechat-stickers/tests/test_stickers.py
```
