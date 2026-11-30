"""Options → Customize toolbar: tick what shows on the quick-tools strip.

Dave asked for it 2026-11-29 along with a "restore to default". Only
visibility is stored (QSettings ``toolbar_hidden``, a JSON list of keys);
the order stays fixed, which keeps the groups and separators meaningful and
means a new item added in a later version simply appears in its place.
Hiding a button never removes its menu entry or keyboard shortcut.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QListWidget,
                             QListWidgetItem, QPushButton, QVBoxLayout)


class ToolbarDialog(QDialog):
    def __init__(self, items, hidden, default_hidden, parent=None):
        """``items``: [(key, label, QIcon)] in strip order."""
        super().__init__(parent)
        self.setWindowTitle("Customize toolbar")
        self.default_hidden = set(default_hidden)
        #: the result, read after exec(); None means "restore defaults"
        self.hidden: set[str] | None = set(hidden)

        intro = QLabel("Tick what shows on the toolbar. Hidden buttons stay "
                       "in the menus and keep their shortcuts.")
        intro.setWordWrap(True)
        self.list = QListWidget()
        for key, label, icon in items:
            item = QListWidgetItem(icon, label)
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked if key in hidden
                               else Qt.CheckState.Checked)
            self.list.addItem(item)

        self.btn_defaults = QPushButton("&Restore defaults")
        self.btn_defaults.clicked.connect(self._restore)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        box.addButton(self.btn_defaults,
                      QDialogButtonBox.ButtonRole.ResetRole)
        box.accepted.connect(self._ok)
        box.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addWidget(self.list, 1)
        lay.addWidget(box)
        self.resize(400, 700)
        self._restoring = False

    def _items(self):
        return [self.list.item(i) for i in range(self.list.count())]

    def _restore(self) -> None:
        """Ticks back to the defaults; OK saves them as "no preference", so
        future default changes reach this user too."""
        for item in self._items():
            key = item.data(Qt.ItemDataRole.UserRole)
            item.setCheckState(Qt.CheckState.Unchecked
                               if key in self.default_hidden
                               else Qt.CheckState.Checked)
        self._restoring = True

    def _ok(self) -> None:
        hidden = {item.data(Qt.ItemDataRole.UserRole) for item in self._items()
                  if item.checkState() != Qt.CheckState.Checked}
        self.hidden = None if (self._restoring and
                               hidden == self.default_hidden) else hidden
        self.accept()
