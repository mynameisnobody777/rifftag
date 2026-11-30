# What RiffTag does, in detail

The long version: every feature, and why it behaves the way it does.
For a summary, see the [README](../README.md).

## State

**Working now:** folder tree, recursive scan with background tag reading, the
folder-structure file list with colour-coded rows and in-grid tag editing, all
three tabs (Rename / Multi File Tag Editor / Get Tags from File Name), the full
5-tab Tag Editor dialog with cover art, Test/Rename/Undo, folder.jpg embed and
extract, and the Tools menu (auto-fill track #, Artist→Album Artist, strip
leading "The", trim spaces).

The Tag Editor matches the original's single-file workflow: an **editable File
box** at the top that renames on save, a two-column General tab with the File
information panel beside it, **Save and Prev / Save / Cancel / Remove Tag /
Save and Next** along the bottom so an album can be worked through without the
dialog closing, and a Play button that hands the track to the desktop's default
player. Double-clicking a row opens single-file mode; "Edit All Supported Tag
Fields" opens the whole selection at once. Prev/Next walk every file on screen,
not just the selection.

A **quick-tools toolbar** carries the strip Dave uses from the original:
refresh, search-subfolders, select all/none/invert, the check-box mode toggle,
move up/down, edit tags, remove tags, play, folder.jpg in and out, the
**track #** format dropdown and **Auto Fill Track # / Episode #**.

**Selection works both ways.** Ctrl/Shift highlighting by default; View → "Use
check boxes to select files" switches to ticks, which survive scrolling and
clicking elsewhere, with a tri-state tick on each folder row. In tick mode the
ticks are what every action uses, and the highlight is ignored.

**Online album lookup** (the globe button, Ctrl+W) ports the feature, not the
sources. freedb shut down in 2020 and Amazon's product API is gone, so:
**MusicBrainz** is the default and needs no account, with cover art from the
Cover Art Archive; **Discogs** needs a free personal access token from
discogs.com/settings/developers, pasted into Options → Discogs access token.
The dialog prefills from the tags the files already carry (or the folder name
when they have none), searches, lists the releases, then lines the fetched
titles up against the files positionally — with Move title ↑/↓ to fix an
offset — and writes only the fields you tick.

**Movie and TV lookup** (Tools → Get movie / TV info from TMDB…,
Ctrl+Shift+W; added 2026-11-28) does the same for video files, from
**TMDB**. It needs a free API key (themoviedb.org → Settings → API) pasted
into Options → TMDB API key; the short v3 key and the long v4 read token both
work. IMDb was ruled out (no API; scraping breaks its terms) and TheTVDB is
TV-only with subscription-tied keys. The search page prefills from the file
name — `Title (Year)`, `Title.Year.1080p…`, `Show - S01E02`, `1x02` — and
picks Movie or TV from it. **Movies** are walked one file at a time: write or
skip, and the next file comes up already searched. **TV** looks the show up
once and matches every selected file to an episode by the season/episode in
its name (editable in the table). It writes title, year, genre, description
(as Comment), show / season / episode / `S01E02` for TV, and the poster
(season poster preferred) as cover art. Plex reads these when its own online
match finds nothing, which is the home-video case. About carries the
attribution TMDB's API terms require. The toolbar button is a drawn movie
camera (beside the globe), drawn so it looks the same on Windows, which has no
theme icons.

**Embed subtitles into MKV** (Tools menu; added 2026-11-28, the first item
gleaned from FileBot): sidecars named `Movie (Year).srt` / `.eng.srt` /
`.en.forced.srt` / `.en.sdh.srt` (also .ass/.ssa) become subtitle tracks with
language, name and forced / hearing-impaired flags. Unlike every other edit
this **rewrites the file** (a remux — mkvpropedit cannot add tracks):
mkvmerge copies everything into a hidden temp file beside the original, it is
verified (same video/audio tracks, exactly N new subtitle tracks) and then
swapped in atomically; any failure deletes the temp and leaves the original.
Free space is checked first. Languages already inside are skipped. Non-UTF-8
.srt is passed as windows-1252. Sidecars are kept unless "delete" is ticked
(deleted only after a verified swap). MP4 is left alone on purpose: Plex reads
.srt beside an MP4, and an ffmpeg remux risks the iTunes tags. Engine:
`rifftag/subtitles.py`; window: `gui/subembed.py`. "Already inside" lists
every subtitle track in the file (`Plan.inside`, from `mkvmerge -J`, track
name or language + Forced/SDH) even when no sidecars exist — until
2026-11-29 it only listed sidecars that were already embedded, so a film
carrying ENG + ENG SDH showed a blank column.

**Download subtitles** (Tools menu and the file-list right-click; added
2026-11-29, unreleased). OpenSubtitles.com REST API v1, client in
`rifftag/opensubs.py`, window in `gui/subdownload.py`, account in Options →
OpenSubtitles account (`AccountDialog`). Each user brings their own **consumer
API key** (opensubtitles.com/consumers) plus username + password — searching
needs only the key, `POST /download` needs a login token. Settings keys:
`opensubs_key/user/password` (plain text, said in the window),
`opensubs_token/_token_time/_host` (token reused for 23 h; `/login` can return
a different `base_url`, e.g. vip-api, and the token is only good there),
`opensubs_lang`, `opensubs_embed`. Search order (`OpenSubtitles.search`): (1) file **hash** (`movie_hash`,
first+last 64 KiB + size) — but any RiffTag tag write or embed changes those
bytes, so in an edited library this rarely hits; (2) **identify the film**:
`GET /features?query=&type=movie|tvshow&year=` → `pick_feature` (same
normalised title, same year, most subtitles) → `GET /subtitles?tmdb_id=` (TV:
`parent_tmdb_id` + season/episode; `imdb_id` if no TMDB id); (3) only if that
finds nothing, the loose `?query=` search, filtered to matching titles.
**Why step 2 exists (2026-11-29, live):** `?query=the man who invented
christmas&year=2017` returned 4,641 hits whose first 50 were only 10 for that
film (Mark Felt: The Man Who…, The Christmas Cottage…); ranking by downloads
then pre-picked the wrong film. By `tmdb_id=450322`: 10 of 10 correct. The
window passes the file's `year` tag for files renamed to a bare title.
`search` returns a `Found` list whose `.note` says what was searched and
which route answered; the window shows it as the Status tooltip, and in the
status line when nothing was found. Added after Dave once saw "nothing" for
a film that searches fine (2026-11-29, not reproduced — most likely a RiffTag
window started before that day's reinstall).
Ranking: exact-match → human-made → non-SDH → downloads. Params must be
sorted + lower-case or the API redirects. Saves `Name.<639-2>.srt` (`eng`,
`.sdh`, never overwrites: `.eng.2.srt`), which `subtitles.parse_sidecar`
reads back — so for MKVs the window hands straight to Embed subtitles (the
safe remux); it never touches a video itself. Quota: 406 or `remaining: 0` → `QuotaError`, stops the batch.
**Gotchas:** the official docs (Stoplight) are JS-only and could not be
fetched; the API facts came from subliminal 2.8's `opensubtitlescom.py`
(`pip download subliminal`). Working live since 2026-11-29 (Dave
downloaded and embedded for The Man Who Invented Christmas). Live API checks
can be re-run with Dave's key read from `~/.config/rifftag/RiffTag.conf`
(searching costs no download quota). `tmdb.guess` turns dots to
spaces ("Mr. Robot" → "mr robot"), fine for OpenSubtitles' fuzzy search.

**Lyrics / Subs button + Customize toolbar** (2026-11-29). The labelled
Lyrics dropdown became "Lyrics / Subs" (shortened from Subtitles to save
width) and carries Download / Embed
subtitles (Dave's pick over a new tab or another icon). Options → Customize
toolbar… (`gui/toolbarprefs.py`) ticks items on/off by key
(`MainWindow.toolbar_items`, QSettings `toolbar_hidden` = JSON list; absent =
defaults, `TOOLBAR_DEFAULT_HIDDEN` = the optional subtitles icon). Order is
fixed; separators show only between visible groups. **Gotcha:** Qt disables
the shortcut of a hidden QAction, so toolbar shortcuts (Ctrl+A, Ctrl+F5,
Alt+Up/Down, Ctrl+W) live on window-level actions (`toolbar_shortcuts`), not
the buttons — never put the same shortcut on both (ambiguous = neither fires).
The "Use check boxes" button has a drawn icon (`theme.checkbox_icon`, tick in
a square, text colour, redrawn on theme change): the theme's "checkbox" name
resolved to the same green tick as Release Check. "Track #" is capitalised.
Dave may commission a custom icon set later.
(Tests never touch Dave's real settings: `tests/conftest.py` points
`XDG_CONFIG_HOME` at a temp dir before PyQt loads.)

**Right-click menu on the file list** (2026-11-29): Play, Edit tags…, Download
subtitles… (videos), Embed subtitles into MKV… (mkv/mka/webm), Delete file….
Delete = Trash via `QFile.moveToTrash` after a Yes/No defaulting to No; a
refusal leaves the file and reports it, never unlinks. Rows leave via
`FileListModel.remove_paths` (Show All cannot bring them back). Sidecars are
not deleted with the film.

**Plex / Jellyfin naming and episode pictures** (2026-11-28, 0.6). Two ways,
on purpose — Dave likes a program to offer more than one route:

* *In the TMDB window*, "After writing": **Rename** — movies to `Title (Year)`,
  episodes to `Show - 1x01 - Title` (Dave's form; Plex and Jellyfin share it)
  or `Show - S01E01 - Title` — and **save the picture beside the file** as
  `<same name>.jpg`, which Plex and Jellyfin use as the thumbnail. TV also
  chooses the **picture**: the season poster for all, or **each episode's own
  still** (TMDB's 16:9 frame, `still_path` in the season data; fetched per
  episode on the worker; an episode without one falls back to the poster).
  Choices are remembered (QSettings `tmdb_*`). Hidden in fill-only mode
  (renaming under an open Tag Editor would strand it).
* *In the Rename tab*: new variables **%sxe** (`1x01`) and **%see**
  (`S01E01`) — needed because %snr/%enr are zero-padded counters ("01x01") —
  and four presets (`%2 (%4)`, `%swt - %sxe - %2`, `%swt - %see - %2`,
  `%swt\Season %snr\%swt - %see - %2`), appended once to an existing saved
  list (`video_presets_added`).

Both rename through `renamer.plan/apply`, so clashes, NTFS case-only renames
and undo work as for music, and **video sidecars now travel with any rename**:
`renamer.VIDEO_SIDECAR_SUFFIXES` (.srt .ass .ssa .sub .idx .jpg .png .nfo)
match `<stem>.<anything>.<ext>`, so `Heat (1995).eng.srt` follows the film.
Colons: Tag&Rename's rule turns `:` into `_` (pinned by a test, kept for
music); TMDB renames pass `RenderOptions(colon_dash=True)` so "Star Trek:
Picard" becomes "Star Trek - Picard".

**Video in the player** (added 2026-11-28, 0.6): the corner player stays the
remote; when the current file has video a separate window opens
(`gui/videowindow.py`, geometry remembered) with its own bar — play/pause,
seek, a Subtitles picker for embedded tracks, full screen. Keys: Space, F /
double-click, Esc, ←/→ 10 s, ↑/↓ 1 min. Closing it stops playback. Decoding is
Qt Multimedia's: GStreamer on Linux (needs gstreamer1.0-libav for H.264/HEVC,
present on Dave's Mint), FFmpeg in the Windows wheels. Gotchas: on Qt 6.4
`QMediaPlayer.tracksChanged` can fire before subtitle tracks exist, so the
list is re-read on LoadedMedia/BufferedMedia; and `QMediaMetaData.keys()` on a
subtitle track **segfaults** the GStreamer backend — use `stringValue` /
`value` only. Playback trials made offscreen still play sound through the
speakers: mute them.

**Lookups from the Tag Editor** (double-click a file; added 2026-11-28):
**Album lookup…** and **Movie/TV lookup…** open the same two dialogs in
*fill-only* mode — their button reads **Use in Editor**, nothing is written,
and the answer fills and ticks only the fields it found (plus the art) in the
editor, where Save / Save and Next writes them. Fields typed by hand first
survive (`TagEditorDialog.fill_from`, unlike `copy_from`, which blanks what the
source lacks). A lone file against a whole album starts at its own track —
matched by title, else track number — with Move title ↑/↓ to step, and Track #
total comes from the album, not "of 1". Single-file editing only.

**Why the first write to an MP4 takes a minute:** most MP4s are "fast start" —
the index (`moov`) sits before the video with no spare room, so growing the
tags (a poster, especially) shifts the whole file: ~1 min for 2 GB on the USB
disk. mutagen then leaves ~0.1% spare room inside `moov`, so every later edit
of that file is instant (measured on Coyote vs. Acme: 2 MB `free` after the
first write). Matroska is always edited in place. The writes run on a worker
thread with a status line saying so, and the dialog refuses to close mid-write.
Moving `moov` to the end to avoid the rewrite was considered and rejected:
atom surgery on Dave's films, and it makes them worse for streaming.

The folder tree renames in place: click, pause, click again (or F2), as in the
original. The three tabs sit **above** the file list, with the **colour key**
beside them.

**The top-left corner is a logo-and-player block** and the folder tree starts
*below* it, level with the file list — Tag&Rename gives its whole top strip to
the tag block, and this is the same visual separation without moving the tabs.
The block carries the lockup, a now-playing line, a seek bar with elapsed and
total, previous / play-pause / stop / next, a volume slider with a mute
button, and **Play all** (the whole list, starting at the selected row) and
**Play selected**. View → Player panel hides it.

The artwork is **painted as the block's backdrop**, not put in a label: Dave
composed Logo-05 with the mark in the upper part of a square and clear space
beneath it for exactly these controls, so the asset is cropped to the art
(rows 0–800 of 1254 — the last visible row is 758) and its own aspect ratio
becomes the art block. The panel scales it to its width, an empty
`logo_area` widget reserves that height in the layout, and the controls start
directly underneath. One asset covers both themes: it is a cut-out with no
backdrop, the same call as the emblem and the wordmark.

The **transport glyphs are drawn, not themed**. Desktop icon sets are the
wrong source for these: Dave's reads near-white, which all but vanished
against the light theme's window. `transport_icon()` paints the five shapes in
the palette's own `WindowText` colour (cached per colour and size), so they are
always exactly as legible as the text beside them, on any theme and any icon
set, and `refresh_theme()` redraws them on a switch.

**Quitting mid-track** asks whether to hand the song to the desktop's own
player, since RiffTag's player stops when RiffTag does. It restarts the track
rather than resuming it — there is no portable way to tell another player
where to start — and the prompt says so, naming the position you are losing.

Playback is **real and in-process** — `QMediaPlayer` from Qt Multimedia — which
is the only way stop, skip, seek and volume can mean anything; handing the file
to the desktop's player (what the toolbar's Play button used to do) can start a
track but never control it. Finishing a track advances the queue. Volume is
remembered. `python3-pyqt6.qtmultimedia` is a **separate distro package** and
therefore an optional import: without it the panel still builds, the transport
greys out with an explanatory tooltip, and Play falls back to the old hand-off.
It is a `Recommends:` in the .deb, not a `Depends:`, for exactly that reason.
mp3, wav and flac were verified decoding through it on this machine.

**The window is two real rows**, not two columns: `top_row` holds the player
block and the tabs, `bottom_row` holds the folder tree and the file list, and
a vertical splitter stacks them with the filter strip travelling with the
bottom row. The tree is therefore level with the list *by construction* — an
earlier arrangement used two vertical splitters pretending to be rows and had
to push their heights back and forth to stay in line.

What still needs keeping in step is the **column divider**: each row pushes
its widths onto the other (guarded against the signal bouncing back) and then
adopts whatever the other could actually take, because the two rows have
different minimum widths. One pass only — if a very narrow window leaves no
position that suits both, they settle as close as the constraints allow
rather than oscillating. The first alignment happens in `showEvent`, because
`setSizes()` before layout is only a hint.

The folder panel carries an **explicit** `setMinimumWidth(170)`: a QSplitter
clamps to each pane's `minimumSizeHint()`, and the header strip's buttons push
that hint to ~380px on a desktop whose icon theme has no media icons (every
button falls back to a word). An explicit minimum overrides the hint, so the
column can still be dragged narrow.

**The folder column slides to the folder you are in.** Indentation is the
whole problem: four levels down, a name starts past the right edge of a 260px
column, and before this you had to drag the scroll bar every time to see
where you were. `show_current_folder()` nudges the column sideways only when
the name is not already readable, parks the *start* of the name 24px inside
the left edge (a folder wider than the column shows its beginning, not its
tail), and runs on selection change, on expand, and once from `showEvent` —
that last one matters, because `_reveal()` runs during `_restore()` while the
tree still has no real width, and `visualRect()` is meaningless until it
does. Qt's own `scrollTo` is no help here: it either leaves the row alone or
parks the end of the name against the right edge.

**The Folders column** carries the original's header strip — **up one
folder**, home, favourites
(add/remove the current folder, then pick one), recent folders, new subfolder,
refresh, and a close box (View → Folder panel, Ctrl+L, brings it back) — and a
**horizontal scroll bar** along the bottom so a path several levels deep can be
read without dragging the splitter. Favourites and the recent list are JSON in
QSettings (`folder_favourites`, `folder_recent`, capped at 15). The word
"Folders:" hides itself when the column is too narrow to hold it *and* the
buttons — a QLabel does not elide, it just gets cut off mid-word, which reads
as a bug rather than as a narrow column.

**The Address and Filter bar** sits between the two rows, directly above the
pair it acts on — Tag&Rename's position. The address
line shows the open folder, accepts a typed path and keeps a drop-down of the
last 15. **Filter by** takes File Name, Any field or any of nine tag fields,
matches as a case-insensitive substring — or as an MS-DOS style wildcard the
moment the text contains `*` or `?` — and `Filter!` narrows the list to the
rows that match. **Hide Selected Files** takes rows out of the way without
touching the disk; **Show All** clears both. Filtering is done in the model:
each folder node keeps `all_children` (everything scanned) and `children`
(what the view sees), and with no filter in force they are *the same list
object*, so the unfiltered path is exactly what it always was. Rows arriving
from the background scan while a filter is on are filtered as they land, and a
folder with no matches is dropped rather than left as an empty heading.

**Rows carry `ROW_PADDING` (4px) of extra height.** The grid is deliberately
dense — fitting a whole album on screen is the point — but at the style's own
row height the lines ran together and were tiring to read. Four pixels
separates them without costing a row on a typical album.

**The shading division carries on past the last row.** `FileListView`
(via `_SectionBackgroundMixin`) paints the tag half of the *empty* pane below
the list in the same shade, so the division runs the full height. Without it
the table stops dead halfway down the pane and reads as unfinished rather
than empty. `empty_section_rect()` is the testable part: it returns the slab,
or None when the rows already fill the pane or no tag column is shown.

**The file list is shaded in two halves** — File Name on the left, every tag
column from the first one rightward in a slightly lifted shade — which is how
the original lets you find where the tags start without counting headers. See
the delegate note in the gotchas.

**Cover art takes a drop.** Drag a picture onto **File cover art** and it is
embedded in every selected file; drop one on **Folder cover art** and it is
written as `folder.jpg` beside the music; the Tag Editor's art box takes a
drop too (saved with the rest of that dialog's edits). Three sources work,
because all three are how people move a picture around: a file from the file
manager, an image dragged straight out of a browser (no file involved — the
pixels arrive on the clipboard), and a path as plain text.

**…or a paste (0.7.2).** Ctrl+V with a picture on the clipboard ("Copy image"
in a browser or ChatGPT, or Ctrl+C on a file in the file manager), or
right-click an art box → *Paste picture*:

* **Tag Editor:** sets the art box even while a text field has focus, and is
  saved with the rest of the dialog's edits.
* **Main window:** asks "Put the pasted picture on N selected file(s)?"
  first, because this writes the files straight away and a stray Ctrl+V
  must not.
* **Make YouTube videos:** the selected songs get it as their own picture.
  It is saved in the dialog's temp folder, so nothing is written beside
  the songs.

A text field with *text* on the clipboard still pastes text.

`art.PasteCatcher` is an application event filter, not a QShortcut, because a
focused QLineEdit claims Ctrl+V before window shortcuts are consulted.
**Gotcha:** it attaches to the application only while its window is visible.
Closed dialogs are hidden, not destroyed, and every app filter runs on every
event. Leaving them attached piled up hundreds of Python filters across the
test suite and made it 5× slower (54 s → 291 s), and it would have slowed the
real app a little more each time a tag editor was opened.

Two rules in `gui/art.py`:

* **JPEG and PNG pass through byte for byte.** Re-encoding a cover someone
  already exported at 3000×3000 would cost a generation of quality for
  nothing. WebP, BMP, GIF and TIFF are converted to JPEG, which is what tag
  readers and stores reliably understand.
* **Folder art is always written as `folder.jpg`**, converting if need be.
  That name is what the rest of the app looks for, so writing `folder.png`
  beside an existing `folder.jpg` would leave the stale one winning the
  lookup.

The drop highlight is done with the widget's own palette, never a stylesheet
— see the note in `tabs.py` about stylesheets freezing a widget's colours at
the theme in force when they were parsed.

**Test/Preview applies in place.** The preview window carries a button that
goes ahead and does it — "Rename 17 file(s)", "Write tags to 17 file(s)" —
rather than making you close it and find the other button. There is
deliberately **no second confirmation**: the preview *is* the confirmation,
it lists every change individually, and an "are you sure?" layered on top of
a reviewed list is the kind people learn to click through without reading.
The button names the action and the count instead, and renames stay undoable.
When there is nothing applicable the button is simply absent.

**Release Check** (the leading toolbar button, Tools → Release Check, or F9)
is the feature this app has that a tagger normally does not: point it at a
finished album and it says what a distributor would send back, and what to do
about each thing.

It checks the release as a whole — album title that disagrees with itself,
album artist that differs across tracks, duplicate or missing track numbers,
gaps in the numbering, mixed title capitalisation, cover art that is not the
same on every file — and each track: missing title/artist/year, missing or
undersized or non-square cover art (3000×3000 is the published minimum), a
lossy master, a sample rate below CD, lyrics that still carry `[Verse 1]`
scaffolding, `feat.` in the title but not the artist field, stray spacing, no
ISRC. Tick **Also measure loudness** and it decodes every file on a worker
thread to report integrated LUFS and true peak, flagging anything above
−1 dBTP (lossy transcoding overshoots, so a master that touches 0 dBFS clips
on the listener's side) or far from the −14 LUFS streaming target.

Three rules keep it honest, and they are the ones to preserve when adding a
check:

* **Levels mean something.** *Problem* = will be rejected or is plainly
  wrong. *Warning* = will probably hurt you. *Note* = your call. Nothing that
  is merely taste is ever an error.
* **Anything that depends on a particular store's policy is a Note phrased as
  a question.** `feat.` in the title is the example: distributors genuinely
  disagree, so the app says "check your distributor" instead of inventing a
  verdict. The hard-coded thresholds (3000px, −1 dBTP, −14 LUFS) are the
  widely published norms and all live at the top of `preflight.py`.
* **One line per problem the whole release shares.** A 17-track album with
  the same undersized cover produced 17 identical warnings that buried
  everything which actually differed; findings identical across *every* track
  collapse to one line marked "(every track)", while anything that varies
  stays per file, because then the file name is the information.

Nothing in the check writes anything, and every finding names its fix —
several point straight at the tool that performs it ("Lyrics → Clean lyrics
for streaming", "Tools → Auto fill track #").

**Lyrics cleanup** (the **Lyrics** toolbar button, or Tools → Clean lyrics
for streaming…) strips the
scaffolding writing tools leave behind — `[Verse 1]`, `(x2)`, `Chorus:`, an
LRC timestamp, a copyright line, HTML from a web paste — and leaves the words.
Nine switches, all on by default except ALL-CAPS flattening, and a real
before/after pane per file because lyrics are the one field where a bad
automated edit is easy to make and hard to notice later. Nothing is written
until Clean is pressed; a second pass has nothing left to do.

The rule that makes it safe: **never delete a line that might be lyrics.** A
bracketed line is scaffolding by construction, so those go unconditionally. A
*bare* line like `Chorus:` is only dropped when the word is in a closed list
of section names (`lyrics.SECTION_WORDS`) — "Hold on:" is a lyric, and losing
it would be unforgivable. Smart quotes are flattened by default for a
concrete reason: an ID3v2.3 text frame falls back to UTF-16 the moment a
character leaves latin-1, and a stray smart quote is the usual cause of a
lyric sheet arriving at a distributor as mojibake.

**The Tag Editor's Lyrics tab carries its own Load and Save**, as the
original does: **Load from file…** reads a `.txt` or `.lrc` straight into the
box (any encoding — it tries UTF-8, then cp1252, then latin-1) and ticks the
Lyrics checkbox so the next Save actually writes it; **Save to file…** writes
what is in the box out to a text file. Both default to a name beside the
track (`02 In Bloom.txt`), or `lyrics.txt` in the folder when several files
are open at once. That is the single-file counterpart to the batch importer
below.

**Lyrics import** (Tools → Import lyrics from text files…) pulls in a `.txt`
or `.lrc` sitting beside each track, matched on the file name *or* the title
with punctuation, case and track numbers ignored. An ambiguous match is
refused rather than guessed. Existing lyrics are left alone unless Replace is
ticked, and the text can be cleaned on the way in — which is what makes
dropping a folder of `.lrc` files in work properly.

**Tap-to-sync** (Lyrics → Sync lyrics to the music…) times the lyrics
against the track: press **Space** on the beat of each line and it stamps the
line with the position you are hearing, then moves to the next one. Backspace
undoes a tap, double-clicking a line carries on from there, and ±0.5s shifts
every stamp at once when the whole take landed late. Save writes an ordinary
`.lrc` beside the track, optionally dropping the timed text into the lyrics
tag as well.

The clock is the point: the dialog reads the position **off the player the
main window is already using**, so what you hear and what gets stamped are
the same clock — a second player would drift against the first inside a
verse. The stamps therefore land slightly behind the wall clock, which is
correct: `position()` reports where the audio sink actually is, which is what
the listener is hearing.

Blank lines are kept as tappable lines on purpose: a timed blank is how an
LRC player clears the screen between verses. Two format details are pinned in
`lrc.py` because players are unforgiving about them — stamps are
**centiseconds, two digits** (`[01:23.456]` is rejected by enough players to
matter), and **minutes are not capped at 59**, since LRC has no hours field.
Reopening the dialog picks up an `.lrc` that is already there, so a half-done
sync is editable rather than something to start over.

**Make YouTube videos** (Tools → Make YouTube videos…, Ctrl+Shift+Y, or the
toolbar button; added 2026-11-28, 0.7). Dave's routine before: make a
thumbnail, fuse it with the song in an online audio-to-video tool or a video
editor, export, upload. This turns the selection (or the whole list) into
upload-ready MP4s in a `YouTube` subfolder beside each song — a whole album in
one pass. Engine `rifftag/ytvideo.py`, window `rifftag/gui/ytvideo.py`.

* **What each video shows**, first match wins: a picture or clip picked for
  that song in the dialog → an image/video **named like the song**
  (`03 - Song.jpg`, `.png`, `.mp4`…; a picture beats a clip) → the one
  picture or clip chosen for every song → the song's embedded cover → folder
  art (`folder/cover/front/album.jpg|png`). So "album cover for all" is the
  default, "a separate image per song" is either per-row picking or just
  naming the files to match. Name matching can be switched off.
* **Layouts:** blurred copy of the picture behind it (default; square art
  fills a 16:9 frame without bars), black bars, or crop to fill. **Sizes:**
  1920×1080, or 3840×2160 (YouTube gives 4K uploads its better VP9 encode,
  so even a still looks sharper).
* **A picture** is composed once into a single PNG frame by ffmpeg (same
  graph as the preview), then looped at 2 fps, `-tune stillimage`. **A clip**
  is looped (`-stream_loop -1`; GIFs `-ignore_loop 0`), laid out the same way,
  30 fps, cut at the song's length. Audio is always AAC 384 kbps / 48 kHz —
  YouTube's recommended stereo upload — so its re-encode starts from the best
  copy. Timing on a real 4-min song: ~16 s (≈10 s of that is the audio).
  **Don't benchmark with synthetic tones or noise**: ffmpeg's AAC coder is
  3–4× slower on them than on music, which looked like a 40 s/song problem
  on 2026-11-28 until a real track was tried.
* **Names:** `Artist - Title.mp4` by default because YouTube pre-fills the
  upload's title from the file name; or `Artist - Title (Year)`,
  `Title (by Artist)`, `Title (by Artist) Year`, `01 - Title`, or the song's
  own name. The Year comes from the year tag and is simply left off when
  empty. A colon becomes " - ".
* **Tags:** the video is tagged through tagio like any MP4 (title, artist,
  album, year, cover…).
* **Safety:** songs are never written; each video is made as a hidden
  `.<name>.rifftag-making.mp4` and renamed only when done, so a stop or a
  failure never leaves something that looks finished; an existing video is
  skipped ("already made"). One bad picture doesn't stop the batch.
* **Not done (deliberately, for now):** uploading. The YouTube Data API needs
  an OAuth sign-in and a Google Cloud project, and uploads from an unaudited
  project are locked Private until Google's compliance audit passes. Dave
  uploads by hand; revisit if he asks.

**Format conversion** (Tools → Convert audio format…, or the toolbar button)
is an addition, not a Tag&Rename feature. It converts the selection — or the
whole list when nothing is selected — to **MP3** (VBR V0/V2 or 320/256/192
CBR), **FLAC**, **WAV** (16/24-bit, or 16/44.1 for CD) or **M4A/AAC**
(256/192/128). ffmpeg does the encoding; it is already a build dependency of
the test fixtures, and the dialog says `sudo apt install ffmpeg` instead of
converting if it is missing.

**The MP3 quality labels say "average" and "fixed rate" deliberately.** The
numbers mislead on their own: `~245` sitting next to `320` reads as "worse",
and Dave read it exactly that way on 2026-11-24. VBR V0 varies the bitrate
per frame — 320 on a cymbal crash, 150 on a quiet bar — and 245 is only what
that averages to; 320 CBR spends 320 on the near-silence as well, where it
buys nothing. Both are transparent, so V0 is the same result about 25%
smaller, which is why it is listed first. The one real reason to choose 320
CBR is a distributor or broadcast spec that demands a fixed rate, and the
label now says so rather than leaving people to assume a bigger number must
be better. The quality **keys** (`v0`, `320`, …) are what a saved preference
stores and must not change when the prose does; a test pins that.

Three rules make it safe to press:

* **Originals are never touched.** Output goes to a subfolder of the source
  folder (`Nevermind/MP3/02 In Bloom.mp3`), so a second run is obviously
  re-runnable and a bad result is deleted by deleting one folder. An existing
  destination is reported as "destination exists" and skipped, never
  overwritten, and two sources that would land on the same name are caught in
  the plan.
* **ffmpeg encodes the audio and nothing else** — every run passes
  `-map_metadata -1` and `-vn`, and `tagio.write()` then puts the tags and the
  cover art on the new file. Letting ffmpeg copy the metadata would bypass the
  ID3v2.3-vs-2.4 choice, the GRP1/TIT1 grouping option and the ALBUMARTIST
  spelling, and would map fields by ffmpeg's vocabulary instead of ours.
* **The whole plan is shown before anything is encoded**, like the rename
  preview, and one unreadable file does not abandon the rest of the album —
  failures are collected and reported against their own row.

**The totals strip** along the bottom shows Total files, Selected files, Total
time, Selected time and Total size, as permanent status-bar widgets so a
transient "Reading tags… 12/400" message cannot wipe them. Sizes are stat'd
once per file and cached; the cache is dropped on every rescan.

**Branding** — Dave's artwork lives in `~/Pictures/logos/RiffTag/`
(`Logo-01` full lockup, `Logo-02` emblem, `Logo-04` wordmark). Derived assets
in `assets/`:

| asset | from | used for |
|---|---|---|
| `rifftag-logo.png` | Logo-01, corners rounded | splash, About on dark |
| `rifftag-logo-light.png` | Logo-01-forLightBackground, squared | About on light |
| `rifftag-emblem.png` + `icon-*.png` | Logo-02-forLightBackground, squared | app/window icon, empty-list watermark |
| `rifftag-wordmark.png` | Logo-04, trimmed to its bbox | menu-bar corner |
| `rifftag-player-logo.png` | Logo-05, cropped to row 800 of 1254 | the player block's backdrop |

It appears in four places: the splash, the **menu bar's top-right corner**
(a `QMenuBar` corner widget, which costs no vertical space — the title bar
itself is drawn by the window manager and takes only text plus the icon), a
faint **watermark** in the file list while it is empty with a "Choose a folder
on the left" hint, and **Help → About RiffTag**, whose format table is built
from `EXT_FAMILY` so it cannot drift from what the code supports.

**Only the About lockup is theme-aware**, and that was decided by comparing
each asset against both backgrounds at the size it is actually used, not by
assuming:

* **Emblem/icon** — one asset for both. The `-forLightBackground` file is
  simply the emblem *cut out*, with no backdrop to clash with anything, and it
  beat the earlier rounded-tile treatment at every icon size on light **and**
  dark. Despite its name it is the correct choice everywhere.
* **Wordmark** — one asset for both. The original dark-outline art stays crisp
  on white, while the light-background variant's white glow merges into a
  light background and *dulls* it at 20px. The light variant is unused.
* **Full lockup** — genuinely needs both, because the About dialog shows it at
  260px where the difference registers: the dark card reads as a deliberate
  card on dark, and would be a black slab on light. `logo_path(dark=...)`
  picks it. The splash always uses the dark one: it is its own window, and the
  dark treatment is the brand moment.

Icons are installed into `~/.local/share/icons/hicolor/`. Regenerate with the
snippets below. Options → "Show splash screen on startup"
turns the splash off. The window builds in about 0.2s, so without a floor the
splash just flashed: it is now held for `MIN_MS` (2s) with a timer — never a
sleep, since it has to keep painting while it waits — then the window appears.
A click skips the rest of the hold, and `MAX_MS` (6s) is a backstop so it can
never outlive the window it covers.

Regenerate the icons from a new logo:

```python
from PIL import Image, ImageDraw
L = "/home/dave/Pictures/logos/RiffTag"

def trimmed(path):
    im = Image.open(path).convert("RGBA")
    return im.crop(im.getbbox())

def squared(im):
    side = max(im.size)
    out = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    out.paste(im, ((side-im.width)//2, (side-im.height)//2))
    return out

# icons + watermark: the cut-out emblem, correct on BOTH themes
emblem = squared(trimmed(f"{L}/Logo-02-forLightBackground.png"))
emblem.save("assets/rifftag-emblem.png")
emblem.save("assets/rifftag-icon.png")
for px in (16, 22, 24, 32, 48, 64, 128, 256, 512):
    emblem.resize((px, px), Image.LANCZOS).save(f"assets/icon-{px}.png")

# About on light
squared(trimmed(f"{L}/Logo-01-forLightBackground.png")).save(
    "assets/rifftag-logo-light.png")

# wordmark: trim to its own bounding box, nothing else
wm = Image.open(f"{L}/Logo-04.png").convert("RGBA")
wm.crop(wm.getbbox()).save("assets/rifftag-wordmark.png")

# splash/About logo: rounded so the dark field reads as a card in light mode
logo = Image.open(f"{L}/Logo-01.png").convert("RGBA")
m = Image.new("L", logo.size, 0)
ImageDraw.Draw(m).rounded_rectangle((0, 0, logo.width-1, logo.height-1),
                                    radius=int(min(logo.size)*0.06), fill=255)
logo.putalpha(m)
logo.save("assets/rifftag-logo.png")
```

Then reinstall the icons:

```bash
for px in 16 22 24 32 48 64 128 256 512; do
  cp assets/icon-$px.png ~/.local/share/icons/hicolor/${px}x${px}/apps/rifftag.png
done
gtk-update-icon-cache -f -t ~/.local/share/icons/hicolor
```

**Theme**: View → Theme offers Light, Dark and Follow desktop, remembered
between runs. Every derived colour — row tints, zebra stripes, legend
swatches — is computed from the live palette, so a switch needs no restart.

**Toolbar placement**: View → Toolbar position puts the toolbar either at the
top of the window or directly **above the file list** (the default, and where
the original has it). The file list lives inside its own nested `QMainWindow`
purely to make that possible: Qt will only dock a toolbar to the edges of a
`QMainWindow`, so a nested one is the only way to get a *movable* toolbar
between the work tabs and the list.

**Row colours** signal **tag presence**, not field completeness: a plain
striped row is a normally tagged file, red means no tag at all, amber means
the file would not read. Colouring by completeness tinted nearly every row red
— one missing Year was enough — and left no neutral background to read
against.

**Copy a whole tag from one file to another.** Tag&Rename's workflow, and the
reason check boxes exist: ticks say *where to write*, the highlight says *what
to copy from*. Turn on View -> Use check boxes to select files, tick the
untagged track, highlight one that is already tagged, and open **Edit All
Supported Tag Fields**. Every field is already filled in and ticked — the copy
happens as the window opens, with no button to find, because that is how
Tag&Rename did it. **Copy from Focused File** is still there for re-copying
after you highlight a different file.

**Cover art comes across as well.** It is part of the tag, and an album's art
is the same on every track, which is the case this is for. It has its own
**Write cover art** tick box under the art, because art has no field to sit a
box beside: anything that changes the art in that window ticks it — a copy,
Add…, a drop, or Remove — and unticking it leaves the art on disk alone.
Unticked whenever the editor loads a file, so an ordinary edit never touches
art. A source with no art is simply not copied from, so it can never wipe art
the target already had.

``PER_TRACK_FIELDS`` — Title, Sort Title, Track # and Lyrics — are **filled
but not ticked**: visible, one click away, and not written unless you ask. They belong
to the song rather than to the release, which is the thing being copied. Sort
Title goes with Title because it is the same field; Track # is there for the
obvious reason, and the "of N" total goes with it because one tick governs
both halves of that widget.

Two more rules make it safe to use on an empty file:

* a field the source does not carry is left **unticked**, so it is not
  written and the target keeps whatever it had — blanks never flatten a tag;
* the copy is **not repeated when Prev/Next steps to another file** — a reload
  has to show that file's own tags, so it only ever happens as the window
  opens;
* the button is **disabled when the highlighted row is one of the files being
  edited**, which is every time check boxes are off, because then the
  highlight *is* the selection and there is nothing to copy from.

The Multi File Tag Editor tab has its own, smaller *Copy from Focused File*
covering the five fields on that tab (artist, album, year, genre, comment).
The one in the full editor reaches everything.

**Clean on the Lyrics tab.** The same cleaner as Tools -> Clean Lyrics, run on
the box in front of you, with a line underneath saying what it did. It edits
the box only — nothing reaches disk until Save, so Cancel is a real undo — and
it ticks the Lyrics box so Save actually writes the cleaned words. "Already
clean" and "the box is empty" are said out loud rather than looking like a
dead button. It uses the default options, which means `fix_shouting` stays
**off**: a stanza in capitals is sometimes deliberate, and that choice belongs
in the Tools dialog, which is also still the way to do many files at once.

**Not built yet,** roughly in the order they are worth doing:

1. Export/Import tags (csv / xml / html / xlsx round trip).
2. Rename Actions — saved file+folder mask pairs on a toolbar.
3. Playlist writing (m3u / m3u8).
4. A proper Mask Editor dialog; the button currently just saves the mask.
5. Column chooser UI — `OPTIONAL_COLUMNS` exists but nothing exposes it.
6. Tags synchronisation wizard (ID3v1 ↔ ID3v2).

Done since this list was written: **online album lookup** (MusicBrainz +
Discogs), the **filter bar** (wildcards over the file name, any tag field, or
any field at once), and **opening a file from the file manager** — right-click
a song, Open with -> RiffTag, and it opens that song's folder with the song
selected. That covers what the "Nemo right-click action" entry was asking
for, through the ordinary MIME association rather than a file-manager plugin,
and it works the same way on Windows (see
[../docs/WINDOWS_PORT.md](WINDOWS_PORT.md) for the one-off registration).

**Matroska (mkv, mka, webm)** — added 2026-11-27. File-level tags and cover
art, through MKVToolNix (see DEVELOPMENT.md, "Matroska"). `.mka`, `.mkv` and `.webm` are claimed in
"Open with" (Open-with only; the default video player is untouched). `.mp4` is not.
Per-track and per-chapter tags are not edited, and are preserved untouched.

**Deliberately not planned:** Amazon import (Tag&Rename removed most of it in
3.9.15 anyway) and the Windows shell extension.
