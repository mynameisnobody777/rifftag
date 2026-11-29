"""Songs -> YouTube videos (rifftag.ytvideo and its dialog).

Real ffmpeg encodes, read back with ffprobe and mutagen, like the converter's
tests. The fixture songs are 1 s of silence — nothing here makes a sound.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from rifftag import tagio, ytvideo

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"),
                                reason="needs ffmpeg")


def _probe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,codec_name,width,height,sample_rate:"
         "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def _image(path: Path, size="64x48", color="blue") -> Path:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
                    "-i", f"color=c={color}:s={size}", "-frames:v", "1",
                    str(path)], check=True, capture_output=True)
    return path


def _clip(path: Path) -> Path:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
                    "-i", "testsrc=s=160x90:d=0.4:r=10", str(path)],
                   check=True, capture_output=True)
    return path


@pytest.fixture
def song(sample, jpeg_bytes):
    def make(name="01 - Song", ext="flac", cover=True, **values):
        path = sample(ext, name)
        vals = {"artist": "Dave", "title": "Song One", "album": "Epic",
                "track": "1"}
        vals.update(values)
        tagio.write(path, vals,
                    pictures=[tagio.Picture(jpeg_bytes)] if cover else None)
        return tagio.read(path)
    return make


# --- choosing the picture ---------------------------------------------------

def test_the_cover_art_is_the_default(song):
    job = ytvideo.plan([song()])[0]
    assert job.visual.source == "cover" and job.visual.kind == "image"
    assert not job.skipped


def test_a_picture_named_like_the_song_wins_over_the_cover(song):
    t = song()
    pic = _image(t.path.with_suffix(".png"))
    job = ytvideo.plan([t])[0]
    assert job.visual.source == "matched" and job.visual.path == pic


def test_name_matching_can_be_switched_off(song):
    t = song()
    _image(t.path.with_suffix(".png"))
    assert ytvideo.plan([t], match_names=False)[0].visual.source == "cover"


def test_a_same_named_picture_beats_a_same_named_clip(song):
    t = song()
    _clip(t.path.with_suffix(".mp4"))
    pic = _image(t.path.with_suffix(".jpg"))
    assert ytvideo.plan([t])[0].visual.path == pic


def test_one_picture_for_everyone_beats_the_cover(song, tmp_path):
    a, b = song("01 - A"), song("02 - B")
    (tmp_path / "art").mkdir()
    art = _image(tmp_path / "art" / "x.png")
    jobs = ytvideo.plan([a, b], everyone=art)
    assert [j.visual.source for j in jobs] == ["everyone", "everyone"]


def test_a_picked_picture_beats_everything(song, tmp_path):
    t = song()
    _image(t.path.with_suffix(".png"))
    own = _image(tmp_path / "mine.jpg")
    job = ytvideo.plan([t], overrides={t.path: own},
                       everyone=_image(tmp_path / "all.jpg"))[0]
    assert job.visual.source == "picked" and job.visual.path == own


def test_folder_art_when_the_song_has_no_cover(song):
    t = song(cover=False)
    art = _image(t.path.parent / "folder.jpg")
    job = ytvideo.plan([t])[0]
    assert job.visual.source == "folder" and job.visual.path == art


def test_no_picture_at_all_is_skipped_with_a_reason(song):
    job = ytvideo.plan([song(cover=False)])[0]
    assert job.skipped and "no picture" in job.note


# --- naming -----------------------------------------------------------------

def test_default_name_is_artist_dash_title_in_a_youtube_folder(song):
    t = song()
    job = ytvideo.plan([t])[0]
    assert job.dst == t.path.parent / "YouTube" / "Dave - Song One.mp4"


def test_a_colon_in_the_title_becomes_a_dash(song):
    t = song(title="Act II: The Return")
    assert ytvideo.plan([t])[0].dst.name == "Dave - Act II - The Return.mp4"


def test_other_namings(song):
    t = song(track="3/12")
    assert ytvideo.plan([t], naming="track_title")[0].dst.name == \
        "03 - Song One.mp4"
    assert ytvideo.plan([t], naming="same")[0].dst.name == "01 - Song.mp4"


def test_title_by_artist_namings(song):
    t = song(year="2024")
    name = lambda n: ytvideo.plan([t], naming=n)[0].dst.name
    assert name("title_by") == "Song One (by Dave).mp4"
    assert name("title_by_year") == "Song One (by Dave) 2024.mp4"
    assert name("artist_title_year") == "Dave - Song One (2024).mp4"
    t2 = song("02 - B", title="B")             # no year: just leave it off
    assert ytvideo.plan([t2], naming="title_by_year")[0].dst.name == \
        "B (by Dave).mp4"


def test_two_songs_one_name_and_existing_videos_are_skipped(song):
    a, b = song("01 - A"), song("02 - B")      # same artist and title
    jobs = ytvideo.plan([a, b])
    assert not jobs[0].skipped and "same video name" in jobs[1].note
    jobs[0].dst.parent.mkdir()
    jobs[0].dst.write_bytes(b"x")
    assert "already made" in ytvideo.plan([a])[0].note


# --- making -----------------------------------------------------------------

def test_a_still_video_is_hd_with_youtube_audio_and_the_tags(song):
    t = song()
    job = ytvideo.plan([t])[0]
    ytvideo.make(job)
    info = _probe(job.dst)
    v = [s for s in info["streams"] if s["codec_type"] == "video"
         and s["codec_name"] == "h264"][0]
    a = [s for s in info["streams"] if s["codec_type"] == "audio"][0]
    assert (v["width"], v["height"]) == (1920, 1080)
    assert a["codec_name"] == "aac" and a["sample_rate"] == "48000"
    assert abs(float(info["format"]["duration"]) - t.info.length) < 0.6
    back = tagio.read(job.dst)
    assert back.values.get("title") == "Song One"
    assert back.values.get("artist") == "Dave"
    assert back.pictures, "the cover rides along as the MP4's artwork"
    assert not list(job.dst.parent.glob(".*rifftag-making*")), "no temp left"


def test_a_looped_clip_runs_the_length_of_the_song(song):
    t = song()
    _clip(t.path.with_suffix(".mp4"))          # 0.4 s clip, 1 s song
    job = ytvideo.plan([t])[0]
    assert job.visual.kind == "video"
    ytvideo.make(job)
    info = _probe(job.dst)
    assert abs(float(info["format"]["duration"]) - t.info.length) < 0.3


def test_4k_and_every_layout_compose(song, tmp_path):
    vis = ytvideo.plan([song()])[0].visual
    for layout in ytvideo.LAYOUTS:
        out = ytvideo.compose_frame(vis, tmp_path / f"{layout}.png",
                                    layout=layout, size="2160")
        info = _probe(out)["streams"][0]
        assert (info["width"], info["height"]) == (3840, 2160)


def test_a_failure_leaves_nothing_behind(song, tmp_path):
    t = song()
    bad = tmp_path / "broken.jpg"
    bad.write_bytes(b"not a picture")
    job = ytvideo.plan([t], overrides={t.path: bad})[0]
    with pytest.raises(ytvideo.VideoError):
        ytvideo.make(job)
    assert not job.dst.exists()
    assert not list(job.dst.parent.glob(".*")) if job.dst.parent.exists() \
        else True


def test_run_carries_on_past_a_failure(song, tmp_path):
    a, b = song("01 - A", title="A"), song("02 - B", title="B")
    bad = tmp_path / "broken.png"
    bad.write_bytes(b"nope")
    jobs = ytvideo.plan([a, b], overrides={a.path: bad})
    failures = ytvideo.run(jobs)
    assert [j.dst.name for j, _ in failures] == ["Dave - A.mp4"]
    assert jobs[1].dst.exists()


def test_the_songs_are_never_touched(song):
    t = song()
    before = t.path.read_bytes()
    ytvideo.run(ytvideo.plan([t]))
    assert t.path.read_bytes() == before


# --- the dialog ---------------------------------------------------------------

@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_dialog_lists_every_song_with_its_picture(qapp, song):
    from rifftag.gui.ytvideo import YouTubeVideoDialog
    a, b = song("01 - A", title="A"), song("02 - B", title="B")
    _image(b.path.with_suffix(".jpg"))
    dlg = YouTubeVideoDialog([a, b])
    assert dlg.table.rowCount() == 2
    assert dlg.table.item(0, 1).text() == "Cover art (embedded)"
    assert dlg.table.item(1, 1).text() == "Same name: 02 - B.jpg"
    assert dlg.table.item(0, 2).text() == "YouTube/Dave - A.mp4"
    assert "2 video" in dlg.btn_go.text()
    assert not dlg.preview.pixmap().isNull(), "the first row is previewed"
    dlg.done(0)


def test_dialog_per_song_picture_and_back(qapp, song, tmp_path, monkeypatch):
    from rifftag.gui import ytvideo as gui
    a, b = song("01 - A", title="A"), song("02 - B", title="B")
    own = _image(tmp_path / "own.png")
    dlg = gui.YouTubeVideoDialog([a, b])
    monkeypatch.setattr(dlg, "_ask_file", lambda: own)
    dlg.table.clearSelection()
    dlg.table.selectRow(1)
    dlg._pick_for_rows()
    assert dlg.table.item(1, 1).text() == "own.png"
    assert dlg.table.item(0, 1).text() == "Cover art (embedded)"
    dlg.table.selectRow(1)
    dlg._unpick_rows()
    assert dlg.table.item(1, 1).text() == "Cover art (embedded)"
    dlg.done(0)


def test_dialog_makes_the_videos(qapp, song):
    from PyQt6.QtCore import QEventLoop, QTimer
    from rifftag.gui.ytvideo import YouTubeVideoDialog
    a = song("01 - A", title="A")
    dlg = YouTubeVideoDialog([a])
    loop = QEventLoop()
    dlg.made.connect(loop.quit)
    QTimer.singleShot(60_000, loop.quit)
    dlg._start()
    loop.exec()
    assert (a.path.parent / "YouTube" / "Dave - A.mp4").exists()
    assert dlg.status.text().startswith("Done: 1 video(s) made")
    assert "already made" in dlg.table.item(0, 3).text()
    dlg.done(0)


def test_open_folder_button_waits_for_the_folder(qapp, song, monkeypatch):
    from rifftag.gui import ytvideo as gui
    a = song("01 - A", title="A")
    dlg = gui.YouTubeVideoDialog([a])
    folder = a.path.parent / "YouTube"
    assert not dlg.btn_folder.isEnabled(), "nothing made yet, no folder"
    folder.mkdir()
    dlg.refresh()
    assert dlg.btn_folder.isEnabled()
    opened = []
    monkeypatch.setattr(gui.QDesktopServices, "openUrl",
                        lambda url: opened.append(url.toLocalFile()))
    dlg.btn_folder.click()
    assert opened == [str(folder)]
    dlg.done(0)


def test_reachable_from_the_tools_menu_and_toolbar(qapp):
    from PyQt6.QtWidgets import QMenu
    from rifftag.gui.main import MainWindow
    w = MainWindow()
    tools = [m for m in w.menuBar().findChildren(QMenu)
             if m.title() == "&Tools"][0]
    hit = [a for a in tools.actions() if a.text() == "Make YouTube videos…"]
    assert hit and hit[0].shortcut().toString() == "Ctrl+Shift+Y"
    assert any(a.text() == "Make YouTube videos…" for a in w.toolbar.actions())
    w.close()
