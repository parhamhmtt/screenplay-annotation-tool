import tempfile
import unittest
from pathlib import Path

import core


class LineCopyTest(unittest.TestCase):
    def test_copy_once(self):
        with tempfile.TemporaryDirectory() as folder:
            subs = Path(folder, "sample.srt")
            subs.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\nBye\n", encoding="utf-8")
            cfg = dict(subs=str(subs), outdir=folder)
            project = core.Project(cfg)
            first, second = core.dialogue_parts(project.lines[0]["t1"])
            tasks = {"character_sentiment": [{"character": "A", "is_speaker": True,
                                              "label": ["Positive"], "rationale": "test"}]}
            self.assertFalse(project.initialize_lines(1, first))
            project.set_annotation(1, tasks)
            self.assertFalse(project.initialize_lines(1, (0, 2)))
            self.assertTrue(project.initialize_lines(1, second))
            item = project.items[1]
            a, b = item["parts"]
            self.assertEqual(a["annotations"], tasks)
            self.assertEqual(b["annotations"], tasks)
            a["annotations"]["character_sentiment"][0]["label"].clear()
            self.assertEqual(b["annotations"], tasks)
            self.assertEqual(item["tasks"], tasks)
            metadata = core.annotation_metadata(item)
            metadata["parts"] = [b]
            project.set_annotation(1, tasks, metadata=metadata)
            reopened = core.Project(cfg)
            self.assertFalse(reopened.initialize_lines(1, first))
            self.assertEqual(reopened.items[1]["parts"], [b])
