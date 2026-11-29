"""Tools → Make YouTube videos.

One row per song: what picture (or looping clip) its video will show, and
the file it will become. Every song gets the album cover by default; any row
can be given its own picture, and a picture named like the song
(``03 - Song.jpg``) is picked up by itself. The preview on the right is the
real first frame, composed by the same ffmpeg graph the video uses.

The engine is :mod:`rifftag.ytvideo`; this is only the window.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from PyQt6.QtCore import QObject, QThread, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QPixmap
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox,
                             QComboBox, QDialog, QFileDialog, QFormLayout,
                             QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                             QProgressBar, QPushButton, QStyle,
                             QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import ytvideo
from ..tagio import WriteOptions
from .art import ArtError, PasteCatcher, from_clipboard
from .model import apply_zebra

PICK_FILTER = ("Pictures and clips (*.jpg *.jpeg *.png *.webp *.bmp *.gif "
               "*.mp4 *.m4v *.mov *.mkv *.webm *.avi);;All files (*)")


class _Worker(QObject):
    file_started = pyqtSignal(object)          # Job
    file_progress = pyqtSignal(object, float)  # Job, 0..1
    finished = pyqtSignal(object)              # [(Job, error)]

    def __init__(self, jobs, layout, size, options):
        super().__init__()
        self.jobs, self.layout, self.size = jobs, layout, size
        self.options = options
        self.stop = False

    def run(self) -> None:
        try:
            failures = ytvideo.run(
                self.jobs, layout=self.layout, size=self.size,
                options=self.options,
                file_started=self.file_started.emit,
                progress=self.file_progress.emit,
                should_stop=lambda: self.stop)
        except Exception as exc:              # never die silently
            failures = [(j, f"{type(exc).__name__}: {exc}")
                        for j in ytvideo.to_make(self.jobs)]
        self.finished.emit(failures)


class YouTubeVideoDialog(QDialog):
    made = pyqtSignal()                       # something was written

    COLS = ("Song", "Picture", "Video file", "Status")

    def __init__(self, tracks, options: WriteOptions | None = None,
                 parent=None, settings=None):
        super().__init__(parent)
        self.setWindowTitle("Make YouTube Videos")
        self.resize(1180, 640)
        self.tracks = list(tracks)
        self.options = options or WriteOptions()
        self.settings = settings
        self.overrides: dict[Path, Path] = {}
        self.everyone: Path | None = None
        self.jobs: list[ytvideo.Job] = []
        self.running = False
        self._thread: QThread | None = None
        self._worker: _Worker | None = None
        self._tmp = tempfile.TemporaryDirectory(prefix="rifftag-ytprev-")
        self._preview_cache: dict[tuple, QPixmap] = {}
        self._pasted = 0

        intro = QLabel(
            "Each song becomes an MP4 ready to upload: its picture (or a "
            "looping clip) with the song, in a <b>YouTube</b> subfolder "
            "beside it. A picture named like the song — "
            "<code>03 - Song.jpg</code> — is used for that song by itself; "
            "or select songs and press <b>Ctrl+V</b> to paste a picture you "
            "copied. The songs are never changed.")
        intro.setWordWrap(True)

        # --- settings ---
        self.everyone_box = QComboBox()
        self.everyone_box.addItem("Each song's own cover art", None)
        self.everyone_box.addItem("Choose a picture or clip…", "pick")
        self.everyone_box.activated.connect(self._everyone_changed)
        self.everyone_box.setToolTip(
            "What every video shows unless a song has its own picture")
        self.match_names = QCheckBox(
            "Use a picture or clip named like the song when there is one")
        self.match_names.setChecked(self._setting("yt_match", True, bool))
        self.match_names.toggled.connect(self.refresh)
        self.layout_box = QComboBox()
        for key, label in ytvideo.LAYOUTS.items():
            self.layout_box.addItem(label, key)
        self.size_box = QComboBox()
        self.size_box.addItem("1920 × 1080 (HD)", "1080")
        self.size_box.addItem("3840 × 2160 (4K — YouTube streams it sharper)",
                              "2160")
        self.naming_box = QComboBox()
        for key, label in ytvideo.NAMINGS.items():
            self.naming_box.addItem(label, key)
        self.subfolder = QLineEdit(self._setting("yt_subfolder", "YouTube",
                                                 str))
        for box, key in ((self.layout_box, "yt_layout"),
                         (self.size_box, "yt_size"),
                         (self.naming_box, "yt_naming")):
            i = box.findData(self._setting(key, box.itemData(0), str))
            box.setCurrentIndex(max(i, 0))
            box.currentIndexChanged.connect(self.refresh)
        self.subfolder.textEdited.connect(self.refresh)

        form = QFormLayout()
        form.addRow("Every video shows:", self.everyone_box)
        form.addRow("", self.match_names)
        form.addRow("Picture layout:", self.layout_box)
        form.addRow("Size:", self.size_box)
        form.addRow("Name the videos:", self.naming_box)
        form.addRow("Into subfolder:", self.subfolder)

        # --- table ---
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        apply_zebra(self.table)
        self.table.itemSelectionChanged.connect(self._show_preview)
        self.table.itemSelectionChanged.connect(self._update_folder_button)
        self.table.cellDoubleClicked.connect(lambda *_: self._pick_for_rows())

        self.btn_pick = QPushButton("&Picture for selected song(s)…")
        self.btn_pick.setToolTip("Give the selected songs their own picture "
                                 "or clip (double-click a row does the same; "
                                 "Ctrl+V pastes a copied picture)")
        self.btn_pick.clicked.connect(self._pick_for_rows)
        self._paste_catcher = PasteCatcher(self, self.paste_for_rows)
        self.btn_unpick = QPushButton("Back to &default")
        self.btn_unpick.clicked.connect(self._unpick_rows)
        row_buttons = QHBoxLayout()
        row_buttons.addWidget(self.btn_pick)
        row_buttons.addWidget(self.btn_unpick)
        row_buttons.addStretch(1)

        # --- preview ---
        self.preview = QLabel("Select a song to see its video")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedSize(384, 216)
        self.preview.setStyleSheet("background:#05090c;color:#9db3c0;"
                                   "border:1px solid #22303c")
        self.preview_note = QLabel("")
        self.preview_note.setWordWrap(True)
        self.preview_note.setFixedWidth(384)
        side = QVBoxLayout()
        side.addLayout(form)
        side.addSpacing(8)
        side.addWidget(QLabel("<b>Preview</b> — the video's first frame"))
        side.addWidget(self.preview)
        side.addWidget(self.preview_note)
        side.addStretch(1)

        left = QVBoxLayout()
        left.addWidget(self.table, 1)
        left.addLayout(row_buttons)
        middle = QHBoxLayout()
        middle.addLayout(left, 1)
        middle.addSpacing(10)
        middle.addLayout(side)

        # --- bottom ---
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.hide()
        self.btn_go = QPushButton("&Make videos")
        self.btn_go.setDefault(True)
        self.btn_go.clicked.connect(self._start)
        self.btn_folder = QPushButton("Open video &folder")
        self.btn_folder.setIcon(self.style().standardIcon(
            QStyle.StandardPixmap.SP_DirOpenIcon))
        self.btn_folder.setToolTip("Open the folder the selected song's "
                                   "video goes into")
        self.btn_folder.clicked.connect(self._open_folder)
        self.btn_close = QPushButton("&Close")
        self.btn_close.clicked.connect(self.reject)
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.progress)
        bottom.addWidget(self.btn_folder)
        bottom.addWidget(self.btn_go)
        bottom.addWidget(self.btn_close)

        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addLayout(middle, 1)
        lay.addLayout(bottom)

        self.refresh()
        if self.table.rowCount():
            self.table.selectRow(0)
        if not ytvideo.ffmpeg_available():
            self.btn_go.setEnabled(False)
            self.status.setText(
                "ffmpeg is not installed — sudo apt install ffmpeg")

    # --- settings helpers ---

    def _setting(self, key, default, kind):
        if self.settings is None:
            return default
        value = self.settings.value(key, default)
        if kind is bool:
            return value in (True, "true", "1", 1)
        return kind(value) if value is not None else default

    def _remember(self) -> None:
        if self.settings is None:
            return
        self.settings.setValue("yt_match", self.match_names.isChecked())
        self.settings.setValue("yt_layout", self.layout_box.currentData())
        self.settings.setValue("yt_size", self.size_box.currentData())
        self.settings.setValue("yt_naming", self.naming_box.currentData())
        self.settings.setValue("yt_subfolder", self.subfolder.text())

    def _last_dir(self) -> str:
        if self.settings is not None:
            d = self.settings.value("yt_last_dir", "")
            if d:
                return str(d)
        return str(self.tracks[0].path.parent) if self.tracks else ""

    def _ask_file(self) -> Path | None:
        name, _ = QFileDialog.getOpenFileName(
            self, "Picture or clip", self._last_dir(), PICK_FILTER)
        if not name:
            return None
        path = Path(name)
        if not ytvideo.kind_of(path):
            self.status.setText(f"{path.name}: not a picture or video RiffTag "
                                "knows")
            return None
        if self.settings is not None:
            self.settings.setValue("yt_last_dir", str(path.parent))
        return path

    # --- choosing pictures ---

    def _everyone_changed(self, index: int) -> None:
        data = self.everyone_box.itemData(index)
        if data == "pick":
            path = self._ask_file()
            if path is not None:
                self.everyone = path
                # Keep one entry for the chosen file, replaced each time.
                while self.everyone_box.count() > 2:
                    self.everyone_box.removeItem(2)
                self.everyone_box.addItem(path.name, str(path))
                self.everyone_box.setCurrentIndex(2)
            else:
                self.everyone_box.setCurrentIndex(2 if self.everyone else 0)
        elif data is None:
            self.everyone = None
        else:
            self.everyone = Path(data)
        self.refresh()

    def _selected_rows(self) -> list[int]:
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def _pick_for_rows(self) -> None:
        rows = self._selected_rows()
        if not rows or self.running:
            return
        path = self._ask_file()
        if path is None:
            return
        for r in rows:
            self.overrides[Path(self.jobs[r].track.path)] = path
        self.refresh()

    def paste_for_rows(self) -> None:
        """Ctrl+V: the clipboard's picture for the selected songs.

        Saved into the dialog's own temp folder (the songs' folders are
        left alone), which lives until the window closes — the videos are
        made before then.
        """
        if self.running:
            return
        rows = self._selected_rows()
        if not rows:
            self.status.setText("Select the songs to paste the picture "
                                "onto first.")
            return
        try:
            data, mime = from_clipboard()
        except ArtError as exc:
            self.status.setText(f"Not used: {exc}")
            return
        self._pasted += 1
        ext = ".png" if mime == "image/png" else ".jpg"
        path = Path(self._tmp.name) / f"Pasted picture {self._pasted}{ext}"
        path.write_bytes(data)
        for r in rows:
            self.overrides[Path(self.jobs[r].track.path)] = path
        self.refresh()

    def _unpick_rows(self) -> None:
        for r in self._selected_rows():
            self.overrides.pop(Path(self.jobs[r].track.path), None)
        self.refresh()

    # --- table ---

    def current_layout(self) -> str:
        return self.layout_box.currentData()

    def current_size(self) -> str:
        return self.size_box.currentData()

    def refresh(self, *_, status: bool = True) -> None:
        keep = self._selected_rows()
        self.jobs = ytvideo.plan(
            self.tracks, overrides=self.overrides, everyone=self.everyone,
            match_names=self.match_names.isChecked(),
            naming=self.naming_box.currentData(),
            subfolder=self.subfolder.text())
        self.table.setRowCount(len(self.jobs))
        for row, job in enumerate(self.jobs):
            label = job.visual.label or "—"
            if job.visual.kind == "video":
                label += "  (looped)"
            becomes = "" if job.skipped else \
                f"{job.dst.parent.name}/{job.dst.name}"
            for col, text in enumerate((Path(job.track.path).name, label,
                                        becomes, job.note or "Ready")):
                item = QTableWidgetItem(text)
                if col == 1 and job.visual.path is not None:
                    item.setToolTip(str(job.visual.path))
                if col == 2 and becomes:
                    item.setToolTip(str(job.dst))
                self.table.setItem(row, col, item)
        self.table.resizeColumnsToContents()
        for col, cap in ((0, 300), (1, 260), (2, 300)):
            if self.table.columnWidth(col) > cap:
                self.table.setColumnWidth(col, cap)
        if keep:
            self.table.blockSignals(True)
            for r in keep:
                if r < self.table.rowCount():
                    self.table.selectRow(r)
            self.table.blockSignals(False)
        todo = len(ytvideo.to_make(self.jobs))
        if status:
            skipped = len(self.jobs) - todo
            self.status.setText(f"{todo} video(s) to make"
                                + (f", {skipped} skipped" if skipped else ""))
        self.btn_go.setText(f"&Make {todo} video(s)" if todo else "&Make videos")
        self.btn_go.setEnabled(bool(todo) and ytvideo.ffmpeg_available()
                               and not self.running)
        self._update_folder_button()
        self._show_preview()

    # --- preview ---

    def _show_preview(self) -> None:
        rows = self._selected_rows()
        if not rows or rows[0] >= len(self.jobs):
            return
        job = self.jobs[rows[0]]
        v = job.visual
        if not v.source:
            self.preview.setPixmap(QPixmap())
            self.preview.setText("No picture for this song yet")
            self.preview_note.setText("")
            return
        ident = str(v.path) if v.path else hash(v.picture.data)
        key = (ident, self.current_layout())
        pix = self._preview_cache.get(key)
        if pix is None:
            out = Path(self._tmp.name) / f"p{len(self._preview_cache)}.png"
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                ytvideo.compose_frame(v, out, layout=self.current_layout(),
                                      size="1080")
                pix = QPixmap(str(out)).scaled(
                    self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation)
                self._preview_cache[key] = pix
            except ytvideo.VideoError as exc:
                self.preview.setPixmap(QPixmap())
                self.preview.setText("No preview")
                self.preview_note.setText(str(exc))
                return
            finally:
                QApplication.restoreOverrideCursor()
        self.preview.setPixmap(pix)
        what = ("A looping clip, cut at the end of the song — a real "
                "encode, so allow a few minutes per song."
                if v.kind == "video" else
                "A still picture — about 15 seconds for a four-minute song.")
        self.preview_note.setText(what)

    # --- running ---

    def _start(self) -> None:
        work = ytvideo.to_make(self.jobs)
        if not work:
            return
        self._remember()
        self.running = True
        self._set_busy(True)
        self._rows = {id(j): r for r, j in enumerate(self.jobs)}
        self._total, self._done = len(work), 0
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.show()

        self._thread = QThread(self)
        self._worker = _Worker(self.jobs, self.current_layout(),
                               self.current_size(), self.options)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.file_started.connect(self._on_started)
        self._worker.file_progress.connect(self._on_progress)
        self._worker.finished.connect(self._on_finished)
        self._worker.finished.connect(self._thread.quit)
        self._thread.start()

    def _set_cell(self, job, text: str) -> None:
        row = self._rows.get(id(job))
        if row is not None:
            self.table.setItem(row, 3, QTableWidgetItem(text))

    def _on_started(self, job) -> None:
        self._done_frac = 0.0
        self._set_cell(job, "Making…")
        self.status.setText(f"Video {self._done + 1} of {self._total}: "
                            f"{job.dst.name}")

    def _on_progress(self, job, frac: float) -> None:
        self._set_cell(job, f"Making… {int(frac * 100)}%")
        overall = (self._done + frac) / max(self._total, 1)
        self.progress.setValue(int(overall * 1000))

    def _on_finished(self, failures) -> None:
        if self._thread is not None:
            self._thread.wait(5000)
        self._thread = self._worker = None
        self.running = False
        self._set_busy(False)
        self.progress.hide()
        self.made.emit()
        failed = {id(j): e for j, e in failures}
        made = self._total - len(failures)
        self.refresh(status=False)       # finished videos now "already made"
        for job, err in failures:
            for r, j in enumerate(self.jobs):
                if Path(j.track.path) == Path(job.track.path):
                    self.table.setItem(r, 3, QTableWidgetItem(err))
        folder = ""
        if made and self.jobs:
            folder = f" — in the {self.jobs[0].dst.parent.name} folder"
        self.status.setText(f"Done: {made} video(s) made"
                            + (f", {len(failed)} failed" if failed else "")
                            + folder + ".")

    # --- the output folder ---

    def video_folder(self) -> Path | None:
        """Where the selected song's video goes (the first song's if none
        is selected): an album can be made from several folders."""
        if not self.jobs:
            return None
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        row = rows[0] if rows and rows[0] < len(self.jobs) else 0
        return self.jobs[row].dst.parent

    def _update_folder_button(self) -> None:
        if not hasattr(self, "btn_folder"):
            return
        folder = self.video_folder()
        self.btn_folder.setEnabled(bool(folder and folder.is_dir()))

    def _open_folder(self) -> None:
        folder = self.video_folder()
        if folder and folder.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _set_busy(self, busy: bool) -> None:
        for w in (self.everyone_box, self.match_names, self.layout_box,
                  self.size_box, self.naming_box, self.subfolder,
                  self.btn_pick, self.btn_unpick, self.btn_go):
            w.setEnabled(not busy)
        self.btn_close.setText("&Stop" if busy else "&Close")

    def reject(self) -> None:
        """Close, or stop a run in progress — the button does both."""
        if self.running:
            if self._worker is not None:
                self._worker.stop = True
            self.status.setText("Stopping…")
            return
        self._remember()
        super().reject()

    def closeEvent(self, event) -> None:
        if self.running:
            if self._worker is not None:
                self._worker.stop = True
            event.ignore()
            return
        super().closeEvent(event)

    def done(self, result: int) -> None:
        if self.running:
            return
        self._tmp.cleanup()
        super().done(result)
