---
name: wechat-stickers
description: Export stickers (custom emoji, 表情包) from the WeChat Mac desktop app as normal GIF and PNG files. Use when the user wants to extract, save, back up or reuse their WeChat or Weixin stickers.
---
<!-- 🤖🤖🤖🤖🤖🤖 -->

# WeChat sticker export

`scripts/stickers.py` decrypts the stickers that the WeChat Mac app stores on
disk and copies them to a folder. It needs `uv` and WeChat 4, and was tested
with WeChat 4.2.1. It works offline and while WeChat is running.

```
skills/wechat-stickers/scripts/stickers.py ~/Pictures/wechat_stickers
```

Ask the user where to put the stickers if they haven't said. Run the same
command again later to add new stickers.

## Output

The script makes one folder per WeChat account, with these folders inside:

| Folder | Stickers | Source in the account folder |
| --- | --- | --- |
| `custom` | individual stickers, which are not from a store pack | `business/emoticon/Persist` |
| `store` | stickers from store packs | `business/emoticon/PersistStore` |
| `cached` | other stickers in WeChat's monthly cache | `cache/<month>/Emoticon` |

Each file keeps the name WeChat gave it, which is a string of 32 hex digits.

## Rules

- **Never change WeChat's folder.** The script only reads it.
- **Don't read WeChat's memory, re-sign the app or turn off System Integrity
  Protection** to get a key. The script doesn't need any of these.
- **Don't publish store stickers.** Their artists hold the copyright.

## Limits

- The script exports only stickers that WeChat has downloaded to this Mac. If
  one is missing, have the user scroll through the sticker panel in WeChat and
  run the script again.
- Pack names, captions and the order of favorites are in `emoticon.db`, which
  WeChat encrypts with a different key. The script doesn't read it, so it can't
  sort stickers by pack or tell favorites from other custom stickers.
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
