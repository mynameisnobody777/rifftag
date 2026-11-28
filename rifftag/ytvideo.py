"""Turn songs into upload-ready videos: a picture (or a looped clip) plus the
audio, as an MP4 that YouTube takes as-is.

Dave's routine before this (2026-11-28): make a thumbnail, then either an
online audio-to-video tool or a video editor to fuse picture and song, export,
upload. This does the middle step for a whole album at once.

**What each video shows**, per track, first match wins:

1. a picture or clip the user picked for that track in the dialog;
2. an image or video beside the song with the *same name* —
   ``03 - Song.flac`` + ``03 - Song.jpg`` (or ``.png``, ``.mp4``…), so a
   folder prepared in advance needs no clicking at all;
3. the one picture or clip chosen "for every track", if any;
4. the track's own embedded cover art;
5. ``folder.jpg`` / ``cover.jpg`` / ``front.jpg`` in the song's folder.

**How**, all ffmpeg:

* a picture is composed into one 1920×1080 (or 4K) frame first — blurred
  copy of itself behind it, black bars, or cropped to fill — and that single
  PNG is then looped at 2 fps with ``-tune stillimage``, keyframe every
  minute. A real four-minute song takes ~16 s on Dave's PC (2026-11-28):
  ~10 s is the AAC 384k audio (ffmpeg's default "twoloop" coder; synthetic
  test tones and noise are 3-4x slower than real music, so don't benchmark
  with them), ~6 s the picture. Composing per frame instead would blur 480
  identical frames.
* a clip is looped with ``-stream_loop -1``, run through the same layout and
  capped at 30 fps, and cut at the song's length. That one is a real encode
  and takes a while.
* audio: AAC 384 kbps at 48 kHz — YouTube's own recommendation for stereo —
  so its re-encode starts from the best copy.

The video is then tagged like any other file through :mod:`rifftag.tagio`
(title, artist, album, cover…): YouTube fills the upload's title from the
file name, which is why the default name is ``Artist - Title.mp4``.

Output goes to a ``YouTube`` subfolder beside each song; originals are never
touched, the same contract as :mod:`rifftag.convert`.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .masks import sanitize_component
from .tagio import Picture, TagError, WriteOptions, write

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
VIDEO_EXTS = (".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".gif")
FOLDER_ART = ("folder", "cover", "front", "album")

SIZES = {"1080": (1920, 1080), "2160": (3840, 2160)}
#: key -> label, in the order the dialog lists them
LAYOUTS = {
    "blur": "Blurred background",
    "bars": "Black bars",
    "fill": "Fill the frame (crop)",
}
#: key -> label
NAMINGS = {
    "artist_title": "Artist - Title",
    "artist_title_year": "Artist - Title (Year)",
    "title_by": "Title (by Artist)",
    "title_by_year": "Title (by Artist) Year",
    "track_title": "01 - Title",
    "same": "Same as the song file",
}


class VideoError(Exception):
    pass


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def kind_of(path: Path | None) -> str:
    """"image", "video", or "" for anything else."""
    if path is None:
        return ""
    ext = Path(path).suffix.lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    return ""


@dataclass
class Visual:
    """What one video shows."""

    #: "picked", "matched", "everyone", "cover", "folder", or "" for nothing
    source: str
    path: Path | None = None          # a file on disk (image or video)
    picture: Picture | None = None    # embedded cover art bytes

    @property
    def kind(self) -> str:
        return "image" if self.picture is not None else kind_of(self.path)

    @property
    def label(self) -> str:
        if self.source == "cover":
            return "Cover art (embedded)"
        if self.path is not None:
            prefix = {"matched": "Same name: ", "folder": "Folder art: "}
            return prefix.get(self.source, "") + self.path.name
        return ""


def _front_cover(track) -> Picture | None:
    pics = list(getattr(track, "pictures", None) or [])
    for pic in pics:
        if pic.kind == 3 and pic.data:
            return pic
    return next((p for p in pics if p.data), None)


def _same_name(song: Path) -> Path | None:
    """An image or video beside the song, named like it."""
    try:
        siblings = list(song.parent.iterdir())
    except OSError:
        return None
    stem = song.stem.casefold()
    found = [p for p in siblings
             if p.is_file() and p.stem.casefold() == stem and kind_of(p)
             and p != song]
    # A picture beats a clip when both exist: cheaper, and more likely the
    # one meant as the "thumbnail".
    found.sort(key=lambda p: (kind_of(p) != "image", p.name))
    return found[0] if found else None


def _folder_art(folder: Path) -> Path | None:
    try:
        files = {p.name.casefold(): p for p in folder.iterdir() if p.is_file()}
    except OSError:
        return None
    for stem in FOLDER_ART:
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            hit = files.get(stem + ext)
            if hit is not None:
                return hit
    return None


def choose_visual(track, *, picked: Path | None = None,
                  everyone: Path | None = None,
                  match_names: bool = True) -> Visual:
    """The order is the module docstring's; see there."""
    song = Path(track.path)
    if picked is not None:
        return Visual("picked", picked)
    if match_names:
        hit = _same_name(song)
        if hit is not None:
            return Visual("matched", hit)
    if everyone is not None:
        return Visual("everyone", everyone)
    pic = _front_cover(track)
    if pic is not None:
        return Visual("cover", picture=pic)
    art = _folder_art(song.parent)
    if art is not None:
        return Visual("folder", art)
    return Visual("")


def output_name(track, naming: str) -> str:
    values = getattr(track, "values", {}) or {}
    artist = str(values.get("artist") or "").strip()
    title = str(values.get("title") or "").strip()
    year = str(values.get("year") or "").strip()[:10]
    stem = Path(track.path).stem
    if naming in ("artist_title", "artist_title_year") and title:
        name = f"{artist} - {title}" if artist else title
        if naming == "artist_title_year" and year:
            name += f" ({year})"
    elif naming in ("title_by", "title_by_year") and title:
        name = f"{title} (by {artist})" if artist else title
        if naming == "title_by_year" and year:
            name += f" {year}"
    elif naming == "track_title" and title:
        num = str(values.get("track") or "").split("/", 1)[0].strip()
        name = f"{num.zfill(2)} - {title}" if num.isdigit() else title
    else:
        name = stem
    # "Song: Part One" -> "Song - Part One" rather than "Song_ Part One":
    # YouTube offers the file name as the upload's title.
    name = re.sub(r"\s*:\s*", " - ", name).replace("/", "-")
    return (sanitize_component(name, replacement="") or stem) + ".mp4"


@dataclass
class Job:
    track: object
    visual: Visual
    dst: Path
    note: str = ""          # empty = will be made; else why not

    @property
    def skipped(self) -> bool:
        return bool(self.note)


def plan(tracks, *, overrides: dict[Path, Path] | None = None,
         everyone: Path | None = None, match_names: bool = True,
         naming: str = "artist_title", subfolder: str = "YouTube"
         ) -> list[Job]:
    overrides = overrides or {}
    folder = subfolder.strip() or "YouTube"
    jobs, claimed = [], set()
    for track in tracks:
        song = Path(track.path)
        visual = choose_visual(track, picked=overrides.get(song),
                               everyone=everyone, match_names=match_names)
        dst = song.parent / folder / output_name(track, naming)
        note = ""
        if getattr(track, "error", None):
            note = "could not read this file"
        elif not visual.source:
            note = "no picture: no cover art — choose one"
        elif dst in claimed:
            note = "two songs would get the same video name"
        elif dst.exists():
            note = "already made (delete it to make it again)"
        if not note:
            claimed.add(dst)
        jobs.append(Job(track, visual, dst, note))
    return jobs


def to_make(jobs) -> list[Job]:
    return [j for j in jobs if not j.skipped]


# --- ffmpeg ---------------------------------------------------------------

def layout_graph(layout: str, w: int, h: int, src: str = "0:v") -> str:
    """A filter graph from ``[src]`` to ``[v]``, w×h, square pixels."""
    fit = f"scale={w}:{h}:force_original_aspect_ratio=decrease"
    fill = (f"scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}")
    if layout == "fill":
        return f"[{src}]{fill},setsar=1[v]"
    if layout == "bars":
        return (f"[{src}]{fit},pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,"
                f"setsar=1[v]")
    # Blur at an eighth of the size and scale back up: as soft as a huge
    # gblur at a fraction of the cost, which matters for looped clips.
    return (f"[{src}]split=2[a][b];"
            f"[a]{fill},scale={w // 8}:{h // 8},boxblur=6:2,"
            f"scale={w}:{h},eq=brightness=-0.12:saturation=1.15[bg];"
            f"[b]{fit}[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v]")


_KW = {"creationflags": 0x08000000} if sys.platform == "win32" else {}


def _run(cmd: list[str], name: str, *, duration: float = 0.0,
         progress: Callable[[float], None] | None = None,
         should_stop: Callable[[], bool] | None = None,
         timeout: int = 6 * 3600) -> None:
    """Run ffmpeg, reporting 0..1 progress from ``-progress pipe:1``."""
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, **_KW)
    except OSError as exc:
        raise VideoError(f"{name}: could not run ffmpeg — {exc}") from exc
    assert proc.stdout is not None
    stopped = False
    for raw in proc.stdout:
        if should_stop is not None and should_stop():
            proc.kill()
            stopped = True
            break
        line = raw.decode("ascii", "replace").strip()
        if progress and duration > 0 and line.startswith("out_time_us="):
            try:
                us = int(line.split("=", 1)[1])
            except ValueError:
                continue
            progress(max(0.0, min(1.0, us / 1e6 / duration)))
    try:
        _, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        proc.kill()
        raise VideoError(f"{name}: ffmpeg timed out") from exc
    if stopped:
        raise VideoError(f"{name}: stopped")
    if proc.returncode != 0:
        detail = (err or b"").decode("utf-8", "replace").strip()
        last = detail.splitlines()[-1] if detail else "no error text"
        raise VideoError(f"{name}: {last}")


def _picture_file(visual: Visual, tmp: Path) -> Path:
    """The visual as a file ffmpeg can open."""
    if visual.picture is None:
        assert visual.path is not None
        return visual.path
    ext = {"image/png": ".png", "image/webp": ".webp",
           "image/bmp": ".bmp"}.get(visual.picture.mime, ".jpg")
    out = tmp / f"cover{ext}"
    out.write_bytes(visual.picture.data)
    return out


def compose_frame(visual: Visual, out: Path, *, layout: str = "blur",
                  size: str = "1080", at: float = 1.0) -> Path:
    """One finished frame as PNG — the still for a picture, and the preview
    for either kind (a clip's frame ``at`` seconds in)."""
    if not ffmpeg_available():
        raise VideoError("ffmpeg is not installed")
    w, h = SIZES.get(size, SIZES["1080"])
    with tempfile.TemporaryDirectory(prefix="rifftag-yt-") as tmp:
        src = _picture_file(visual, Path(tmp))
        seek = ["-ss", f"{at:.2f}"] if visual.kind == "video" else []
        cmd = ["ffmpeg", "-y", "-nostdin", "-loglevel", "error", *seek,
               "-i", str(src), "-filter_complex",
               layout_graph(layout, w, h), "-map", "[v]",
               "-frames:v", "1", "-update", "1", str(out)]
        _run(cmd, src.name)
    if not out.exists():
        raise VideoError(f"{src.name}: no frame came out "
                         "(is the clip shorter than a second?)")
    return out


AUDIO_ARGS = ("-c:a", "aac", "-b:a", "384k", "-ar", "48000", "-ac", "2")


def make(job: Job, *, layout: str = "blur", size: str = "1080",
         options: WriteOptions | None = None, copy_tags: bool = True,
         progress: Callable[[float], None] | None = None,
         should_stop: Callable[[], bool] | None = None) -> None:
    """Make one video. Raises VideoError; never leaves a partial file."""
    if not ffmpeg_available():
        raise VideoError("ffmpeg is not installed — sudo apt install ffmpeg")
    song = Path(job.track.path)
    if not song.exists():
        raise VideoError(f"{song.name}: the song file is gone")
    try:
        job.dst.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise VideoError(f"{job.dst.parent}: {exc}") from exc
    duration = float(getattr(getattr(job.track, "info", None), "length", 0)
                     or 0)
    length = ["-t", f"{duration:.3f}"] if duration > 0 else ["-shortest"]
    w, h = SIZES.get(size, SIZES["1080"])
    # Hidden, then renamed: a half-made video must never look finished, or
    # the next run would skip it as "already made".
    part = job.dst.with_name(f".{job.dst.stem}.rifftag-making.mp4")
    common = ["ffmpeg", "-y", "-nostdin", "-loglevel", "error",
              "-progress", "pipe:1", "-nostats"]
    try:
        with tempfile.TemporaryDirectory(prefix="rifftag-yt-") as tmp:
            if job.visual.kind == "video":
                src = job.visual.path
                assert src is not None
                loop = (["-ignore_loop", "0"] if src.suffix.lower() == ".gif"
                        else ["-stream_loop", "-1"])
                cmd = [*common, *loop, "-i", str(src), "-i", str(song),
                       "-filter_complex",
                       layout_graph(layout, w, h).replace(
                           "[v]", "[l]") + ";[l]fps=30,format=yuv420p[v]",
                       "-map", "[v]", "-map", "1:a",
                       "-c:v", "libx264", "-preset", "veryfast",
                       "-crf", "20", *AUDIO_ARGS, *length,
                       "-movflags", "+faststart", str(part)]
            else:
                frame = compose_frame(job.visual, Path(tmp) / "frame.png",
                                      layout=layout, size=size)
                cmd = [*common, "-loop", "1", "-framerate", "2",
                       "-i", str(frame), "-i", str(song),
                       "-map", "0:v", "-map", "1:a",
                       "-c:v", "libx264", "-preset", "veryfast",
                       "-tune", "stillimage", "-crf", "18",
                       "-pix_fmt", "yuv420p", "-r", "2", "-g", "120",
                       *AUDIO_ARGS, *length,
                       "-movflags", "+faststart", str(part)]
            _run(cmd, song.name, duration=duration, progress=progress,
                 should_stop=should_stop)
        if copy_tags:
            _tag(part, job, options)
        os.replace(part, job.dst)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def _tag(path: Path, job: Job, options: WriteOptions | None) -> None:
    values = {k: v for k, v in (getattr(job.track, "values", {}) or {}).items()
              if v not in (None, "")}
    pics = []
    cover = _front_cover(job.track)
    if cover is not None:
        pics = [cover]
    elif job.visual.kind == "image" and job.visual.path is not None:
        ext = job.visual.path.suffix.lower()
        if ext in (".jpg", ".jpeg", ".png"):
            mime = "image/png" if ext == ".png" else "image/jpeg"
            pics = [Picture(job.visual.path.read_bytes(), mime)]
    try:
        write(path, values, pictures=pics, options=options)
    except TagError as exc:
        raise VideoError(f"{job.dst.name}: made, but tagging failed — {exc}")


def run(jobs, *, layout: str = "blur", size: str = "1080",
        options: WriteOptions | None = None,
        file_started: Callable[[Job], None] | None = None,
        progress: Callable[[Job, float], None] | None = None,
        should_stop: Callable[[], bool] | None = None
        ) -> list[tuple[Job, str]]:
    """Make every job that is not skipped. Returns (job, error) pairs."""
    failures = []
    for job in to_make(jobs):
        if should_stop is not None and should_stop():
            break
        if file_started:
            file_started(job)
        try:
            make(job, layout=layout, size=size, options=options,
                 progress=(lambda f, j=job: progress(j, f)) if progress
                 else None, should_stop=should_stop)
        except VideoError as exc:
            failures.append((job, str(exc)))
        except OSError as exc:
            failures.append((job, f"{job.dst.name}: {exc}"))
    return failures


