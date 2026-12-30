---
name: photoorganizer
description: Sort folders of phone photos into categories, pick the best of similar shots, list useless photos, give photos descriptive names, and copy them to keep and archive folders. Use when the user wants to organize, cull, deduplicate or clean up photos or videos in one or more folders.
---
<!-- 🤖🤖🤖🤖🤖🤖 -->

# Photo organizer

This skill takes a list of folders, finds every photo in them recursively, and
copies them to a new folder, sorted into keep and archive by category. The
originals stay where they are.

[RESEARCH.md](RESEARCH.md) holds the measurements, cost estimates and tool
comparison behind this design.

## Status

| Stage | State |
| --- | --- |
| 1. Scan | works |
| 2. Offline analysis | works |
| 3. Group similar shots | works |
| 4. Agent review | works, run on 6,664 photos |
| 5. User review | works; corrections become examples for the agents |
| 6. Name and copy to `organized_photos` | works, run on 5,354 photos |

Don't improvise copies or deletions by hand.

## Rules

- **Never change the source folders.** Don't move, rename, edit or delete
  anything in them. The skill produces copies and a deletion list; the user
  deletes.
- **Never send hidden photos to a model.** Rows with `files.hidden = 1` come
  from the iCloud Hidden album. Analyze them offline only, and don't open them.
- **Tell the user before the agent review that it uploads photos to
  Anthropic**, and get a yes. Stages 1 to 3 run entirely on the Mac.
- **Compare full file contents before calling two files exact copies.**
  `files.hash` covers only the size and the first and last 64 KB.
- **Keep a Live Photo together.** A still and a `.MOV` with the same name in
  the same folder are one photo.

## Run the offline stages

The scripts need macOS 15 or later, the Xcode command line tools and `uv`.

```
P="skills/photoorganizer/scripts/photos.py"
$P scan FOLDER [FOLDER ...]
$P analyze
$P group
$P status
```

- `scan` lists the photos and reads the favorite, hidden and deleted flags from
  the `Photo Details*.csv` files of an iCloud export.
- `analyze` stores an aesthetic score, a utility flag, content labels, face
  quality and a feature print for each photo.
- `group` puts look-alikes taken within two minutes of each other in one group
  and ranks them. Rank 0 is the suggested pick. Favorites rank first. Pictures
  of text are left out, because two pages of a book look alike.

## The index, pausing and resuming

All results go to `~/.photoorganizer/index.sqlite`. Pass `--state DIR` before
the command to keep a separate index for another job.

- **To pause**, stop the command. At most the last 25 results are lost.
- **To resume**, run the same command again. `analyze` only processes photos
  that have no result.
- **When photos are added**, run `scan`, `analyze` and `group` again. A moved or
  renamed photo keeps its result, because results are stored by content.

`review.py` keeps its sheets and verdicts in the same index. An agent stores the
verdicts of a sheet as soon as it has read it, so `review.py tasks` always lists
exactly the work that is left. `review.py plan` skips photos that already have a
sheet.

## Run the agent review

Agents in this Claude Code session read the contact sheets, so the work counts
against the user's Claude plan. No script calls the API.

```
R="skills/photoorganizer/scripts/review.py"
$R plan --trial 200    # or without --trial for all remaining photos
$R tasks
```

1. Check the plan usage, and tell the user if the run could reach a limit.
2. Run `plan`. It settles photos with one clear subject offline, and makes
   sheets of the rest: 20 single photos at 256 px, or the best 4 shots
   of a similar group plus 2 others at 512 px. A trial also makes sheets of some
   settled photos, to measure how often the offline result is wrong.
3. Run `tasks`. It refuses to continue when an API key is set.
4. Start two Sonnet agents with separate task numbers, at most about
   100 sheets each.
   Tell each one to run `$R instructions`, read its sheets, and pipe its
   verdicts to `$R record ID`. Start new agents for the next sheets.
5. Run `second` for larger sheets of the photos marked `unsure`, and have an
   agent record those too.
6. Run `stats`, and compare a few sheets with their verdicts yourself.

## Get the user's corrections

1. Run `$R page` and open `~/.photoorganizer/review.html`.
2. The user changes wrong verdicts and presses "Download corrections".
3. Run `$R correct ~/Downloads/photo-corrections.json`.

A user verdict overrides every other verdict. `instructions` shows the
corrections to later agents as examples, so collect them before the full run.

## What to keep, archive and delete

These are the owner's rules. `review.py` rejects agent verdicts that break them.

- **Delete** only screenshots, accidental shots, things for sale, price tags,
  parking spots, clutter at home, exact copies, near-identical shots, and photos
  that iCloud lists as recently deleted.
- **Keep** documents, including receipts and pages of cookbooks.
- **Archive** memes and comics, including screenshots of them.
- **Similar shots:** keep the nicest one of each subject. Delete the shots that
  nearly equal it, and archive those with another pose or angle.
- **Archive** photos of house repairs, the owner's car and the owner's equipment.
- **Everything else** is kept or archived, never deleted.

"Delete" puts a photo on the deletion list. `review.py deletions` writes the list
to `~/.photoorganizer/deletion-list.csv`, with the videos of Live Photos, and
leaves out favorites. The skill deletes no files.

## Name the photos

Copies get a descriptive name, which agents write from contact sheets. A group of
similar shots shares one name.

1. Run `$R name`. It makes sheets of 20 photos that have no name yet.
2. Start Sonnet agents with separate task numbers, about 45 sheets each. Tell each
   one to run `$R instructions --naming` and to pipe its names to `$R record ID`.
3. Run `$R name` again after the user's corrections: a photo that was on the
   deletion list has no name.

## Copy the photos

```
O="skills/photoorganizer/scripts/organize.py"
$O /Volumes/DRIVE/organized_photos            # preview
$O /Volumes/DRIVE/organized_photos --apply    # copy
```

1. Load the user's corrections and name the photos first.
2. Run the preview and show the user the counts, the size and the destination.
3. Run with `--apply` only after the user approves.

The script makes `keep/<category>/` and `archive/<category>/`. A copy is named
`2025-05-04 black cat on patio IMG_1234.HEIC`: the date, the description and the
original name. Similar shots share the date, description and category, so they
sort together. Live Photo videos go with their photo. Photos with the verdict
`delete` are not copied. They stay in the source folders, like every original.

Stickers, animated or still, go to `stickers/<set>/` under their original names.
Write `{set: [paths]}` to `~/.photoorganizer/stickers.json` and pass it once with
`--stickers`. To find the sets, draw contact sheets of the GIFs and of the small
images in number order: a set was usually saved in one go. The scan skips GIFs,
so exclude hidden and deleted ones yourself, with the `Photo Details` CSV files.
A still sticker leaves `keep` or `archive`.

The script compares every copy with its original. An interrupted run continues
when started again. After verdicts change, another run copies what is missing and
removes outdated copies, but only copies that it made and whose original still
exists.

## Videos

`videos.py` sorts videos into animals, woodworking, accidental and other from six
frames each. It needs ffmpeg and doesn't listen to the sound.

```
V="skills/photoorganizer/scripts/videos.py"
$V scan FOLDERS
$V sheets         # 8 videos per sheet
$V tasks
$V page           # writes ~/.photoorganizer/video-review.html
$V choices ~/Downloads/video-choices.json
$V delete         # lists the files, deletes nothing
```

1. Give Sonnet agents about 19 sheets each. Tell each one to run `$V instructions`
   and to pipe its verdicts to `$V record ID`.
2. Look at all accidental and animal videos yourself, and at a sample of the rest.
3. The user picks for each video: `keep` copies it to `organized_photos/videos/`,
   `archive` leaves it where it is, and `delete` removes the original file.
4. Load the choices. Run `organize.py` for the copies: preview first, as above.
5. Show the user the output of `$V delete`: the files, their number and the size.
   Say that deletion can't be undone. Only after the user confirms that list, run
   `$V delete --apply --files NUMBER`.

A suggestion on the page never deletes anything. Only a loaded choice does. The
script stops if the number differs or a file changed since the scan, and logs each
file to `~/.photoorganizer/deleted-videos.csv`.
