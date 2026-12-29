<!-- 🤖🤖🤖🤖🤖🤖 -->

# Photo organizer research

Measured on 2026-12-29 on an Apple M5 Pro with 64 GB of memory, on three
folders of an iCloud photo export on an external SSD.

## The photo set

| | Count |
| --- | --- |
| Photo files | 6,908 |
| Distinct photos | 6,835 |
| Photos an agent may review, without hidden and deleted ones | 6,664 |
| GIFs, not processed by the scripts | 1,317 |

About 1,460 stills have a video with the same name, which makes them likely
Live Photos.

## Offline analysis with Apple Vision

macOS includes on-device models for every signal the skill needs offline. They
need no download and read HEIC directly.

| Step | Measured time |
| --- | --- |
| Scan 6,908 files | 1.2 s (file list already cached by macOS) |
| Rescan with no changes | 0.3 s |
| Analyze 6,385 photos | 159 s, 40 photos/s, 0 failures |

An earlier full read had already put many of these files in the macOS file
cache. From a cold start the 14 GB of photos take about 6 minutes to read,
because the drive delivered 39 MB/s. It is connected at 480 Mb/s (USB 2.0).

Findings:

- **Similar shots:** 894 groups hold 2,991 photos, so 2,097 photos are not the
  top pick. In the five groups inspected by eye, four were correct and one
  mixed different cookbook pages. `group` now skips pictures of text.
- **Threshold:** the feature print distance decides how much is grouped. On all
  photos, text included, a distance of 0.4 left 1,312 photos that were not the
  top pick, 0.6 left 2,205 and 0.8 left 2,958. The default of 0.6 needs more
  checking by eye.
- **Utility flag:** it marks 3,139 photos. In a sample of 20 it caught
  documents, screenshots and price tags, but also photos of projects, tools,
  plants and rooms. It cannot decide deletions.
- **Aesthetic score:** low scores found blurry and accidental photos. 251
  photos score below 0. A sample also held a cat in low light, so these need
  review too.
- **Labels:** good enough for broad categories such as cat, food, document and
  screenshot. They don't capture meaning, such as "a project I made".

## Agent analysis

These are estimates for 6,664 photos, made before the trial below. Image tokens are
`ceil(width / 28) * ceil(height / 28)`. Prices are the
[API list prices](https://platform.claude.com/docs/en/about-claude/pricing)
per million input/output tokens: Opus 5.6 $4/$20, Sonnet 5.6 $2/$10, Haiku 5.5
$0.10/$0.50. The Batch API halves them.

| Approach | Input tokens | Output tokens | Opus 5.6 | Sonnet 5.6 | Haiku 5.5 |
| --- | --- | --- | --- | --- | --- |
| Each photo at full resolution | 32.3 M | 0.53 M | $140 | $70 | $3.50 |
| Each photo at 768 px | 4.3 M | 0.53 M | $28 | $14 | $0.70 |
| Sheets of 20 at 256 px, short verdicts | 0.67 M | 0.10 M | $4.70 | $2.30 | $0.12 |
| Similar groups at 512 px | 1.06 M | 0.04 M | $5.00 | $2.50 | $0.13 |

Time, assuming 7.25 s per 1,000 output tokens and 5 s of overhead per turn:

| Approach | One agent | Four agents in parallel |
| --- | --- | --- |
| Each photo at 768 px, 20 per turn | about 1.5 hours | about 25 minutes |
| Sheets plus similar groups | about 1 hour | about 15 minutes |

The estimates leave out thinking tokens and the conversation history that
Claude Code resends each turn. Inside Claude Code the work counts against plan
limits instead of API prices. Time a run of 200 photos before the full run.

## Trial of the agent review

Two Sonnet agents reviewed 199 photos on 31 sheets on 2026-12-29. They took 29
and 31 seconds. One agent then redid the 25 group sheets with clearer
instructions, plus 3 second-look sheets, in 43 seconds.

| Why the photo was sent | Keep | Archive | Delete |
| --- | --- | --- | --- |
| Similar group | 36 | 43 | 0 |
| Value unclear | 16 | 16 | 3 |
| Category unclear | 14 | 1 | 0 |
| Possibly text | 1 | 9 | 5 |
| Low score | 1 | 5 | 9 |
| Settled offline as text | 1 | 6 | 13 |
| Settled offline as clear | 19 | 1 | 0 |

- **Offline and agent agree on 25 of 40 settled photos.** Offline archives all
  text, while the agent deletes most of it as memes and old screenshots. For
  clear photos the decision matched on 19 of 20.
- **The offline top pick was kept in 14 of 25 groups**, so offline scores can
  make a shortlist but not the final pick.
- **Verdicts vary between runs.** With changed instructions, 65 of 79 group
  photos got the same decision.
- **A full run is about 1,000 sheets.** At the trial's speed that is about 35
  minutes for one agent, or under 20 minutes for two.
- **Plan usage** rose by one displayed percentage point, both for the 5-hour and
  the weekly limit of a Max plan. That includes the main session's own work.
  The rounding allows up to two points, so a full run could use up to about 35.

The table above predates the owner's rules in [SKILL.md](SKILL.md). An agent
then redid 17 of the sheets with those rules. The 199 photos ended as 83 keep,
78 archive and 38 delete: 29 screenshots, 4 documents and 5 accidental shots.
All 11 memes and comics were archived. Every deletion was checked by eye and fit
the rules of that run, which still deleted documents. The current rules keep
them.

## Full run of the agent review

Ten Sonnet agents, up to four at a time, reviewed the remaining 1,008 sheets on
2026-12-29. Each batch of 79 to 107 sheets took 2.5 to 5 minutes. An Opus agent
then judged 68 unsure photos on 29 larger sheets in about a minute.

- **Plan usage:** the run used about 6 points of the 5-hour limit and 1 point of the
  weekly limit of a Max plan, far less than estimated.
- **Duplicates need a distance check.** Agents called some shots duplicates that
  showed another pose. In an inspected batch, most pairs above a feature print
  distance of 0.28 differed, so `settle` archives everything above 0.25.
- **Large groups are not fully seen.** An agent sees at most 6 shots of a group.
  The others are archived, or deleted when their distance to a kept shot is at
  most 0.2.

## Comparing photos after analysis

- **All pairs** of 6,664 photos are 22 million comparisons, which rules out an
  agent. Feature prints make the comparison cheap offline.
- **Pairs inside the similar groups** are 10,064 comparisons, because the
  largest group holds 62 photos.
- **One sheet per group** is 894 decisions. Large groups need several sheets,
  with the winners compared at the end.
- **Scores from separate agent calls** drift, so don't rank photos across calls
  by an absolute score. Compare photos in the same image instead.

## Existing skills

None of these was installed or run. The descriptions come from their READMEs.

| Skill | Fits | Missing |
| --- | --- | --- |
| [kairothq/claude-photo-sorter](https://github.com/kairothq/claude-photo-sorter) (MIT) | Categories from contact sheets, copies, `_Review` folder for duplicates and bursts | Quality-based pick, junk detection |
| [Soodej/photo-organizer-skill](https://github.com/Soodej/photo-organizer-skill) (MIT) | Dates, duplicates, Live Photos, `To delete` folder, plan before every action | Content categories |
| [dkreinov/skill_photo_album](https://github.com/dkreinov/skill_photo_album) (MIT) | Clusters first, then judges and pairwise duels for the best shot | Built for photo books; no categories or junk list |

## Offline tools

| Tool | Fits | Concern |
| --- | --- | --- |
| Apple Vision (used here) | Scores, labels, faces, similarity, HEIC; built in | macOS only; fixed models |
| [facet](https://github.com/ncoevoet/facet) (MIT) | Closest full tool: categories, burst picks, junk sweep, `--copy-keepers` | Large install; some default models are non-commercial; Live Photos not mentioned |
| [bppicker](https://pypi.org/project/bppicker/) (MIT) | Burst clusters, scores, copies; states about 13 minutes for 6,000 photos | No categories or junk list |
| [snapsift](https://github.com/CVERInc/snapsift) (MIT) | Same Apple models, careful deletion rules | Works on an Apple Photos library, not folders |
| [czkawka](https://github.com/qarmin/czkawka) | Fast duplicate and similar image search | No quality ranking or categories |
| [KaMeRa](https://github.com/pinnadel/kamera) | Learns from the user's own keep and reject choices | No open source license; made for RAW |

## Recommendation

Use both approaches in sequence. Apple Vision scores and groups everything in
minutes, for free and in private. The agent then decides what needs judgment:
the category, whether a photo is useless, and the best shot of each group.

Building this is worth it over adopting a skill, because no skill reviewed
covers all four needs. Try facet first if a graphical tool is preferred.
