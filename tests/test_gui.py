"""GUI smoke test (offscreen): python -I -m unittest tests.test_gui  (needs PySide6)"""
import json, os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
try:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    import app as APP, core
except ImportError:
    APP = None
SAMPLE = os.path.join(os.path.dirname(__file__), "..", "sample")


@unittest.skipIf(APP is None, "PySide6 not installed")
class Gui(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qa = QApplication.instance() or QApplication([])

    def make_window(self, **extra):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        cfg = {"subs": os.path.join(SAMPLE, "demo.fa.srt"), "subs2": os.path.join(SAMPLE, "demo.en.srt"),
               "annotator": "test", "outdir": directory.name, **extra}
        w = APP.MainWindow()
        w.set_project(core.Project(cfg))
        w.show()
        self.addCleanup(w.close)
        return w

    def test_task_selection_and_pending_partial_lines(self):
        w = self.make_window()
        w.task_list.setCurrentRow(1)
        self.assertEqual(w.active, 1)
        self.assertEqual(w.cards_stack.currentIndex(), 1)
        w.cards[1].editor.btns[0].click()
        w.cards[1].editor.rat.setPlainText("relief")
        w.save_now()
        # A line with another finished task still needs dialogue sentiment.
        w.P.set_annotation(2, {"pragmatic_intent": {"label": "Taarof", "rationale": "polite refusal"}})
        w.next_todo()
        self.assertEqual(w.cur, 1)
        self.assertIn("Complete", w.task_list.item(2).text())
        self.assertIn("Not started", w.task_list.item(1).text())
        # Respect the visible queue, including wraparound.
        w.f_q.setText("doubts")
        w.next_todo()
        self.assertEqual(w.cur, 4)

    def test_typing_does_not_activate_label_shortcuts(self):
        w = self.make_window()
        w.set_active(1)
        editor = w.cards[1].editor
        editor.rat.setFocus()
        self.qa.processEvents()
        QTest.keyClicks(editor.rat, "rn1 t panic")
        self.assertEqual(editor.rat.toPlainText(), "rn1 t panic")
        self.assertEqual(editor.get()["label"], [])
        self.assertEqual(w.active, 1)

    def test_template_form_roundtrip_multi_labels(self):
        w = self.make_window()
        dlg = APP.TemplateDialog(w)
        dlg.add_task()
        dlg.task_name.setText("Emotion")
        dlg.labels.setPlainText("Fear | Anticipated harm\nAnger\nRelief")
        dlg.multi.setChecked(True)
        dlg.required.setChecked(False)
        task_schema = dlg.schema()
        path = os.path.join(w.P.cfg["outdir"], "tasks.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(task_schema, f)
        p = core.Project({**w.P.cfg, "schema": path})
        w.set_project(p)
        w.task_list.setCurrentRow(4)
        ed = w.cards[4].editor
        ed.btns[0].click(); ed.btns[1].click()
        w.save_now()
        self.assertEqual(w.P.items[1]["tasks"]["task_5"]["label"], ["Fear", "Anger"])
        self.assertIn("Complete", w.task_list.item(4).text())
        dlg.deleteLater()

    def test_failed_save_keeps_current_line(self):
        w = self.make_window()
        w.set_active(1)
        w.cards[1].editor.btns[0].click()
        with patch.object(w.P, "set_annotation", side_effect=OSError("disk unavailable")):
            w.select_line(1)
            self.assertEqual(w.cur, 0)
            self.assertTrue(w.dirty)
            self.assertIn("Save failed", w.saved.text())

    def test_multiline_scopes_and_unicode_selection_persist_independently(self):
        from PySide6.QtGui import QTextCursor
        with tempfile.TemporaryDirectory() as tmp:
            srt = Path(tmp) / "multi.srt"
            srt.write_text("1\n00:00:01,000 --> 00:00:03,000\nسلام 😀 دنیا\nSecond line\n", encoding="utf-8")
            w = APP.MainWindow()
            cfg = {"subs": str(srt), "outdir": tmp}
            w.set_project(core.Project(cfg))
            self.assertEqual(w.scope_picker.count(), 3)
            task = "dialogue_sentiment"
            ed = w.cards[1].editor
            ed.btns[0].click()
            ed.rat.setPlainText("Whole")
            w.scope_picker.setCurrentIndex(2)
            ed.btns[1].click()
            ed.rat.setPlainText("Second")
            prefix = len("سلام 😀 ".encode("utf-16-le")) // 2
            cursor = w.curlabel.textCursor()
            cursor.setPosition(prefix)
            cursor.setPosition(prefix + 4, QTextCursor.MoveMode.KeepAnchor)
            w.curlabel.setTextCursor(cursor)
            self.assertIsNotNone(w.selected_offsets())
            w.select_text_scope()
            ed.btns[2].click()
            ed.rat.setPlainText("Selection")
            w.save_now()
            item = core.Project(cfg).items[1]
            self.assertEqual(item["tasks"][task]["rationale"], "Whole")
            self.assertEqual({p["text"]: p["annotations"][task]["rationale"] for p in item["parts"]},
                             {"سلام 😀 دنیا": "Whole", "Second line": "Second", "دنیا": "Selection"})
            w.close()

    def test_flag_dialog_number_search_and_next_pending_description(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QCheckBox, QDialog, QPlainTextEdit
        w = self.make_window()
        w.select_line(1)
        w.line_type.setCurrentIndex(1)
        def finish_flag():
            dialog = QApplication.activeModalWidget()
            dialog.findChild(QPlainTextEdit).setPlainText("Check timing")
            dialog.accept()
        QTimer.singleShot(0, finish_flag)
        w.flag_button.click()
        self.assertTrue(w.P.items[2]["review_flag"])
        self.assertEqual(core.Project(w.P.cfg).items[2]["review_comment"], "Check timing")
        w.f_q.setText("#۲")
        w.f_q.returnPressed.emit()
        self.assertEqual(w.cur, 1)
        self.assertEqual(sum(not row.isHidden() for row in w.rows), 1)
        w.f_q.clear()
        w.f_status.setCurrentIndex(w.f_status.findData("flagged"))
        w.select_line(0)
        w.next_todo()
        self.assertEqual(w.cur, 1)
        def clear_flag():
            dialog = QApplication.activeModalWidget()
            dialog.findChild(QCheckBox).setChecked(False)
            dialog.accept()
        QTimer.singleShot(0, clear_flag)
        w.flag_button.click()
        self.assertFalse(w.P.items[2].get("review_flag"))
        self.assertTrue(w.rows[1].isHidden())

    def test_compare_native_export_with_legacy_list_in_the_dialog(self):
        from comparison import ComparisonDialog, read_annotations
        w = self.make_window()
        root = Path(w.P.cfg["outdir"])
        w.P.set_annotation(1, {"dialogue_sentiment": {"label": "Negative", "rationale": "First"}})
        first, second = root / "a.json", root / "b.json"
        first.write_text(w.P.export("json")[0], encoding="utf-8")
        records = list(w.P.records())
        records[0]["annotations"] = {"dialogue_sentiment": {"label": "Positive", "rationale": "Second"}}
        records.append({"id": 2, "annotations": {"dialogue_sentiment": {"label": "Neutral"}}})
        second.write_text(json.dumps(records), encoding="utf-8")
        dialog = ComparisonDialog(w)
        dialog.files = [read_annotations(first), read_annotations(second)]
        dialog.refresh()
        self.assertEqual([row[1] for row in dialog.rows], ["Different", "Only in B"])
        self.assertIn("Negative", dialog.panels[0].toPlainText())
        self.assertIn("Positive", dialog.panels[1].toPlainText())
        self.assertEqual(dialog.tasks.count(), 4)
        with self.assertRaisesRegex(ValueError, "Dialogue Sentiment"):
            dialog.final_data()
        dialog.use_task[1].click()
        dialog.flag_buttons[0].setChecked(True)
        final = dialog.final_data()["records"]
        self.assertEqual(final[0]["annotations"]["dialogue_sentiment"]["label"], "Positive")
        self.assertTrue(final[0]["review_flag"])
        self.assertIn("A · Dialogue Sentiment", final[0]["review_comment"])
        dialog.lines.setCurrentRow(1)
        self.assertIn("No record", dialog.panels[0].toPlainText())
        dialog.only_flagged.setChecked(True)
        self.assertEqual([row[0] for row in dialog.rows], [1])
        dialog.close()

    def test_review_differences_ignore_descriptions_and_rationale(self):
        from comparison import ComparisonDialog
        dialog = ComparisonDialog(self.make_window())
        dialogue = {"id": 1, "line_type": "dialogue",
                    "annotations": {"dialogue_sentiment": {"label": ["Negative"], "rationale": "A"}}}
        same_class = {"id": 1, "review_flag": True, "review_comment": "Check wording",
                      "annotations": {"dialogue_sentiment": {"label": "Negative", "rationale": "B"}}}
        description = {"id": 2, "line_type": "description", "annotations": {}}
        different_class = {"id": 3, "annotations": {"dialogue_sentiment": {"label": "Positive"}}}
        dialog.files = [{1: dialogue, 2: description, 3: {**dialogue, "id": 3}},
                        {1: same_class, 2: {**dialogue, "id": 2}, 3: different_class}]
        dialog.refresh()
        self.assertEqual([(row[0], row[1]) for row in dialog.rows], [(3, "Different")])
        dialog.use_task[1].click()
        exported = dialog.final_data()["records"]
        self.assertEqual(exported[0]["annotations"]["dialogue_sentiment"]["rationale"], "A")
        self.assertTrue(exported[0]["review_flag"])
        self.assertEqual(exported[1]["line_type"], "dialogue")
        dialog.close()

    def test_final_review_combines_choices_and_reopens_as_native_project(self):
        from comparison import ComparisonDialog, read_annotations
        w = self.make_window()
        root = Path(w.P.cfg["outdir"])
        tasks = {"dialogue_sentiment": {"label": "Negative", "rationale": "A"},
                 "pragmatic_intent": {"label": "Taarof", "rationale": "A"}}
        w.P.set_annotation(1, tasks)
        first = root / "source-a.json"
        first.write_text(w.P.export("json")[0], encoding="utf-8")
        changed = {"dialogue_sentiment": {"label": "Positive", "rationale": "B"},
                   "pragmatic_intent": {"label": "Genuine/Direct", "rationale": "B"}}
        w.P.set_annotation(1, changed)
        second = root / "source-b.json"
        second.write_text(w.P.export("json")[0], encoding="utf-8")
        dialog = ComparisonDialog(w)
        dialog.files = [read_annotations(first, dialog.headers[0]), read_annotations(second, dialog.headers[1])]
        dialog.refresh()
        dialog.use_task[1].click()
        dialog.tasks.setCurrentIndex(dialog.task_ids.index("pragmatic_intent"))
        dialog.use_task[0].click()
        dialog.flag_buttons[1].setChecked(True)
        outdir = root / "final"
        outdir.mkdir()
        destination = outdir / Path(w.P.path).name
        with patch.object(APP.QFileDialog, "getSaveFileName", return_value=(str(destination), "")):
            dialog.export_button.click()
        final = core.Project({**w.P.cfg, "outdir": str(outdir)}).items[1]
        self.assertEqual(final["tasks"]["dialogue_sentiment"]["label"], ["Positive"])
        self.assertEqual(final["tasks"]["pragmatic_intent"]["label"], ["Taarof"])
        self.assertTrue(final["review_flag"])
        self.assertIn("B · Pragmatic Intent", final["review_comment"])
        dialog.close()

    def test_label_preview_includes_parts_and_keeps_classes_separate(self):
        w = self.make_window()
        text = w.P.lines[0]["t1"]
        task = "dialogue_sentiment"
        w.P.set_annotation(1, {task: {"label": "Positive", "rationale": "relief"}},
                           metadata={"review_flag": True, "parts": [
                               {"start_char": 0, "end_char": len(text),
                                "annotations": {task: {"label": "Negative", "rationale": "fear"}}}]})
        w.refresh_row(0)
        row = w.rows[0]
        self.assertIn("⚑", row.text(0))
        self.assertEqual(row.text(4), "—")
        self.assertEqual(row.text(5), "Negative / Positive")
        self.assertIn("fear", row.toolTip(5))
        self.assertIn("relief", row.toolTip(5))
        self.assertEqual(w.tree.headerItem().text(6), "Intent")

    def test_label_edit_reload(self):
        qa = QApplication.instance() or QApplication([])
        out = tempfile.mkdtemp()
        cfg = {"subs": os.path.join(SAMPLE, "demo.fa.srt"), "subs2": os.path.join(SAMPLE, "demo.en.srt"),
               "annotator": "t", "outdir": out}
        w = APP.MainWindow(); w.set_project(core.Project(cfg)); w.show()
        self.assertEqual(len(w.rows), 5)
        w.select_line(0)
        w.cards[1].editor.btns[1].click()                      # dialogue sentiment -> Negative
        w.cards[1].editor.rat.setPlainText("panic")
        w.cards[0].add_row(focus=False)                        # per-character row
        w.cards[0].rows[0].char.setText("Nader"); w.cards[0].rows[0].btns[1].click()
        w.cards[0].rows[0].rat.setPlainText("lies")
        w.select_line(2)                                       # flushes save of line 1
        data = json.load(open(w.P.path, encoding="utf-8"))
        t = data["items"]["1"]["tasks"]
        self.assertEqual(t["dialogue_sentiment"], {"label": ["Negative"], "rationale": "panic"})
        self.assertEqual(t["character_sentiment"][0]["character"], "Nader")
        self.assertEqual(w.rows[0].text(5), "Negative")
        # incomplete: label without rationale
        w.pick(0) if False else None
        w.set_active(2); w.pick(0)                             # pragmatic intent -> Taarof, no rationale
        w.select_line(0)
        self.assertIn("⚠", w.rows[2].text(6))
        # edit existing: reopen line 0, change label, clear rationale
        w.cards[1].editor.btns[1].click()                       # clear the previous choice in the multi-label task
        w.cards[1].editor.btns[2].click()
        w.select_line(1)
        self.assertEqual(w.P.items[1]["tasks"]["dialogue_sentiment"]["label"], ["Neutral"])
        # filters
        w.f_status.setCurrentIndex(3)
        self.assertEqual([not it.isHidden() for it in w.rows], [True, False, True, False, False])
        # reload from disk into a fresh window
        w2 = APP.MainWindow(); w2.set_project(core.Project(cfg)); w2.select_line(0)
        self.assertEqual(w2.cards[1].editor.get()["label"], ["Neutral"])
        self.assertEqual(w2.cards[0].rows[0].get()["character"], "Nader")

if __name__ == "__main__":
    unittest.main()
