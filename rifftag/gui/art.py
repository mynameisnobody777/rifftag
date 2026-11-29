"""Dropping pictures onto the cover-art panels.

Three sources have to work, because all three are how people actually move a
picture around: a file dragged from the file manager, an image dragged
straight out of a browser or image viewer (no file involved — the bytes come
in on the clipboard), and a plain file path as text.

**Pasting** (Ctrl+V, or right-click → Paste picture) takes the same three
shapes from the clipboard: "Copy image" in a browser or ChatGPT, Ctrl+C on a
file in the file manager. :class:`PasteCatcher` lets a whole window answer
Ctrl+V, but only when the clipboard holds a picture — a text field with
text on the clipboard still pastes text, as it always did.

**JPEG and PNG pass through byte for byte.** Re-encoding a cover someone
already exported at 3000×3000 would cost quality for nothing. Anything else —
WebP, BMP, GIF, TIFF — is converted to JPEG, because that is what tag readers
and stores reliably understand.
"""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import (QBuffer, QByteArray, QEvent, QIODevice, QObject, Qt,
                          pyqtSignal)
from PyQt6.QtGui import QImage, QKeySequence, QPalette
from PyQt6.QtWidgets import (QAbstractSpinBox, QApplication, QComboBox,
                             QLabel, QLineEdit, QMenu, QPlainTextEdit,
                             QTextEdit)

#: What a drop is allowed to carry.
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif",
                  ".tif", ".tiff")
#: Kept as-is rather than re-encoded.
PASS_THROUGH = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".png": "image/png"}
#: Quality for the formats that have to be converted.
JPEG_QUALITY = 92


class ArtError(Exception):
    pass


def to_jpeg(image: QImage) -> bytes:
    """Encode a QImage as JPEG. Raises ArtError rather than returning junk."""
    if image.isNull():
        raise ArtError("that image could not be read")
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "JPEG", JPEG_QUALITY):
        raise ArtError("that image could not be converted to JPEG")
    return bytes(buffer.data())


def from_path(path) -> tuple[bytes, str]:
    """Read a picture file. Returns (data, mime type)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in IMAGE_SUFFIXES:
        raise ArtError(f"{path.name} is not a picture file")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ArtError(f"{path.name}: {exc}") from exc
    if suffix in PASS_THROUGH:
        # Byte for byte: a 3000x3000 cover must not lose a generation to a
        # re-encode it never needed.
        return raw, PASS_THROUGH[suffix]
    return to_jpeg(QImage.fromData(raw)), "image/jpeg"


def from_mime(mime) -> tuple[bytes, str]:
    """Pull a picture out of dropped mime data, whatever shape it arrives in."""
    if mime.hasUrls():
        for url in mime.urls():
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            if path.suffix.lower() in IMAGE_SUFFIXES:
                return from_path(path)
        raise ArtError("none of those files are pictures")
    if mime.hasImage():
        image = QImage(mime.imageData())
        return to_jpeg(image), "image/jpeg"
    if mime.hasText():
        candidate = Path(mime.text().strip().replace("file://", ""))
        if candidate.is_file():
            return from_path(candidate)
    raise ArtError("nothing dropped that looks like a picture")


def carries_image(mime) -> bool:
    """Cheap test for dragEnter — does not read the file."""
    if mime.hasImage():
        return True
    if mime.hasUrls():
        return any(url.isLocalFile()
                   and Path(url.toLocalFile()).suffix.lower() in IMAGE_SUFFIXES
                   for url in mime.urls())
    if mime.hasText():
        text = mime.text().strip().replace("file://", "")
        return Path(text).suffix.lower() in IMAGE_SUFFIXES
    return False


def clipboard_mime():
    clip = QApplication.clipboard()
    return clip.mimeData() if clip is not None else None


def clipboard_has_image() -> bool:
    mime = clipboard_mime()
    return bool(mime is not None and carries_image(mime))


def from_clipboard() -> tuple[bytes, str]:
    """The picture on the clipboard. Returns (data, mime type)."""
    mime = clipboard_mime()
    if mime is None or not carries_image(mime):
        raise ArtError("there is no picture on the clipboard")
    return from_mime(mime)


def _is_text_input(widget) -> bool:
    if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit,
                           QAbstractSpinBox)):
        return True
    return isinstance(widget, QComboBox) and widget.isEditable()


class PasteCatcher(QObject):
    """Ctrl+V anywhere in ``window`` pastes a picture through ``on_paste``.

    An application event filter rather than a QShortcut: the tag editor
    nearly always has a text field focused, and a QLineEdit claims Ctrl+V
    for itself before any window shortcut is asked. So the key press is
    caught first and passed on untouched unless the clipboard holds a
    picture — and if a text field is focused and the clipboard also holds
    text (a file copied in the file manager carries its path as text), the
    text paste wins: typing in a field never turns into a cover change.
    """

    def __init__(self, window, on_paste):
        super().__init__(window)
        self.window = window
        self.on_paste = on_paste
        self._listening = False
        # Listen application-wide only while the window is on screen: a
        # closed dialog is hidden, not destroyed, and every app filter runs
        # on every event — a pile of them made the test suite 5x slower.
        window.installEventFilter(self)
        if window.isVisible():
            self._listen(True)

    def _listen(self, on: bool) -> None:
        app = QApplication.instance()
        if app is None or on == self._listening:
            return
        if on:
            app.installEventFilter(self)
        else:
            app.removeEventFilter(self)
        self._listening = on

    def eventFilter(self, obj, event) -> bool:
        kind = event.type()
        if obj is self.window:
            if kind == QEvent.Type.Show:
                self._listen(True)
            elif kind in (QEvent.Type.Hide, QEvent.Type.Close):
                self._listen(False)
        if (kind != QEvent.Type.KeyPress
                or not event.matches(QKeySequence.StandardKey.Paste)):
            return False
        try:
            if not hasattr(obj, "window") or obj.window() is not self.window:
                return False
        except (RuntimeError, TypeError):   # gone, or not a widget
            return False
        mime = clipboard_mime()
        if mime is None or not carries_image(mime):
            return False
        focus = QApplication.focusWidget()
        if _is_text_input(focus) and mime.hasText() and not mime.hasImage():
            return False
        self.on_paste()
        return True


def as_jpeg(data: bytes, mime: str) -> bytes:
    """JPEG bytes, converting only when the source is not already JPEG.

    Used for folder.jpg, where the file name is the convention the whole app
    looks for — writing folder.png beside an existing folder.jpg would leave
    the old one winning the lookup.
    """
    if mime == "image/jpeg":
        return data
    return to_jpeg(QImage.fromData(data))


class ArtDropLabel(QLabel):
    """A cover-art box you can drop a picture onto.

    The highlight is done with the widget's own palette, never a stylesheet:
    a stylesheet switches the widget to QStyleSheetStyle, which caches the
    colours it resolved at parse time and would leave this box showing the
    previous theme after a switch.
    """

    art_dropped = pyqtSignal(bytes, str)     # data, mime type
    drop_failed = pyqtSignal(str)

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setAcceptDrops(True)
        self._lit = False

    # --- pasting ---

    def paste(self) -> None:
        """The clipboard's picture, delivered exactly like a drop."""
        try:
            data, mime = from_clipboard()
        except ArtError as exc:
            self.drop_failed.emit(str(exc))
            return
        self.art_dropped.emit(data, mime)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        act = menu.addAction("&Paste picture")
        act.setShortcut(QKeySequence.StandardKey.Paste)
        act.setEnabled(clipboard_has_image())
        act.triggered.connect(self.paste)
        menu.exec(event.globalPos())

    # --- drag and drop ---

    def dragEnterEvent(self, event) -> None:
        if carries_image(event.mimeData()):
            event.acceptProposedAction()
            self._light(True)
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._light(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self._light(False)
        try:
            data, mime = from_mime(event.mimeData())
        except ArtError as exc:
            self.drop_failed.emit(str(exc))
            event.ignore()
            return
        event.acceptProposedAction()
        self.art_dropped.emit(data, mime)

    def _light(self, on: bool) -> None:
        if on == self._lit:
            return
        self._lit = on
        palette = QPalette(self.palette())
        if on:
            palette.setColor(QPalette.ColorRole.Window,
                             palette.color(QPalette.ColorRole.Highlight))
        else:
            palette.setColor(QPalette.ColorRole.Window,
                             QPalette().color(QPalette.ColorRole.Window))
        self.setPalette(palette)
        self.setAutoFillBackground(on)
        self.update()
