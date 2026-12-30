# chicken

Personal automations, run via GitHub Actions. Each automation lives in its
own top-level folder (scripts, config, its own README) so it can be copied
into another repo on its own; only the corresponding workflow file has to
live under `.github/workflows/` per GitHub's requirements.

## Automations

- [ebay-watch](ebay-watch/) — watches specific eBay or Yahoo Auctions Japan items
  for price drops and new auctions, and collects broad searches into a daily
  listing digest. See [ebay-watch/README.md](ebay-watch/README.md).

## Skills

Personal Claude Code skills for use in any project live in [skills/](skills/).
To make one available everywhere, symlink its folder into `~/.claude/skills/`:

```
ln -s "$PWD/skills/comment-style" ~/.claude/skills/comment-style
```

- [comment-style](skills/comment-style/SKILL.md) — style rules for code
  comments and documentation.
- [kakao-stickers](skills/kakao-stickers/SKILL.md) — exports emoticons from the
  KakaoTalk Mac app as GIF, WebP and PNG files, one folder per pack.
- [photoorganizer](skills/photoorganizer/SKILL.md) — sorts folders of phone photos and videos,
  picks the best of similar shots, names them, and copies them to keep and
  archive folders by category.
- [wechat-stickers](skills/wechat-stickers/SKILL.md) — exports stickers from the
  WeChat Mac app as GIF and PNG files, and sorts them into sets.

Skills that only apply to this repo live in `.agents/skills/` instead.
