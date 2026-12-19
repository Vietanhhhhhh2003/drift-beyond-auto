"""Exercise queue selection, publishing orchestration and policy decisions."""

import argparse
import json
import os
import sys
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

from drift_beyond.application import daily, episode_pipeline as episode, long_pipeline as long
from drift_beyond.application import publishing_policy as policy, publishing_report as report
from drift_beyond.application import reconcile_upload, sleep_pipeline
from drift_beyond.application import youtube_smoke as smoke
from drift_beyond.infrastructure.publishing import PublishJournal
from drift_beyond.infrastructure.queue import load_published_titles, save_published_titles
from drift_beyond.infrastructure.youtube import UploadPending


def script(root, relative, title):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"title": title, "scenes": [{"narration": f"Exploring the subject of {title}."}]}))
    return path


class ProductionFlowTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.out = self.root / "output"
        self.queue = self.root / "queue"
        self.args = argparse.Namespace(queue=self.queue, out=self.out, privacy="private", count=2, publish_at=None,
                                       keep_files=False, dry_run=False, parts=6)

    def test_daily_archives_completed_queue_and_staggers_dates(self):
        first = script(self.root, "queue/a.json", "Corals")
        second = script(self.root, "queue/b.json", "Comets")
        self.args.publish_at = datetime(2026, 12, 20, tzinfo=UTC)
        self.out.mkdir()
        (self.out / "a.mp4").write_bytes(b"render")
        (self.out / "a-neighbor.mp4").write_bytes(b"other")
        with patch.object(daily, "publish_episode") as publish:
            daily.run_queue(self.root, self.args)
        self.assertEqual([call.args[0] for call in publish.call_args_list], [first, second])
        self.assertEqual([call.kwargs["scheduled"] for call in publish.call_args_list],
                         [self.args.publish_at, self.args.publish_at + timedelta(days=1)])
        self.assertEqual(load_published_titles(self.queue / "published_history.json"), {"corals", "comets"})
        self.assertTrue((self.queue / "done" / first.name).exists())
        self.assertFalse((self.out / "a.mp4").exists())
        self.assertTrue((self.out / "a-neighbor.mp4").exists())

    def test_daily_rejects_unsuitable_episode_before_publishing(self):
        script(self.root, "queue/a.json", "Corals")
        with patch.object(daily, "check_episode_uniqueness", return_value=["REPEATED_NARRATION vs b.json: details"]), \
             patch.object(daily, "publish_episode") as publish:
            with self.assertRaisesRegex(RuntimeError, "REPEATED_NARRATION"):
                daily.run_queue(self.root, self.args)
        publish.assert_not_called()

    def test_episode_keeps_schedule_and_privacy_and_connects_shorts(self):
        source = script(self.root, "queue/item.json", "Comet tails")
        day = datetime(2026, 12, 20, tzinfo=UTC)
        def receipt(journal, slot, options, render, youtube):
            journal.uploaded(slot, "id")
            return "id"

        with patch.object(episode, "get_youtube_service"), patch.object(episode, "publish_slot", side_effect=receipt) as send:
            episode.publish_episode(source, self.out, root=self.root, privacy="private", scheduled=day)
            episode.publish_episode(source, self.out, root=self.root, privacy="public", scheduled=None)
        self.assertEqual(send.call_count, 3)
        options = [call.args[2] for call in send.call_args_list]
        self.assertEqual([item.privacy for item in options], ["private"] * 3)
        self.assertEqual([datetime.fromisoformat(item.publish_at) for item in options],
                         [day, day + timedelta(hours=3), day + timedelta(hours=7)])
        self.assertEqual(options[1].related_url, "https://youtu.be/id")
        self.assertTrue(PublishJournal(source, self.root, kind="episode").data["completed"])

    def test_episode_render_only_never_calls_youtube(self):
        source = script(self.root, "queue/item.json", "Comet tails")
        with patch.object(episode, "get_youtube_service") as get, patch.object(episode, "build_episode") as build, \
             patch.object(episode, "generate_thumbnail") as thumbnail, patch.object(episode, "build_short") as short:
            episode.publish_episode(source, self.out, root=self.root, privacy="private", render_only=True, shorts=1)
        get.assert_not_called()
        build.assert_called_once_with(source, self.out, resume=True)
        thumbnail.assert_called_once()
        short.assert_called_once_with(source, self.out, part=1)

    def test_long_resumes_before_duplicate_filter(self):
        pending = script(self.root, "queue/long/a.json", "Corals")
        resumed = script(self.root, "queue/long/z.json", "Comets")
        PublishJournal(resumed, self.root).save()
        with patch.object(long, "publish_episode") as publish, patch.object(long, "check_episode_uniqueness") as check:
            long.run_queue(self.root, self.args)
        publish.assert_called_once_with(resumed, self.out, privacy="private", root=self.root, keep_files=False)
        check.assert_not_called()
        self.assertTrue(pending.exists())

    def test_companion_recipe_resumes_original_shorts_before_publishing_extras(self):
        source = script(self.root, "queue/long/item.json", "Comets")
        recipe = script(self.root, "companion_episodes/extra_item.json", "Comets")
        data = json.loads(recipe.read_text())
        data["short_clips"] = [{"title": "Clip", "hook": "Comets", "narration": "Companion narration."}] * 2
        recipe.write_text(json.dumps(data))
        original = PublishJournal(source, self.root)
        original.data["config"] = {"privacy": "unlisted"}
        original.uploaded("long", "original-video")

        def receipt(options, *, on_uploaded):
            video_id = options.video.stem
            on_uploaded(video_id)
            return video_id

        def render_clip(_episode, out, *, part):
            video = out / f"{_episode.stem}_short_{part:02d}.mp4"
            video.write_bytes(b"rendered clip")
            return video

        with patch.object(long, "get_youtube_service") as youtube, \
             patch.object(long, "build_long_from_episode") as render_long, \
             patch.object(long, "build_short", side_effect=render_clip), \
             patch.object(long, "find_uploaded_video", return_value=None), \
             patch.object(long, "upload_video", side_effect=receipt) as upload:
            long.publish_additional_shorts(recipe, self.out, self.root, dry_run=True)
            youtube.assert_not_called()
            self.assertTrue(source.exists())
            for _ in range(2):
                long.publish_additional_shorts(recipe, self.out, self.root, dry_run=False)
            render_long.assert_not_called()

        archived = source.parent / "done" / source.name
        self.assertTrue(PublishJournal(archived, self.root).data["completed"])
        options = [call.args[0] for call in upload.call_args_list]
        self.assertEqual([item.video.stem for item in options],
                         ["item_short_01", "item_short_02", "extra_item_short_01", "extra_item_short_02"])
        self.assertTrue(all(item.privacy == "unlisted" and item.related_url == "https://youtu.be/original-video"
                            for item in options))

    def test_december_campaign_selects_only_extended_episodes_with_four_shorts(self):
        legacy = script(self.root, "queue/long/a.json", "Corals")
        extended = script(self.root, "queue/long/b.json", "Comets")
        data = json.loads(extended.read_text())
        data["extended_runtime"] = True
        data["short_clips"] = [{"title": f"Clip {i}", "hook": "Comets", "narration": "Companion narration."}
                               for i in range(4)]
        extended.write_text(json.dumps(data))
        self.args.campaign_through = date(2026, 12, 31)
        with patch.object(long, "datetime") as clock, patch.object(long, "publish_episode") as publish:
            clock.now.return_value = datetime(2026, 12, 31, 23, 59)
            long.run_queue(self.root, self.args)
            self.assertEqual(publish.call_args.args[0], extended)
            clock.now.return_value = datetime(2027, 1, 1)
            long.run_queue(self.root, self.args)
            self.assertEqual(publish.call_args.args[0], legacy)

    def test_long_skips_empty_queue_and_dry_run_does_not_generate(self):
        with patch.object(long, "generate_long_episode") as generate:
            with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
                long.run_queue(self.root, self.args)
            self.args.dry_run = True
            with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
                long.run_queue(self.root, self.args)
        generate.assert_not_called()
        self.assertFalse(self.queue.exists())

    def test_long_cli_preview_never_moves_duplicate_or_publishes(self):
        duplicate = script(self.root, "queue/long/a.json", "Corals")
        candidate = script(self.root, "queue/long/b.json", "Comets")
        save_published_titles(self.queue / "published_history.json", {"corals"})
        with patch.object(long, "PROJECT_ROOT", self.root), \
             patch.object(long, "publish_episode") as publish, \
             patch.object(sys, "argv", ["run_long_pipeline.py", "--dry-run"]):
            long.main()
        publish.assert_not_called()
        self.assertTrue(duplicate.exists() and candidate.exists())
        self.assertFalse((self.queue / "long" / "done").exists())

    def test_long_cli_rejects_multiple_in_flight_checkpoints(self):
        for name in ("a", "b"):
            source = script(self.root, f"queue/long/{name}.json", name)
            PublishJournal(source, self.root).save()
        with patch.object(long, "PROJECT_ROOT", self.root), \
             patch.object(sys, "argv", ["run_long_pipeline.py"]):
            with self.assertRaisesRegex(RuntimeError, "Multiple unfinished"):
                long.main()

    def test_episode_cli_preview_and_render_only_skip_upload(self):
        source = script(self.root, "queue/item.json", "Comets")
        for extra in (["--dry-run"], ["--skip-upload", "--skip-short"]):
            with self.subTest(extra=extra), patch.object(episode, "PROJECT_ROOT", self.root), \
                 patch.object(episode, "publish_episode") as publish, \
                 patch.object(sys, "argv", ["run_pipeline.py", "--episode", str(source), *extra]):
                episode.main()
                if "--dry-run" in extra:
                    publish.assert_not_called()
                else:
                    self.assertEqual(publish.call_args.kwargs["shorts"], 0)
                    self.assertTrue(publish.call_args.kwargs["render_only"])
        self.assertFalse((self.root / ".runtime").exists())

    def test_weekly_cli_dry_run_and_archive_recovery_with_known_receipt(self):
        source = script(self.root, "queue/sleep/item.json", "Comets")
        with patch.object(sleep_pipeline, "PROJECT_ROOT", self.root), \
             patch.object(sys, "argv", ["sleep_pipeline.py", "--source", str(source), "--dry-run"]):
            sleep_pipeline.main()
        self.assertFalse((self.root / ".runtime").exists())
        journal = PublishJournal(source, self.root, kind="sleep", slots=("long",))
        journal.uploaded("long", "kept")
        with patch.object(sleep_pipeline, "get_youtube_service") as youtube:
            sleep_pipeline.publish_sleep(source, self.out / "item.mp4", "private", self.root)
        youtube.assert_not_called()
        self.assertFalse(source.exists())

    def test_operator_records_verified_receipt_without_resetting_other_slots(self):
        source = script(self.root, "queue/long/item.json", "Comets")
        journal = PublishJournal(source, self.root)
        journal.begin_upload("short_2")
        with patch.object(reconcile_upload, "get_youtube_service"), \
             patch.object(reconcile_upload, "find_uploaded_video", return_value="verified"):
            self.assertEqual(reconcile_upload.reconcile(self.root, journal.path, "short_2"), "verified")
            with self.assertRaisesRegex(ValueError, "no uncertain upload"):
                reconcile_upload.reconcile(self.root, journal.path, "short_2")
            with self.assertRaisesRegex(ValueError, "under queue/publishing"):
                reconcile_upload.reconcile(self.root, source, "long")
        self.assertEqual(PublishJournal(source, self.root).video_id("short_2"), "verified")

    def test_report_emits_stored_slots_and_writes_summary(self):
        source = script(self.root, "queue/long/item.json", "Comets")
        journal = PublishJournal(source, self.root)
        journal.uploaded("long", "abc")
        summary = self.root / "summary.md"
        with patch.object(report, "PROJECT_ROOT", self.root), patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}):
            report.main()
        text = summary.read_text(encoding="utf-8")
        self.assertIn("https://youtu.be/abc", text)
        self.assertIn("not started", text)

    def test_schedule_parser_requires_timezone_and_normalizes_offset(self):
        self.assertEqual(episode.parse_schedule("2026-12-20T07:00:00+07:00"), datetime(2026, 12, 20, tzinfo=UTC))
        with self.assertRaises(argparse.ArgumentTypeError):
            episode.parse_schedule("2026-12-20T07:00:00")
        with self.assertRaises(argparse.ArgumentTypeError):
            episode.parse_schedule("tomorrow")


class PublishingPolicyTests(unittest.TestCase):
    now = datetime(2026, 12, 18, 8, tzinfo=UTC)

    @staticmethod
    def youtube(videos):
        youtube = MagicMock()
        youtube.channels.return_value.list.return_value.execute.return_value = {
            "items": [{"contentDetails": {"relatedPlaylists": {"uploads": "uploads"}}}]
        }
        youtube.playlistItems.return_value.list.return_value.execute.return_value = {
            "items": [{"contentDetails": {"videoId": "item"}}]
        }
        youtube.videos.return_value.list.return_value.execute.return_value = {"items": videos}
        return youtube

    def test_private_test_upload_does_not_consume_daily_slot(self):
        youtube = self.youtube([{"id": "item", "status": {"privacyStatus": "private"},
                                "snippet": {"publishedAt": self.now.isoformat()},
                                "contentDetails": {"duration": "PT1H"}}])
        self.assertFalse(policy.published_today(youtube, self.now))

    def test_scheduled_long_video_consumes_slot_and_short_does_not(self):
        item = {"id": "item", "status": {"privacyStatus": "private", "publishAt": self.now.isoformat()},
                "contentDetails": {"duration": "PT2M59S"}}
        youtube = self.youtube([item])
        self.assertFalse(policy.published_today(youtube, self.now))
        item["contentDetails"]["duration"] = "PT3M"
        self.assertTrue(policy.published_today(youtube, self.now))

    def test_incomplete_inventory_and_invalid_video_duration_fail_closed(self):
        with self.assertRaisesRegex(RuntimeError, "Cannot verify"):
            policy.published_today(self.youtube([]), self.now)
        item = {"id": "item", "status": {"privacyStatus": "public"},
                "snippet": {"publishedAt": self.now.isoformat()}, "contentDetails": {"duration": "unknown"}}
        with self.assertRaisesRegex(RuntimeError, "duration"):
            policy.published_today(self.youtube([item]), self.now)

    def test_deleted_playlist_tombstone_does_not_block_policy_or_recovery(self):
        from drift_beyond.infrastructure.youtube import find_uploaded_video

        item = {"id": "item", "status": {"privacyStatus": "private", "uploadStatus": "processed"},
                "snippet": {"publishedAt": self.now.isoformat(), "tags": ["marker"]}}
        youtube = self.youtube([item])
        entries = [
            {"contentDetails": {"videoId": "removed"}, "snippet": {"title": "Deleted video"},
             "status": {"privacyStatus": "privacyStatusUnspecified"}},
            {"contentDetails": {"videoId": "item"}},
        ]
        youtube.playlistItems.return_value.list.return_value.execute.return_value = {"items": entries}
        self.assertFalse(policy.published_today(youtube, self.now))
        self.assertEqual(find_uploaded_video(youtube, "marker"), "item")
        self.assertTrue(all(call.kwargs["id"] == "item" for call in youtube.videos.return_value.list.call_args_list))

    def test_rest_day_skips_api_and_force_runs_duplicate_protection(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(policy, "published_today", return_value=False) as check:
            saturday = datetime(2026, 12, 19, 8, tzinfo=UTC)
            self.assertFalse(policy.should_produce(Path(folder), MagicMock(), saturday))
            check.assert_not_called()
            self.assertTrue(policy.should_produce(Path(folder), MagicMock(), saturday, force=True))
            check.assert_called_once()


class SmokeSafetyTests(unittest.TestCase):
    def test_verify_mode_does_not_upload_and_requires_same_video_id(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(smoke, "get_youtube_service"), \
             patch.object(smoke, "poll_marker", return_value="found"), patch.object(smoke, "verify_private") as verify, \
             patch.object(smoke, "upload_video") as upload:
            with self.assertRaisesRegex(RuntimeError, "different video"):
                smoke.smoke_test(Path(folder), "case", create=False, timeout=1, expected_id="different")
            self.assertEqual(smoke.smoke_test(Path(folder), "case", create=False, timeout=1, expected_id="found"), "found")
            verify.assert_called_once()
            upload.assert_not_called()

    def test_poll_tolerates_known_processing_and_rejects_unprocessed_status(self):
        with patch.object(smoke, "find_uploaded_video", side_effect=[UploadPending, "found"]), \
             patch.object(smoke.time, "sleep"):
            self.assertEqual(smoke.poll_marker(MagicMock(), "marker", 1), "found")
        youtube = PublishingPolicyTests.youtube([{"id": "item",
                                                  "status": {"privacyStatus": "public", "uploadStatus": "processed"}}])
        with self.assertRaisesRegex(RuntimeError, "processed, private"):
            smoke.verify_private(youtube, "item")
