"""Tools → Download subtitles (OpenSubtitles.com).

Every selected video is searched (exact-file hash first, then by name) on a
worker thread; the best hit is pre-chosen for each file, and clicking a file
shows all its hits so another can be picked. Download saves
``Movie (Year).eng.srt`` beside the video. For MKVs the window can hand
straight on to Embed subtitles, which does the safe remux — this window never
touches a video file. The client and its rules are in
:mod:`rifftag.opensubs`.
"""

from __future__ import annotations

import time

from PyQt6.QtCore import QObject, Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox,
                             QDialog, QHBoxLayout, QHeaderView, QLabel,
                             QLineEdit, QPushButton, QSplitter, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from .. import opensubs
from .model import apply_zebra

MKV_EXTS = (".mkv", ".mka", ".webm")


class _Worker(QObject):
    """Runs ``[(row, fn)]`` in order; each fn's return value or error is
    reported per row. Network code never runs on the GUI thread."""

    started_row = pyqtSignal(int)
    done_row = pyqtSignal(int, object, str)       # row, result, error
    finished = pyqtSignal()

    def __init__(self, jobs):
        super().__init__()
        self.jobs = jobs
        self.stop = False

    def run(self) -> None:
        for row, fn in self.jobs:
            if self.stop:
                break
            self.started_row.emit(row)
            try:
                self.done_row.emit(row, fn(), "")
            except opensubs.QuotaError as exc:
                self.done_row.emit(row, None, str(exc))
                break                               # every later one fails too
            except opensubs.OpenSubsError as exc:
                self.done_row.emit(row, None, str(exc))
            except OSError as exc:
                self.done_row.emit(row, None, f"Could not save: {exc}")
            except Exception as exc:                # never kill the thread
                self.done_row.emit(row, None, f"{type(exc).__name__}: {exc}")
        self.finished.emit()


class SubtitleDownloadDialog(QDialog):
    def __init__(self, tracks, parent=None, *, settings=None,
                 user_agent: str = "RiffTag v1", auto_search: bool = True):
        super().__init__(parent)
        self.setWindowTitle("Download Subtitles — OpenSubtitles.com")
        self.resize(1000, 620)
        self.settings = settings
        self.videos = [t for t in tracks if opensubs.is_video(t.path)]
        self.tracks = {t.path: t for t in self.videos}
        self.results: dict[int, list[opensubs.Result]] = {}
        self.chosen: dict[int, opensubs.Result] = {}
        self.saved: dict[int, object] = {}          # row -> Path
        #: MKVs to hand to Embed subtitles once this window closes
        self.embed_tracks: list = []
        self.running = False
        self._thread: QThread | None = None
        self._worker: _Worker | None = None
        self.client = self._client(user_agent)

        # -- top row: language + search by name --
        self.lang = QComboBox()
        for code, name in opensubs.LANGUAGES:
            self.lang.addItem(name, code)
        stored = str(self._setting("opensubs_lang", "en") or "en")
        i = self.lang.findData(stored)
        self.lang.setCurrentIndex(max(i, 0))
        self.query = QLineEdit()
        self.query.setPlaceholderText(
            "Name to search for the highlighted file, if the automatic "
            "search finds the wrong film")
        self.query.returnPressed.connect(self._search_current)
        self.btn_search = QPushButton("&Search again")
        self.btn_search.setToolTip(
            "Search every file again (or just the highlighted one by the "
            "name typed on the left)")
        self.btn_search.clicked.connect(self._search_clicked)
        top = QHBoxLayout()
        top.addWidget(QLabel("Language:"))
        top.addWidget(self.lang)
        top.addWidget(self.query, 1)
        top.addWidget(self.btn_search)

        # -- files --
        self.files = QTableWidget(len(self.videos), 3)
        self.files.setHorizontalHeaderLabels(["File", "Chosen subtitle",
                                              "Status"])
        self._table_style(self.files)
        self.files.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        for row, t in enumerate(self.videos):
            for col, text in enumerate((t.path.name, "", "")):
                self.files.setItem(row, col, QTableWidgetItem(text))
        self.files.setColumnWidth(0, 380)
        self.files.setColumnWidth(1, 340)
        self.files.currentCellChanged.connect(
            lambda row, *_: self._show_results(row))

        # -- results for the highlighted file --
        self.hits = QTableWidget(0, 5)
        self.hits.setHorizontalHeaderLabels(
            ["Release", "For", "Language", "Downloads", "Notes"])
        self._table_style(self.hits)
        self.hits.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self.hits.setColumnWidth(0, 380)
        self.hits.setColumnWidth(1, 220)
        self.hits.cellClicked.connect(lambda r, _c: self._choose(r))
        hits_box = QWidget()
        hl = QVBoxLayout(hits_box)
        hl.setContentsMargins(0, 0, 0, 0)
        self.hits_label = QLabel("Results for the highlighted file — click "
                                 "one to choose it:")
        hl.addWidget(self.hits_label)
        hl.addWidget(self.hits, 1)

        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.files)
        split.addWidget(hits_box)
        split.setSizes([220, 320])

        self.status = QLabel("")
        self.status.setWordWrap(True)

        has_mkv = any(t.path.suffix.lower() in MKV_EXTS for t in self.videos)
        self.embed_check = QCheckBox("Then embed them into the MKV files")
        self.embed_check.setToolTip(
            "Opens Embed subtitles afterwards, which rebuilds each MKV into a "
            "checked temporary copy before swapping it in. Other formats keep "
            "the .srt beside them, which Plex and players read.")
        self.embed_check.setVisible(has_mkv)
        self.embed_check.setChecked(
            has_mkv and self._setting("opensubs_embed", "true") in
            (True, "true"))

        self.btn_go = QPushButton("&Download")
        self.btn_go.clicked.connect(self._download)
        self.btn_close = QPushButton("&Close")
        self.btn_close.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addWidget(self.embed_check)
        buttons.addStretch(1)
        buttons.addWidget(self.btn_go)
        buttons.addWidget(self.btn_close)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        lay.addWidget(self.status)
        lay.addLayout(buttons)

        self._update_go()
        if not self.videos:
            self.status.setText("None of the selected files is a video.")
            self.btn_search.setEnabled(False)
        elif not self.client.available:
            self.status.setText(opensubs.KEY_HINT)
            self.btn_search.setEnabled(False)
        else:
            self.files.setCurrentCell(0, 0)
            if auto_search:
                self._search_all()

    # -- plumbing --

    @staticmethod
    def _table_style(table: QTableWidget) -> None:
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().setVisible(False)
        apply_zebra(table)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)

    def _setting(self, key: str, default=""):
        return default if self.settings is None else \
            self.settings.value(key, default)

    def _client(self, user_agent: str) -> opensubs.OpenSubtitles:
        token = str(self._setting("opensubs_token", "") or "")
        try:
            age = time.time() - float(self._setting("opensubs_token_time", 0)
                                      or 0)
        except (TypeError, ValueError):
            age = float("inf")
        if age > opensubs.TOKEN_LIFETIME:
            token = ""
        return opensubs.OpenSubtitles(
            str(self._setting("opensubs_key", "") or ""),
            str(self._setting("opensubs_user", "") or ""),
            str(self._setting("opensubs_password", "") or ""),
            token=token,
            base_url=str(self._setting("opensubs_host", "") or "")
            if token else "",
            user_agent=user_agent)

    def _remember_login(self) -> None:
        if self.settings is None or not self.client.token:
            return
        if self.client.token != self._setting("opensubs_token", ""):
            self.settings.setValue("opensubs_token", self.client.token)
            self.settings.setValue("opensubs_token_time", time.time())
            self.settings.setValue("opensubs_host", self.client.host)

    def _language(self) -> str:
        return str(self.lang.currentData() or "en")

    def _set(self, row: int, col: int, text: str) -> None:
        self.files.item(row, col).setText(text)
        if col == 2:
            self.files.item(row, col).setToolTip(text)

    def _run(self, jobs, on_done, on_finished) -> None:
        self.running = True
        for w in (self.btn_go, self.btn_search, self.btn_close, self.lang,
                  self.query):
            w.setEnabled(False)
        self._thread = QThread()
        self._worker = _Worker(jobs)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.started_row.connect(
            lambda row: self.files.setCurrentCell(row, 0))
        self._worker.done_row.connect(on_done)
        self._worker.finished.connect(self._thread.quit)
        self._worker.finished.connect(lambda: self._finished(on_finished))
        self._thread.start()

    def _finished(self, then) -> None:
        if self._thread is not None:
            self._thread.wait(2000)
        self._thread = self._worker = None
        self.running = False
        for w in (self.btn_search, self.btn_close, self.lang, self.query):
            w.setEnabled(True)
        self._update_go()
        then()

    # -- search --

    def _search_clicked(self) -> None:
        if self.query.text().strip():
            self._search_current()
        else:
            self._search_all()

    def _search_current(self) -> None:
        row = self.files.currentRow()
        if row < 0 or not self.client.available or self.running:
            return
        self._search_rows([row], self.query.text().strip())

    def _search_all(self) -> None:
        self._search_rows(list(range(len(self.videos))), "")

    def _search_rows(self, rows, query: str) -> None:
        if self.settings is not None:
            self.settings.setValue("opensubs_lang", self._language())
        lang = self._language()
        for row in rows:
            self._set(row, 2, "Waiting…")
        jobs = [(row, lambda t=self.videos[row]:
                 self.client.search(t.path, lang, query,
                                    year=self._year_tag(t))) for row in rows]
        self.status.setText(f"Searching OpenSubtitles for {len(rows)} "
                            "file(s)…")
        self._run(jobs, self._searched, self._search_finished)

    @staticmethod
    def _year_tag(track) -> str:
        """The year tag, for a file renamed to just its title."""
        values = getattr(track, "values", None) or {}
        return str(values.get("year") or "")[:4]

    def _searched(self, row: int, results, error: str) -> None:
        if error:
            self._set(row, 2, error.splitlines()[0])
            self.status.setText(error)
            return
        self.results[row] = results or []
        self.chosen.pop(row, None)
        if results:
            self.chosen[row] = results[0]
            exact = sum(1 for r in results if r.hash_match)
            self._set(row, 2, f"{len(results)} found"
                      + (f", {exact} exact file match" if exact else ""))
        else:
            self._set(row, 2, "Nothing found — try a name above")
        note = getattr(results, "note", "")
        if note:
            self.files.item(row, 2).setToolTip(note)
            if not results:
                self.status.setText(note)
        self._set(row, 1, self._describe(self.chosen.get(row)))
        if row == self.files.currentRow():
            self._show_results(row)

    def _search_finished(self) -> None:
        found = len(self.chosen)
        if not found and len(self.videos) == 1:
            return                  # keep the note saying what was searched
        self.status.setText(
            f"Found subtitles for {found} of {len(self.videos)} file(s). "
            "Click a file to see all its results."
            if found else "No subtitles found. Type a name above and press "
            "Search again.")

    @staticmethod
    def _describe(r) -> str:
        if r is None:
            return ""
        return (("✓ " if r.hash_match else "") + (r.release or r.file_name)
                + (f"  [{r.language}]" if r.language else ""))

    def _show_results(self, row: int) -> None:
        results = self.results.get(row, [])
        self.hits.setRowCount(len(results))
        chosen = self.chosen.get(row)
        for i, r in enumerate(results):
            for col, text in enumerate((r.release or r.file_name, r.what,
                                        r.language, str(r.downloads),
                                        r.flags)):
                self.hits.setItem(i, col, QTableWidgetItem(text))
            if chosen is not None and r.file_id == chosen.file_id:
                self.hits.selectRow(i)
        if 0 <= row < len(self.videos):
            self.hits_label.setText(
                f"Results for {self.videos[row].path.name} — click one to "
                "choose it (✓ = timed for this exact file):")

    def _choose(self, hit_row: int) -> None:
        row = self.files.currentRow()
        results = self.results.get(row, [])
        if 0 <= hit_row < len(results):
            self.chosen[row] = results[hit_row]
            self._set(row, 1, self._describe(results[hit_row]))
            self._update_go()

    # -- download --

    def _update_go(self) -> None:
        todo = [r for r in self.chosen if r not in self.saved]
        self.btn_go.setText(f"&Download {len(todo)} subtitle(s)")
        self.btn_go.setEnabled(bool(todo) and not self.running)

    def _download(self) -> None:
        if not self.client.can_download:
            self.status.setText(
                "Downloading needs your OpenSubtitles username and password "
                "as well as the API key (searching only needs the key).\n"
                + opensubs.KEY_HINT)
            return
        if self.settings is not None:
            self.settings.setValue("opensubs_embed",
                                   self.embed_check.isChecked())
        rows = sorted(r for r in self.chosen if r not in self.saved)
        for row in rows:
            self._set(row, 2, "Waiting…")
        jobs = [(row, lambda p=self.videos[row].path, c=self.chosen[row]:
                 self.client.download(p, c)) for row in rows]
        self.status.setText(f"Downloading {len(rows)} subtitle(s)…")
        self._run(jobs, self._downloaded, self._download_finished)

    def _downloaded(self, row: int, path, error: str) -> None:
        if error:
            self._set(row, 2, error.splitlines()[0])
            self.status.setText(error)
            return
        self.saved[row] = path
        self._set(row, 2, f"Saved {path.name}")

    def _download_finished(self) -> None:
        self._remember_login()
        left = self.client.remaining
        msg = f"Saved {len(self.saved)} subtitle file(s)."
        if left is not None:
            msg += f" {left} download(s) left today."
        self.status.setText(msg)
        mkv = [self.videos[row] for row in self.saved
               if self.videos[row].path.suffix.lower() in MKV_EXTS]
        if mkv and self.embed_check.isChecked():
            self.embed_tracks = mkv
            self.accept()

    # -- closing --

    def done(self, result: int) -> None:
        if self.running and self._worker is not None:
            self._worker.stop = True        # let the current request finish
            if self._thread is not None:
                self._thread.quit()
                self._thread.wait(opensubs.TIMEOUT * 1000)
        super().done(result)


class AccountDialog(QDialog):
    """Options → OpenSubtitles account: API key, username, password.

    Stored in RiffTag's settings file like the TMDB key and Discogs token
    (``~/.config/rifftag/RiffTag.conf`` on Linux, the registry on Windows),
    which is plain text — said in the window so nobody is surprised. Changing
    anything drops the saved login token so the next download logs in fresh.
    """

    FIELDS = (("opensubs_key", "API key"), ("opensubs_user", "Username"),
              ("opensubs_password", "Password"))

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        from PyQt6.QtWidgets import QDialogButtonBox, QFormLayout
        self.setWindowTitle("OpenSubtitles account")
        self.settings = settings
        intro = QLabel(
            "Subtitles come from <a href='https://www.opensubtitles.com/'>"
            "OpenSubtitles.com</a>. You need a free account there:<br>"
            "1. Sign up at opensubtitles.com.<br>"
            "2. Open <a href='https://www.opensubtitles.com/consumers'>"
            "opensubtitles.com/consumers</a> → <b>New consumer</b> and copy "
            "its API key.<br>"
            "Searching needs only the key; downloading also needs your "
            "username and password. Free accounts get a limited number of "
            "downloads a day.")
        intro.setOpenExternalLinks(True)
        intro.setWordWrap(True)
        form = QFormLayout()
        self.edits: dict[str, QLineEdit] = {}
        for key, label in self.FIELDS:
            edit = QLineEdit(str(settings.value(key, "") or ""))
            if key == "opensubs_password":
                edit.setEchoMode(QLineEdit.EchoMode.Password)
            self.edits[key] = edit
            form.addRow(label + ":", edit)
        note = QLabel("<small>Saved in RiffTag's settings on this computer, "
                      "not encrypted.</small>")
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                               | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addLayout(form)
        lay.addWidget(note)
        lay.addWidget(box)
        self.resize(520, 0)

    def _save(self) -> None:
        changed = False
        for key, edit in self.edits.items():
            value = edit.text() if key == "opensubs_password" \
                else edit.text().strip()
            if value != str(self.settings.value(key, "") or ""):
                changed = True
            self.settings.setValue(key, value)
        if changed:
            self.settings.remove("opensubs_token")
            self.settings.remove("opensubs_token_time")
            self.settings.remove("opensubs_host")
        self.accept()
