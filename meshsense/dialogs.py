from __future__ import annotations

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QCheckBox, QColorDialog, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QPushButton


class NodeEditDialog(QDialog):
    def __init__(self, node: str, meta: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Edit node {node}")
        self.setMinimumWidth(380)
        self.color = meta.get("color") or "#4c9aff"
        form = QFormLayout(self)
        self.alias = QLineEdit(meta.get("alias", ""))
        self.alias.setPlaceholderText("e.g. Workshop, Kitchen propane")
        self.notes = QLineEdit(meta.get("notes", ""))
        self.color_btn = QPushButton("Choose…")
        self.color_btn.clicked.connect(self._pick)
        self._paint()
        self.hidden = QCheckBox("Hide this node from the dashboard")
        self.hidden.setChecked(bool(meta.get("hidden")))
        form.addRow("Name", self.alias)
        form.addRow("Notes", self.notes)
        form.addRow("Plot colour", self.color_btn)
        form.addRow(self.hidden)
        hint = QLabel("Hidden nodes keep recording. Their red alarm-level alerts still show.")
        hint.setObjectName("muted")
        form.addRow(hint)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        form.addRow(bb)

    def _paint(self) -> None:
        self.color_btn.setStyleSheet(f"background:{self.color}; color:#06101f; font-weight:600;")

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self.color), self, "Plot colour")
        if c.isValid():
            self.color = c.name()
            self._paint()

    def values(self) -> dict:
        return {"alias": self.alias.text().strip(), "notes": self.notes.text().strip(),
                "hidden": self.hidden.isChecked(), "color": self.color}
