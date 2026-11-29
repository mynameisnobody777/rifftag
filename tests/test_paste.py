"""Ctrl+V pastes a copied picture: tag editor, main window, YouTube maker.

The clipboard is the offscreen platform's own, in-process — nothing here
touches the desktop clipboard.
"""

import shutil

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QMimeData, Qt, QUrl                    # noqa: E402
from PyQt6.QtGui import QColor, QImage                          # noqa: E402
from PyQt6.QtTest import QTest                                  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox           # noqa: E402

from rifftag import tagio                                       # noqa: E402
from rifftag.gui import art                                     # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def clip(qapp):
    board = QApplication.clipboard()
    board.clear()
    yield board
    board.clear()


def _red(w=40, h=30) -> QImage:
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor("red"))
    return img


def _ctrl_v(widget):
    QTest.keyClick(widget, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)


def test_an_image_on_the_clipboard_comes_out_as_jpeg(clip):
    clip.setImage(_red())
    assert art.clipboard_has_image()
    data, mime = art.from_clipboard()
    assert mime == "image/jpeg" and data[:2] == b"\xff\xd8"


def test_a_copied_picture_file_passes_through_untouched(clip, tmp_path,
                                                         jpeg_bytes):
    pic = tmp_path / "cover.jpg"
    pic.write_bytes(jpeg_bytes)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(pic))])
    clip.setMimeData(mime)
    assert art.from_clipboard() == (jpeg_bytes, "image/jpeg")


def test_no_picture_is_a_clear_error(clip):
    clip.setText("just words")
    assert not art.clipboard_has_image()
    with pytest.raises(art.ArtError):
        art.from_clipboard()


# --- tag editor ---------------------------------------------------------------

def test_ctrl_v_in_the_tag_editor_sets_the_cover_even_from_a_text_field(
        qapp, clip, sample):
    from rifftag.gui.tageditor import TagEditorDialog
    path = sample("mp3", "song")
    tagio.write(path, {"title": "Song"})
    dlg = TagEditorDialog([tagio.read(path)])
    dlg.show()
    clip.setImage(_red())
    title = dlg.inputs["title"]
    _ctrl_v(title)
    assert title.text() == "Song", "the field was not pasted into"
    assert dlg._pictures and dlg._pictures[0].mime == "image/jpeg"
    assert dlg.art_check.isChecked()
    assert tagio.read(path).pictures == [], "nothing written before Save"
    dlg.done(0)


def test_text_on_the_clipboard_still_pastes_into_the_field(qapp, clip, sample):
    from rifftag.gui.tageditor import TagEditorDialog
    path = sample("mp3", "song")
    dlg = TagEditorDialog([tagio.read(path)])
    dlg.show()
    clip.setText("Typed Title")
    title = dlg.inputs["title"]
    title.clear()
    _ctrl_v(title)
    assert title.text() == "Typed Title"
    assert not dlg._pictures
    dlg.done(0)


def test_a_closed_window_stops_listening(qapp, clip, sample):
    """A dialog is hidden, not destroyed, when it closes; its catcher must
    not stay on the application's event path (that made the suite 5x
    slower before)."""
    from rifftag.gui.tageditor import TagEditorDialog
    dlg = TagEditorDialog([tagio.read(sample("mp3", "song"))])
    catcher = dlg._paste_catcher
    assert not catcher._listening, "not shown yet"
    dlg.show()
    assert catcher._listening
    dlg.done(0)
    assert not catcher._listening
    clip.setImage(_red())
    _ctrl_v(dlg.inputs["title"])
    assert not dlg._pictures


# --- main window --------------------------------------------------------------

def _main(monkeypatch, tracks, answer):
    from rifftag.gui.main import MainWindow
    w = MainWindow()
    monkeypatch.setattr(w, "selected_tracks", lambda: tracks)
    asked = []

    def question(*a, **k):
        asked.append(a[2] if len(a) > 2 else "")
        return answer
    monkeypatch.setattr(QMessageBox, "question", question)
    return w, asked


def test_main_window_paste_asks_then_writes_the_cover(qapp, clip, sample,
                                                      monkeypatch):
    path = sample("mp3", "song")
    w, asked = _main(monkeypatch, [tagio.read(path)],
                     QMessageBox.StandardButton.Yes)
    clip.setImage(_red())
    w._paste_cover()
    assert asked and "1 selected file" in asked[0]
    assert tagio.read(path).pictures, "the cover was written"
    w.close()


def test_main_window_paste_answered_no_writes_nothing(qapp, clip, sample,
                                                      monkeypatch):
    path = sample("mp3", "song")
    before = path.read_bytes()
    w, asked = _main(monkeypatch, [tagio.read(path)],
                     QMessageBox.StandardButton.No)
    clip.setImage(_red())
    w._paste_cover()
    assert asked and path.read_bytes() == before
    w.close()


# --- YouTube maker ------------------------------------------------------------

@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_ctrl_v_gives_the_selected_songs_the_pasted_picture(qapp, clip,
                                                            sample):
    from rifftag.gui.ytvideo import YouTubeVideoDialog
    a, b = sample("flac", "01 - A"), sample("flac", "02 - B")
    for p, t in ((a, "A"), (b, "B")):
        tagio.write(p, {"artist": "Dave", "title": t})
    dlg = YouTubeVideoDialog([tagio.read(a), tagio.read(b)])
    dlg.show()
    dlg.table.clearSelection()
    dlg.table.selectRow(1)
    clip.setImage(_red(64, 48))
    _ctrl_v(dlg.table)
    assert dlg.table.item(1, 1).text() == "Pasted picture 1.jpg"
    assert dlg.table.item(0, 1).text() != "Pasted picture 1.jpg"
    job = dlg.jobs[1]
    assert job.visual.source == "picked" and job.visual.path.exists()
    assert job.visual.path.parent != a.parent, "nothing written by the songs"
    dlg.done(0)
