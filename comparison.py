"""Read-only comparison of two annotation files."""
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                               QListWidget, QMessageBox, QPlainTextEdit, QPushButton,
                               QSplitter, QVBoxLayout, QWidget)

import core


def read_annotations(path):
    records = core.parse_preannotation_text(Path(path).read_text(encoding="utf-8-sig"))
    result = {}
    for record in records:
        if not isinstance(record, dict) or type(record.get("id")) is not int or record["id"] < 1:
            raise ValueError("Each record must have a positive dialogue number (id).")
        lid = record["id"]
        if lid in result:
            raise ValueError("Dialogue #%d appears more than once." % lid)
        if not isinstance(record.get("annotations", {}), dict):
            raise ValueError("Annotations for dialogue #%d must be an object." % lid)
        result[lid] = record
    return result


def normalized_tasks(tasks):
    def judgement(row):
        if not isinstance(row, dict):
            return row
        label = row.get("label")
        labels = label if isinstance(label, list) else [label] if label else []
        value = {**row, "label": sorted(labels, key=str)}
        if not value.get("is_speaker"):
            value.pop("is_speaker", None)
        return value

    return {key: sorted((judgement(row) for row in value), key=lambda row: json.dumps(row, sort_keys=True))
            if isinstance(value, list) else judgement(value) for key, value in tasks.items()}


def payload(record):
    parts = record.get("parts", [])
    if isinstance(parts, list) and all(isinstance(part, dict) and isinstance(part.get("annotations", {}), dict)
                                       for part in parts):
        parts = [{**p, "annotations": normalized_tasks(p.get("annotations", {}))} for p in parts]
        parts.sort(key=lambda p: (str(p.get("start_char")), str(p.get("end_char"))))
    return {"line_type": record.get("line_type", "dialogue"),
            "annotations": normalized_tasks(record.get("annotations", {})),
            "review_flag": record.get("review_flag", False),
            "review_comment": record.get("review_comment", ""), "parts": parts}


def compare_rows(left, right):
    for lid in sorted(left.keys() | right.keys()):
        a, b = left.get(lid), right.get(lid)
        if a is None:
            status = "Only in B"
        elif b is None:
            status = "Only in A"
        elif a.get("uid") and b.get("uid") and a["uid"] != b["uid"]:
            status = "Different subtitle"
        else:
            status = "Same" if payload(a) == payload(b) else "Different"
        yield lid, status, a, b


def describe(record):
    def task_lines(tasks):
        lines = []
        names = {t["id"]: t["name"] for t in core.DEFAULT_SCHEMA["tasks"]}
        for task, value in tasks.items():
            lines.append(names.get(task, task))
            for row in value if isinstance(value, list) else [value]:
                if not isinstance(row, dict):
                    lines.append(str(row))
                    continue
                labels = ", ".join(map(str, row["label"]))
                character = row.get("character") or ""
                speaker = " (speaker)" if row.get("is_speaker") else ""
                lines.append("  " + (character + speaker + " · " if character else "") + (labels or "No label"))
                if row.get("rationale"):
                    lines.append("  " + str(row["rationale"]))
        return lines or ["No task labels"]

    data = payload(record)
    lines = ["Annotator · " + str(record.get("annotator") or "Unknown")]
    lines.extend(value for key, value in record.items() if key.startswith("text_") and isinstance(value, str))
    lines.extend(["", "Type · " + str(data["line_type"])])
    if data["review_flag"]:
        lines.append("Flagged for review")
    if data["review_comment"]:
        lines.append("Review note · " + str(data["review_comment"]))
    lines.extend(["", "Whole dialogue", *task_lines(data["annotations"])])
    for part in data["parts"] if isinstance(data["parts"], list) else []:
        if isinstance(part, dict) and isinstance(part.get("annotations"), dict):
            lines.extend(["", "Text part · " + str(part.get("text", "")),
                          *task_lines(normalized_tasks(part["annotations"]))])
    return "\n".join(lines)


class ComparisonDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Compare annotation files")
        self.resize(970, 665)
        self.files = [None, None]
        self.names = []
        self.panels = []
        self.rows = []
        layout = QVBoxLayout(self)
        split = QSplitter()
        for index, side in enumerate(("A", "B")):
            box = QWidget()
            column = QVBoxLayout(box)
            button = QPushButton("Open file %s…" % side)
            button.clicked.connect(lambda checked=False, number=index: self.open_file(number))
            name = QLabel("No file selected")
            name.setWordWrap(True)
            name.setTextFormat(Qt.TextFormat.PlainText)
            panel = QPlainTextEdit()
            panel.setReadOnly(True)
            column.addWidget(button)
            column.addWidget(name)
            column.addWidget(panel)
            self.names.append(name)
            self.panels.append(panel)
            split.addWidget(box)
        self.differences = QCheckBox("Show differences only")
        self.differences.setChecked(True)
        self.differences.toggled.connect(self.refresh)
        self.summary = QLabel("Open two annotation files to compare dialogue numbers.")
        self.lines = QListWidget()
        self.lines.setMaximumHeight(160)
        self.lines.currentRowChanged.connect(self.show_line)
        layout.addWidget(self.differences)
        layout.addWidget(self.summary)
        layout.addWidget(self.lines)
        layout.addWidget(split, 1)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        layout.addLayout(row)

    def open_file(self, side):
        path, _ = QFileDialog.getOpenFileName(self, "Open annotation file", "", "JSON / JSONL (*.json *.jsonl)")
        if not path:
            return
        try:
            self.files[side] = read_annotations(path)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Could not open annotation file", str(error))
            return
        self.names[side].setText(Path(path).name)
        self.names[side].setToolTip(path)
        self.refresh()

    def refresh(self):
        if any(file is None for file in self.files):
            return
        all_rows = list(compare_rows(*self.files))
        self.rows = [row for row in all_rows if not self.differences.isChecked() or row[1] != "Same"]
        different = sum(row[1] != "Same" for row in all_rows)
        self.summary.setText("%d of %d dialogue numbers differ" % (different, len(all_rows)))
        self.lines.clear()
        for lid, status, *_ in self.rows:
            self.lines.addItem("#%d · %s" % (lid, status))
        self.lines.setCurrentRow(0 if self.rows else -1)
        if not self.rows:
            self.show_line(-1)

    def show_line(self, index):
        for panel, record in zip(self.panels, self.rows[index][2:] if index >= 0 else (None, None)):
            if record is None:
                panel.setPlainText("No record in this file" if index >= 0 else "")
                continue
            panel.setPlainText(describe(record))
