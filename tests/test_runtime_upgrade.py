"""Regression tests for dry runs, legacy state and interrupted weekly uploads."""

import argparse
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from drift_beyond.application import daily, reconcile_upload, sleep_pipeline
from drift_beyond.domain.schemas import load_episode
from drift_beyond.infrastructure import resumable_upload
from drift_beyond.infrastructure.publishing import PublishJournal
from drift_beyond.infrastructure.runtime_state import RuntimeState, merge_string_set
from drift_beyond.infrastructure.telemetry import metrics_lines
from drift_beyond.rendering import shorts


def write_script(path: Path, title: str = "Ocean currents") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"title": title, "scenes": [{"narration": "A science documentary."}]}), encoding="utf-8")


class RuntimeUpgradeTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.queue = self.root / "queue"

    def test_dry_run_leaves_duplicates_and_directories_untouched(self) -> None:
        duplicate = self.queue / "episode.json"
        write_script(duplicate)
        (self.queue / "published_history.json").write_text('["ocean currents"]', encoding="utf-8")
        before = {path: path.read_bytes() for path in self.queue.iterdir()}
        args = argparse.Namespace(queue=self.queue, out=self.root / "output", count=1, privacy="private",
                                  publish_at=None, dry_run=True, keep_files=False)
        with patch.object(daily, "publish_episode") as publish:
            daily.run_queue(self.root, args)
        publish.assert_not_called()
        self.assertEqual(before, {path: path.read_bytes() for path in self.queue.iterdir()})
        self.assertFalse((self.root / ".runtime").exists())
        self.assertFalse(args.out.exists())

    def test_legacy_read_is_read_only_and_write_migrates_with_union(self) -> None:
        path = self.queue / "published_history.json"
        path.parent.mkdir()
        path.write_text('["before"]', encoding="utf-8")
        state = RuntimeState(self.root)
        self.assertEqual(state.read(path), ["before"])
        self.assertFalse(state.database.exists())
        merge_string_set(path, self.root, {"first"})
        merge_string_set(path, self.root, {"second"})
        self.assertEqual(state.read(path), ["before", "first", "second"])
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), ["before"])

    def test_episode_schema_rejects_invalid_boolean_and_context(self) -> None:
        script = self.queue / "episode.json"
        write_script(script)
        data = load_episode(script)
        data["burn_subtitles"] = "false"
        data["scenes"][0]["context_visual_queries"] = [" "]
        script.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "context_visual_queries"):
            load_episode(script)

    def test_weekly_recovers_lost_receipt_then_archives_once(self) -> None:
        script = self.queue / "sleep" / "episode.json"
        write_script(script)
        out = self.root / "output" / "episode.mp4"
        def render(*args, **kwargs):
            out.parent.mkdir()
            out.write_bytes(b"finished video")
            return out

        def publish(journal, slot, options, render_video, youtube):
            return resumable_upload.publish_slot(journal, slot, options, render_video, youtube,
                                                  lookup=lookup, uploader=upload)

        lookup = MagicMock(return_value=None)
        upload = MagicMock(side_effect=ConnectionError("receipt lost"))
        with patch.object(sleep_pipeline, "get_youtube_service"),              patch.object(sleep_pipeline, "build_sleep_3h", side_effect=render) as renderer,              patch.object(sleep_pipeline, "publish_slot", side_effect=publish):
            with self.assertRaises(ConnectionError):
                sleep_pipeline.publish_sleep(script, out, "private", self.root)
            self.assertTrue(script.exists())
            with self.assertRaisesRegex(RuntimeError, "uncertain"):
                sleep_pipeline.publish_sleep(script, out, "private", self.root)
            lookup.return_value = "recovered"
            sleep_pipeline.publish_sleep(script, out, "private", self.root)
            sleep_pipeline.publish_sleep(script, out, "private", self.root)
        upload.assert_called_once()
        renderer.assert_called_once()
        self.assertFalse(script.exists())
        self.assertTrue((self.queue / "sleep" / "done" / script.name).is_file())
        summary = "\n".join(metrics_lines(self.root))
        self.assertIn("1/3 (33%)", summary)
        self.assertIn("1/2 (50%)", summary)

    def test_short_retries_only_the_unfinished_clip(self) -> None:
        script = self.queue / "episode.json"
        write_script(script)
        episode = load_episode(script)
        episode["mascot"] = False
        episode["scenes"].append({"narration": "A second scene."})
        script.write_text(json.dumps(episode), encoding="utf-8")
        out = self.root / "output"
        renders = []
        failed = False

        async def synthesize(text, voice, rate, mp3, srt):
            mp3.write_bytes(b"narration")
            srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nText\n", encoding="utf-8")

        def render(**options):
            nonlocal failed
            target = options["out_mp4"]
            renders.append(target.name)
            target.write_bytes(b"clip")
            if target.name == "s_02.tmp.mp4" and not failed:
                failed = True
                raise RuntimeError("interrupted clip")

        with patch.object(shorts, "synthesize_tts", side_effect=synthesize) as tts, \
             patch.object(shorts, "get_media_duration", return_value=2.0), \
             patch.object(shorts, "create_short_hook_overlay"), \
             patch.object(shorts, "render_short_scene", side_effect=render), \
             patch.object(shorts, "fetch_nasa_media", return_value=(self.root / "shot.mp4", "video")) as fetch, \
             patch.object(shorts, "generate_space_ambient"), patch.object(shorts, "run_cmd"):
            with self.assertRaisesRegex(RuntimeError, "interrupted clip"):
                shorts.build_short(script, out)
            shorts.build_short(script, out)
        self.assertEqual(renders, ["s_01.tmp.mp4", "s_02.tmp.mp4", "s_02.tmp.mp4"])
        self.assertEqual(tts.call_count, 2)
        self.assertEqual(fetch.call_count, 3)

    def test_reset_requires_verified_absence_and_keeps_other_slots(self) -> None:
        script = self.queue / "long" / "episode.json"
        write_script(script)
        journal = PublishJournal(script, self.root)
        journal.data["slots"]["long"].update(phase="uploaded", video_id="keep-me")
        journal.data["slots"]["short_1"]["phase"] = "uploading"
        journal.save()
        with patch.object(reconcile_upload, "get_youtube_service"),              patch.object(reconcile_upload, "find_uploaded_video", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "uncertain"):
                reconcile_upload.reconcile(self.root, journal.path, "short_1")
            reconcile_upload.reconcile(self.root, journal.path, "short_1", confirmed_absent=True)
        restored = PublishJournal(script, self.root)
        self.assertEqual(restored.video_id("long"), "keep-me")
        self.assertEqual(restored.data["slots"]["short_1"]["phase"], "rendered")
