import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

from generate_last_light import read_plan, write_scene


def prose(prefix, length):
    return " ".join(f"{prefix}{n}" for n in range(length)) + "."


class LastLightDraftTests(unittest.TestCase):
    def test_scene_recovers_short_beats_from_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "1-1.json"
            first = json.dumps({"narration": prose("opening", 620), "visual_query": "CTD cast",
                                "context_visual_queries": ["survey ship", "ocean surface"]})
            provider = MagicMock(side_effect=[first, RuntimeError("model unavailable")])
            with self.assertRaisesRegex(RuntimeError, "model unavailable"):
                write_scene(provider, "Use the episode brief.", path, description="scene 1")
            self.assertTrue(path.with_suffix(".partial.json").exists())
            resumed = MagicMock(side_effect=[prose("second", 500), prose("third", 460)])
            scene = write_scene(resumed, "Use the episode brief.", path, description="scene 1")
            self.assertEqual(len(scene["narration"].split()), 1580)
            self.assertEqual(scene["visual_query"], "CTD cast")
            self.assertEqual(resumed.call_count, 2)

    def test_plan_covers_all_twenty_two_source_linked_dates(self):
        episodes = read_plan()
        self.assertEqual([ep.number for ep in episodes], list(range(1, 23)))
        self.assertTrue(all(len(ep.chapters) == 6 and ep.sources and len(ep.archive_queries) >= 2 for ep in episodes))

    def test_short_but_complete_beats_accumulate_past_old_retry_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "2-2.json"
            opening = json.dumps({"narration": prose("opening", 120), "visual_query": "CTD cast",
                                  "context_visual_queries": ["survey ship", "ocean surface"]})
            provider = MagicMock(side_effect=[opening, *[prose(f"beat{index}-", 120) for index in range(1, 14)]])
            scene = write_scene(provider, "Use the episode brief.", path, description="scene 2")
            self.assertEqual(len(scene["narration"].split()), 1560)
            self.assertEqual(provider.call_count, 13)
