"""Compare two annotation files and export the reviewer's decisions."""
import copy
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                               QListWidget, QMessageBox, QPlainTextEdit, QPushButton,
                               QSplitter, QTabBar, QVBoxLayout, QWidget)

import core


def read_annotations(path, metadata=None):
    content = Path(path).read_text(encoding="utf-8-sig")
    records = core.parse_preannotation_text(content)
    if metadata is not None:
        try:
            data = json.loads(content)
        except ValueError:
            data = None
        if isinstance(data, dict) and isinstance(data.get("items"), dict):
            metadata.update({key: data[key] for key in ("version", "annotator", "schema", "task_schema", "movie", "subs")
                             if key in data})
    result = {}
    for record in records:
        if not isinstance(record, dict) or type(record.get("id")) is not int or record["id"] < 1:
            raise ValueError("Each record must have a positive dialogue number (id).")
        lid = record["id"]
        if lid in result:
            raise ValueError("Dialogue #%d appears more than once." % lid)
        if not isinstance(record.get("annotations", {}), dict):
            raise ValueError("Annotations for dialogue #%d must be an object." % lid)
        parts = record.get("parts", [])
        if not isinstance(parts, list) or not all(isinstance(part, dict)
                and type(part.get("start_char")) is int and type(part.get("end_char")) is int
                and 0 <= part["start_char"] < part["end_char"]
                and isinstance(part.get("text"), str) and bool(part["text"].strip())
                and isinstance(part.get("annotations", {}), dict) for part in parts):
            raise ValueError("Invalid text parts for dialogue #%d." % lid)
        if len({(part["start_char"], part["end_char"]) for part in parts}) != len(parts):
            raise ValueError("Duplicate text ranges for dialogue #%d." % lid)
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


TASK_NAMES = {task["id"]: task["name"] for task in core.DEFAULT_SCHEMA["tasks"]}


def scopes(record):
    if record is None:
        return {}
    return {None: record.get("annotations", {}),
            **{(part["start_char"], part["end_char"], part.get("text", "")): part.get("annotations", {})
               for part in record.get("parts", [])}}


def incompatible(line):
    left, right = line
    if not left or not right:
        return False
    if (left.get("uid") and right.get("uid") and left["uid"] != right["uid"]
            or left.get("line_type", "dialogue") != right.get("line_type", "dialogue")):
        return True
    texts = [{scope[:2]: scope[2] for scope in scopes(record) if scope is not None} for record in line]
    return any(texts[0][bounds] != texts[1][bounds] for bounds in texts[0].keys() & texts[1].keys())


def finalize_line(lid, sources, choices, flags):
    whole_choice = choices.get((lid, None, None))
    if incompatible(sources) and whole_choice is None:
        raise ValueError("#%d needs a whole-dialogue choice because the subtitle or line type differs." % lid)
    chosen = whole_choice if whole_choice is not None else (0 if sources[0] is not None else 1)
    result = copy.deepcopy(sources[chosen])
    task_sets = [scopes(source) for source in sources]
    if not incompatible(sources):
        merged = {}
        for scope in dict.fromkeys([*task_sets[0], *task_sets[1]]):
            pair = [source.get(scope, {}) for source in task_sets]
            merged[scope] = {}
            for task in dict.fromkeys([*pair[0], *pair[1]]):
                side = choices.get((lid, scope, task), whole_choice)
                if side is None:
                    if all(task in tasks for tasks in pair) and normalized_tasks(pair[0])[task] != normalized_tasks(pair[1])[task]:
                        raise ValueError("#%d needs a choice for %s." % (lid, TASK_NAMES.get(task, task)))
                    side = 0 if task in pair[0] else 1
                if task in pair[side]:
                    merged[scope][task] = copy.deepcopy(pair[side][task])
        result["annotations"] = merged.get(None, {})
        result["parts"] = [{"start_char": scope[0], "end_char": scope[1], "text": scope[2], "annotations": tasks}
                           for scope, tasks in merged.items() if scope is not None and tasks]
    notes = []
    for side, source in enumerate(sources):
        if source and (source.get("review_flag") or source.get("review_comment")):
            notes.append("%s · %s" % ("AB"[side], source.get("review_comment") or "Flagged in source"))
    marks = [(scope, task, side) for cue, scope, task, side in flags if cue == lid]
    for scope, task, side in sorted(marks, key=str):
        text = " · " + scope[2].replace("\n", " ") if scope else ""
        notes.append("%s · %s%s" % ("AB"[side], TASK_NAMES.get(task, task), text))
    result["review_flag"] = bool(marks or any(source and source.get("review_flag") for source in sources))
    result["review_comment"] = "\n".join(notes)
    return result


def describe_value(value):
    if value is None:
        return "No annotation for this task"
    lines = []
    for row in value if isinstance(value, list) else [value]:
        if not isinstance(row, dict):
            lines.append(str(row))
            continue
        labels = row.get("label") or []
        character = row.get("character") or ""
        if character:
            lines.append(character + (" (speaker)" if row.get("is_speaker") else ""))
        lines.append(", ".join(map(str, labels)) if isinstance(labels, list) else str(labels))
        if row.get("rationale"):
            lines.append(str(row["rationale"]))
        lines.append("")
    return "\n".join(lines).strip() or "No label"


class ComparisonDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Compare annotation files")
        self.resize(970, 665)
        self.files = [None, None]
        self.headers = [{}, {}]
        self.choices = {}
        self.flags = set()
        self.use_line = []
        self.use_task = []
        self.flag_buttons = []
        self.task_ids = []
        self.loading = False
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
            use_line = QPushButton("Use all from %s" % side)
            use_line.clicked.connect(lambda checked=False, number=index: self.choose(number, whole=True))
            column.addWidget(use_line)
            column.addWidget(panel, 1)
            actions = QHBoxLayout()
            use_task = QPushButton("Use task from %s" % side)
            use_task.clicked.connect(lambda checked=False, number=index: self.choose(number))
            flag = QCheckBox("Flag this annotation")
            flag.toggled.connect(lambda checked, number=index: self.set_flag(number, checked))
            actions.addWidget(use_task)
            actions.addWidget(flag)
            column.addLayout(actions)
            self.use_line.append(use_line)
            self.use_task.append(use_task)
            self.flag_buttons.append(flag)
            self.names.append(name)
            self.panels.append(panel)
            split.addWidget(box)
        self.differences = QCheckBox("Show differences only")
        self.differences.setChecked(True)
        self.differences.toggled.connect(self.refresh)
        self.only_flagged = QCheckBox("Flagged only")
        self.only_flagged.toggled.connect(self.refresh)
        self.summary = QLabel("Open two annotation files to compare dialogue numbers.")
        self.lines = QListWidget()
        self.lines.setMaximumHeight(110)
        self.lines.currentRowChanged.connect(self.show_line)
        filters = QHBoxLayout()
        filters.addWidget(self.differences)
        filters.addWidget(self.only_flagged)
        filters.addStretch()
        layout.addLayout(filters)
        layout.addWidget(self.summary)
        layout.addWidget(self.lines)
        self.scope = QComboBox()
        self.scope.setAccessibleName("Annotation scope")
        self.scope.currentIndexChanged.connect(self.load_tasks)
        layout.addWidget(self.scope)
        self.tasks = QTabBar()
        self.tasks.setUsesScrollButtons(True)
        self.tasks.currentChanged.connect(self.show_task)
        layout.addWidget(self.tasks)
        layout.addWidget(split, 1)
        self.selection_status = QLabel()
        layout.addWidget(self.selection_status)
        self.export_button = QPushButton("Export final JSON…")
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self.export_final)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.export_button)
        row.addWidget(close)
        layout.addLayout(row)
        self.show_line(-1)

    def open_file(self, side):
        path, _ = QFileDialog.getOpenFileName(self, "Open annotation file", "", "JSON / JSONL (*.json *.jsonl)")
        if not path:
            return
        header = {}
        try:
            records = read_annotations(path, header)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Could not open annotation file", str(error))
            return
        other = self.headers[1 - side]
        if header.get("task_schema") and other.get("task_schema") and (
                core._schema_core(header["task_schema"]) != core._schema_core(other["task_schema"])):
            QMessageBox.warning(self, "Different task templates", "Choose annotation files using the same task template.")
            return
        if (self.choices or self.flags) and QMessageBox.question(
                self, "Replace review file?", "Replacing a file clears the choices and flags in this review.") != QMessageBox.StandardButton.Yes:
            return
        self.choices.clear()
        self.flags.clear()
        self.files[side] = records
        self.headers[side] = header
        self.names[side].setText(Path(path).name)
        self.names[side].setToolTip(path)
        self.refresh()

    def refresh(self):
        if any(file is None for file in self.files):
            return
        previous = self.selected_line()
        all_rows = list(compare_rows(*self.files))
        flagged = {key[0] for key in self.flags}
        flagged.update(lid for lid, _, a, b in all_rows if any(r and r.get("review_flag") for r in (a, b)))
        self.rows = [row for row in all_rows if
                     (not self.differences.isChecked() or row[1] != "Same" or self.only_flagged.isChecked())
                     and (not self.only_flagged.isChecked() or row[0] in flagged)]
        different = sum(row[1] != "Same" for row in all_rows)
        self.summary.setText("%d of %d dialogue numbers differ" % (different, len(all_rows)))
        self.lines.blockSignals(True)
        self.lines.clear()
        for lid, status, *_ in self.rows:
            self.lines.addItem("#%d · %s%s" % (lid, status, " · Flagged" if lid in flagged else ""))
        index = next((i for i, row in enumerate(self.rows) if previous and row[0] == previous[0]),
                     0 if self.rows else -1)
        self.lines.setCurrentRow(index)
        self.lines.blockSignals(False)
        self.export_button.setEnabled(bool(all_rows))
        self.show_line(index)

    def selected_line(self):
        index = self.lines.currentRow()
        return self.rows[index] if 0 <= index < len(self.rows) else None

    def show_line(self, index):
        line = self.selected_line()
        self.scope.blockSignals(True)
        self.scope.clear()
        self.scope.addItem("Whole dialogue")
        if line:
            parts = (scopes(line[2]).keys() | scopes(line[3]).keys()) - {None}
            for scope in sorted(parts):
                self.scope.addItem("Text part · " + " ".join(scope[2].split())[:65], scope)
        self.scope.setVisible(self.scope.count() > 1)
        self.scope.blockSignals(False)
        self.load_tasks()

    def load_tasks(self, *_):
        line = self.selected_line()
        scope = self.scope.currentData()
        pair = [scopes(r).get(scope, {}) for r in line[2:]] if line else [{}, {}]
        present = pair[0].keys() | pair[1].keys()
        self.tasks.blockSignals(True)
        while self.tasks.count():
            self.tasks.removeTab(0)
        self.task_ids = list(dict.fromkeys([*TASK_NAMES, *sorted(present)]))
        for task in self.task_ids:
            self.tasks.addTab(TASK_NAMES.get(task, task))
        self.tasks.setCurrentIndex(next((i for i, task in enumerate(self.task_ids) if task in present), 0))
        self.tasks.blockSignals(False)
        self.show_task()

    def show_task(self, *_):
        line = self.selected_line()
        scope = self.scope.currentData()
        task = self.task_ids[self.tasks.currentIndex()]
        key = (line[0], scope, task) if line else None
        whole = self.choices.get((line[0], None, None)) if line else None
        selected = self.choices.get(key, whole)
        blocked = line and incompatible(line[2:])
        self.loading = True
        for side, source in enumerate(line[2:] if line else (None, None)):
            value = scopes(source).get(scope, {}).get(task)
            if source is not None:
                details = [str(source.get("annotator") or "Unknown annotator"), source.get("line_type", "dialogue")]
                if source.get("review_flag"):
                    details.append("Flagged: " + (source.get("review_comment") or "No note"))
                body = " · ".join(details) + "\n\n" + describe_value(value)
            else:
                body = "No record in this file" if line else ""
            self.panels[side].setPlainText(body)
            self.use_line[side].setEnabled(source is not None)
            self.use_task[side].setEnabled(value is not None and not blocked)
            self.flag_buttons[side].setEnabled(value is not None)
            self.flag_buttons[side].setChecked(key is not None and (*key, side) in self.flags)
        self.loading = False
        if selected is not None:
            self.selection_status.setText("Selected · " + "AB"[selected])
        elif blocked:
            self.selection_status.setText("Choose one whole dialogue to resolve the subtitle or line type difference.")
        else:
            self.selection_status.setText("Choose A or B where the same task differs. Matching and one-sided tasks are included automatically.")

    def choose(self, side, whole=False):
        line = self.selected_line()
        if line is None:
            return
        lid = line[0]
        if whole:
            self.choices = {key: value for key, value in self.choices.items() if key[0] != lid}
            key = (lid, None, None)
        else:
            key = (lid, self.scope.currentData(), self.task_ids[self.tasks.currentIndex()])
        self.choices[key] = side
        self.show_task()

    def set_flag(self, side, checked):
        line = self.selected_line()
        if self.loading or line is None:
            return
        key = (line[0], self.scope.currentData(), self.task_ids[self.tasks.currentIndex()], side)
        if checked:
            self.flags.add(key)
            if " · Flagged" not in self.lines.currentItem().text():
                self.lines.currentItem().setText(self.lines.currentItem().text() + " · Flagged")
        else:
            self.flags.discard(key)
            if not any(flag[0] == line[0] for flag in self.flags) and not any(
                    source and source.get("review_flag") for source in line[2:]):
                if self.only_flagged.isChecked():
                    self.refresh()
                else:
                    self.lines.currentItem().setText(self.lines.currentItem().text().removesuffix(" · Flagged"))

    def final_data(self):
        records = [finalize_line(lid, (a, b), self.choices, self.flags) for lid, _, a, b in compare_rows(*self.files)]
        header = next((h for h in self.headers if h.get("schema")), {})
        if header and all(record.get("uid") for record in records):
            items = {}
            for record in records:
                items[str(record["id"])] = {"uid": record["uid"], "tasks": record["annotations"],
                                            "line_type": record.get("line_type", "dialogue"),
                                            **core.annotation_metadata(record)}
            return {**header, "items": items}
        return {"records": records}

    def export_final(self):
        try:
            data = self.final_data()
        except ValueError as error:
            QMessageBox.information(self, "Review choices needed", str(error))
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export final annotations", "final.annotations.json", "JSON (*.json)")
        if not path:
            return
        if any(name.toolTip() and Path(path).resolve() == Path(name.toolTip()).resolve() for name in self.names):
            QMessageBox.warning(self, "Choose another file", "Save the final annotations to a new file.")
            return
        try:
            Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as error:
            QMessageBox.warning(self, "Could not export final annotations", str(error))
            return
        self.selection_status.setText("Exported " + Path(path).name)
