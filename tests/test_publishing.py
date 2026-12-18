"""Fault injection at upload boundaries; no network or real rendering."""
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from drift_beyond.application import long_pipeline as pipeline
from drift_beyond.application.publishing_policy import should_produce, published_today
from drift_beyond.infrastructure.publishing import PublishJournal, archive_episode, unfinished_episodes, publisher_lock
from drift_beyond.infrastructure.queue import load_published_titles
from drift_beyond.infrastructure.youtube import UploadOptions, upload_video, find_uploaded_video, get_youtube_service


class RenderVersionTests(unittest.TestCase):
    def test_upload_fixes_keep_renders_but_visual_rules_invalidate_them(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('rendering/sleep.py', 'domain/media_selection.py', 'infrastructure/media.py',
                         'infrastructure/youtube.py'):
                path = root / 'drift_beyond' / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('original')
            original = pipeline.render_version(root)
            (root / 'drift_beyond/infrastructure/youtube.py').write_text('upload fix')
            self.assertEqual(pipeline.render_version(root), original)
            (root / 'drift_beyond/domain/media_selection.py').write_text('new visual policy')
            self.assertNotEqual(pipeline.render_version(root), original)


class PublishingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.episode = self.root / "queue/long/episode.json"
        self.episode.parent.mkdir(parents=True)
        self.episode.write_text(json.dumps({"title": "Ocean rivers", "scenes": [{"narration": "New science."}]}))
        self.out = self.root / "output"
        self.out.mkdir()
        self.options = UploadOptions(video=self.out / "episode.mp4")
        self.render_calls = []
        self.upload_calls = []
        self.patchers = [
            patch.dict(os.environ, {"PUBLISH_CHECKPOINT_GIT": "false"}),
            patch.object(pipeline, "render_version", return_value="test-renderer"),
            patch.object(pipeline, "find_uploaded_video", return_value=None),
            patch.object(pipeline, "get_youtube_service", return_value=MagicMock()),
            patch.object(pipeline, "build_long_from_episode", side_effect=self.render_long),
            patch.object(pipeline, "build_short", side_effect=self.render_short),
        ]
        for patcher in self.patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def render_long(self, episode, output, **kwargs):
        self.render_calls.append("long")
        output.write_bytes(b"long video")
        return output

    def render_short(self, episode, output, *, part):
        self.render_calls.append(f"short_{part}")
        path = output / f"{episode.stem}_short_{part:02d}.mp4"
        path.write_bytes(f"short {part}".encode())
        return path

    def upload(self, options, *, on_uploaded):
        self.upload_calls.append(options.video.name)
        video_id = options.video.stem
        on_uploaded(video_id)
        return video_id

    def run_episode(self):
        pipeline.publish_episode(self.episode, self.out, privacy="public", root=self.root, keep_files=True)

    def test_retry_only_uploads_missing_short_and_archives_after_all_three(self):
        def fail_second_short(options, *, on_uploaded):
            if options.video.name.endswith("short_02.mp4"):
                raise ConnectionError("response lost")
            return self.upload(options, on_uploaded=on_uploaded)

        with patch.object(pipeline, "upload_video", side_effect=fail_second_short):
            with self.assertRaises(ConnectionError):
                self.run_episode()
        self.assertTrue(self.episode.exists())
        self.assertEqual(len(unfinished_episodes(self.root)), 1)
        self.assertEqual(self.upload_calls, ["episode.mp4", "episode_short_01.mp4"])
        # The lost response is reconciled with YouTube before any attempt to insert.
        with patch.object(pipeline, "find_uploaded_video", return_value="recovered-short-2"), \
             patch.object(pipeline, "upload_video") as upload:
            self.run_episode()
        upload.assert_not_called()
        self.assertEqual(self.render_calls, ["long", "short_1", "short_2"])
        self.assertFalse(self.episode.exists())
        archived = self.root / "queue/long/done/episode.json"
        self.assertTrue(archived.exists())
        self.assertEqual(unfinished_episodes(self.root), [])
        journal = PublishJournal(archived, self.root)
        self.assertEqual(journal.video_id("short_2"), "recovered-short-2")
        self.assertEqual(load_published_titles(self.root / "queue/published_history.json"), {"ocean rivers"})

    def test_metadata_failure_after_receipt_does_not_reupload_long(self):
        def fail_after_receipt(options, *, on_uploaded):
            self.upload(options, on_uploaded=on_uploaded)
            raise RuntimeError("metadata failed")

        with patch.object(pipeline, "upload_video", side_effect=fail_after_receipt):
            with self.assertRaisesRegex(RuntimeError, "metadata failed"):
                self.run_episode()
        with patch.object(pipeline, "upload_video", side_effect=self.upload):
            self.run_episode()
        self.assertEqual(self.upload_calls, ["episode.mp4", "episode_short_01.mp4", "episode_short_02.mp4"])
        self.assertEqual(self.render_calls.count("long"), 1)

    def test_unknown_upload_outcome_blocks_render_and_insert(self):
        journal = PublishJournal(self.episode, self.root)
        journal.data["slots"]["long"]["phase"] = "uploading"
        journal.save()
        with patch.object(pipeline, "upload_video") as upload:
            with self.assertRaisesRegex(RuntimeError, "uncertain"):
                self.run_episode()
        upload.assert_not_called()
        self.assertEqual(self.render_calls, [])

    def test_remote_checkpoint_failure_prevents_insert(self):
        journal = PublishJournal(self.episode, self.root)
        def fail_intent(path, root):
            if journal.data["slots"]["long"].get("phase") == "uploading":
                raise RuntimeError("git push failed")
        with patch("drift_beyond.infrastructure.publishing.persist_checkpoint", side_effect=fail_intent), \
             patch.object(pipeline, "upload_video") as upload:
            with self.assertRaisesRegex(RuntimeError, "git push failed"):
                pipeline.publish_slot(journal, "long", self.options,
                                      lambda: self.render_long(self.episode, self.options.video), MagicMock())
        upload.assert_not_called()

    def test_restored_render_is_verified_and_reused(self):
        journal = PublishJournal(self.episode, self.root)
        def fail_before_intent(path, root):
            if journal.data["slots"]["long"].get("phase") == "rendered":
                raise RuntimeError("render checkpoint push failed")
        with patch("drift_beyond.infrastructure.publishing.persist_checkpoint", side_effect=fail_before_intent):
            with self.assertRaises(RuntimeError):
                pipeline.publish_slot(journal, "long", self.options,
                                      lambda: self.render_long(self.episode, self.options.video), MagicMock())
        restored = PublishJournal(self.episode, self.root)
        with patch.object(pipeline, "upload_video", side_effect=self.upload):
            result = pipeline.publish_slot(restored, "long", self.options, MagicMock(side_effect=AssertionError("render repeated")), MagicMock())
        self.assertEqual(result, "episode")

    def test_modified_artifact_is_rendered_again(self):
        journal = PublishJournal(self.episode, self.root)
        self.options.video.write_bytes(b"incomplete")
        journal.data["slots"]["long"].update(phase="rendered", render_version="test-renderer",
                                            rendered_files={"episode.mp4": "different-hash"})
        with patch.object(pipeline, "upload_video", side_effect=self.upload):
            pipeline.publish_slot(journal, "long", self.options,
                                  lambda: self.render_long(self.episode, self.options.video), MagicMock())
        self.assertEqual(self.render_calls, ["long"])

    def test_script_changes_and_corrupt_journals_stop_publishing(self):
        journal = PublishJournal(self.episode, self.root)
        journal.save()
        self.episode.write_text(json.dumps({"title": "Changed"}))
        with self.assertRaisesRegex(RuntimeError, "script changed"):
            PublishJournal(self.episode, self.root)
        journal.state.write(journal.path, {"version": 1})
        with self.assertRaisesRegex(RuntimeError, "Invalid publishing journal"):
            unfinished_episodes(self.root)

    def test_corrupt_history_is_not_silently_treated_as_empty(self):
        history = self.root / "history.json"
        history.write_text("{broken")
        with self.assertRaises(ValueError):
            load_published_titles(history)

    def test_publisher_lock_rejects_concurrent_local_run(self):
        with publisher_lock(self.root):
            with self.assertRaisesRegex(RuntimeError, "already running"):
                with publisher_lock(self.root):
                    self.fail("second publisher acquired lock")
        with publisher_lock(self.root):
            pass


class PolicyTests(unittest.TestCase):
    def test_api_failure_stops_even_with_force(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch("drift_beyond.application.publishing_policy.published_today", side_effect=ConnectionError("API down")):
            with self.assertRaises(ConnectionError):
                should_produce(Path(folder), MagicMock(), datetime(2026, 12, 16, tzinfo=timezone.utc), force=True)

    def test_force_retains_daily_duplicate_protection(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch("drift_beyond.application.publishing_policy.published_today", return_value=True):
            self.assertFalse(should_produce(Path(folder), MagicMock(), datetime(2026, 12, 16, tzinfo=timezone.utc), force=True))

    def test_unfinished_episode_resumes_on_rest_day(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            episode = root / "queue/long/episode.json"
            episode.parent.mkdir(parents=True)
            episode.write_text("{}")
            with patch.dict(os.environ, {"PUBLISH_CHECKPOINT_GIT": "false"}):
                PublishJournal(episode, root).save()
            self.assertTrue(should_produce(root, MagicMock(), datetime(2026, 12, 16, tzinfo=timezone.utc)))

    def test_duplicate_scan_paginates_and_uses_vietnam_date(self):
        youtube = MagicMock()
        youtube.channels.return_value.list.return_value.execute.return_value = {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "uploads"}}}]}
        youtube.playlistItems.return_value.list.return_value.execute.side_effect = [
            {"items": [], "nextPageToken": "next"}, {"items": [{"contentDetails": {"videoId": "long"}}]}]
        youtube.videos.return_value.list.return_value.execute.return_value = {"items": [{"id": "long", "snippet": {"publishedAt": "2026-12-15T18:00:00Z"}, "contentDetails": {"duration": "PT1H"}, "status": {"privacyStatus": "public"}}]}
        self.assertTrue(published_today(youtube, datetime(2026, 12, 16, 3, tzinfo=timezone.utc)))
        self.assertEqual(youtube.playlistItems.return_value.list.call_count, 2)


class UploaderTests(unittest.TestCase):
    def test_authenticated_transport_returns_308_upload_progress_without_redirect(self):
        import httplib2
        with tempfile.TemporaryDirectory() as folder:
            token = Path(folder) / "token.json"
            token.write_text("{}")
            credentials = MagicMock(valid=True)
            with patch("drift_beyond.infrastructure.youtube.Credentials.from_authorized_user_file", return_value=credentials), \
                 patch("drift_beyond.infrastructure.youtube.build") as build:
                get_youtube_service(Path(folder) / "secrets.json", token)
            http = build.call_args.kwargs["http"].http
            self.assertEqual(http.timeout, 120)
            # Exercise httplib2's redirect handling using a real 308 response
            # and a fake connection; no Location header is part of this protocol.
            response = httplib2.Response({"status": "308", "range": "bytes=0-8388607"})
            with patch.object(http, "_conn_request", return_value=(response, b"")):
                actual, _ = http._request(MagicMock(), "example.invalid",
                    "https://example.invalid/upload", "/upload", "PUT", b"chunk", {}, 5, None)
            self.assertEqual(actual.status, 308)
            self.assertIn(301, http.redirect_codes)

    def test_reconciliation_accepts_only_processed_uploads(self):
        youtube = MagicMock()
        youtube.channels.return_value.list.return_value.execute.return_value = {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "uploads"}}}]}
        youtube.playlistItems.return_value.list.return_value.execute.return_value = {"items": [{"contentDetails": {"videoId": "one"}}]}
        for status in ("uploaded", "failed", "rejected", "deleted", None, "processed"):
            with self.subTest(status=status):
                video = {"id": "one", "snippet": {"tags": ["marker"]}, "status": {"uploadStatus": status}}
                youtube.videos.return_value.list.return_value.execute.return_value = {"items": [video]}
                if status == "processed":
                    self.assertEqual(find_uploaded_video(youtube, "marker"), "one")
                else:
                    with self.assertRaisesRegex(RuntimeError, "not processed"):
                        find_uploaded_video(youtube, "marker")

    def test_receipt_is_written_before_optional_caption_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            video = Path(folder) / "video.mp4"
            video.write_bytes(b"video")
            video.with_suffix(".srt").write_text("caption")
            youtube = MagicMock()
            youtube.videos.return_value.insert.return_value.next_chunk.return_value = (None, {"id": "uploaded"})
            events = []
            def fail_captions(**kwargs):
                self.assertEqual(events, ["uploaded"])
                raise RuntimeError("caption API down")
            youtube.captions.return_value.insert.side_effect = fail_captions
            with patch("drift_beyond.infrastructure.youtube.get_youtube_service", return_value=youtube), \
                 patch("drift_beyond.infrastructure.youtube.MediaFileUpload"):
                result = upload_video(UploadOptions(video=video, marker="stable-marker"), on_uploaded=events.append)
            self.assertEqual(result, "uploaded")
            body = youtube.videos.return_value.insert.call_args.kwargs["body"]
            self.assertIn("stable-marker", body["snippet"]["tags"])

    def test_ambiguous_marker_match_is_rejected(self):
        youtube = MagicMock()
        youtube.channels.return_value.list.return_value.execute.return_value = {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "uploads"}}}]}
        youtube.playlistItems.return_value.list.return_value.execute.return_value = {"items": [{"contentDetails": {"videoId": "one"}}]}
        youtube.videos.return_value.list.return_value.execute.return_value = {"items": [{"id": name, "snippet": {"tags": ["marker"]}} for name in ("one", "two")]}
        with self.assertRaisesRegex(RuntimeError, "Multiple"):
            find_uploaded_video(youtube, "marker")


class GitCheckpointTests(unittest.TestCase):
    def test_checkpoint_reaches_remote_without_committing_other_local_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            remote = root / "remote.git"
            repo = root / "publisher"
            def git(*args, cwd=root):
                return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout
            git("init", "--bare", "--initial-branch=main", str(remote))
            git("clone", str(remote), str(repo))
            git("config", "user.name", "Test", cwd=repo)
            git("config", "user.email", "test@example.invalid", cwd=repo)
            episode = repo / "queue/long/episode.json"
            episode.parent.mkdir(parents=True)
            episode.write_text("{}")
            (repo / "other.txt").write_text("original")
            git("add", ".", cwd=repo)
            git("commit", "-m", "initial", cwd=repo)
            git("push", "origin", "main", cwd=repo)
            (repo / "other.txt").write_text("unrelated local edit")
            journal = PublishJournal(episode, repo)
            journal.data["slots"]["long"]["phase"] = "uploading"
            with patch.dict(os.environ, {"PUBLISH_CHECKPOINT_GIT": "true"}):
                journal.save()
            saved = json.loads(git("show", "main:queue/publishing/episode.json", cwd=remote))
            self.assertEqual(saved["slots"]["long"]["phase"], "uploading")
            self.assertEqual(git("show", "main:other.txt", cwd=remote), "original")
            self.assertEqual((repo / "other.txt").read_text(), "unrelated local edit")
            archived = episode.parent / "done" / episode.name
            with patch.dict(os.environ, {"PUBLISH_CHECKPOINT_GIT": "true"}):
                for slot in journal.data["slots"]:
                    journal.data["slots"][slot].update(phase="uploaded", video_id=slot)
                archive_episode(episode, archived)
                journal.data["completed"] = True
                journal.save(extra_paths=(episode, archived))
            fresh = root / "fresh-runner"
            git("clone", str(remote), str(fresh))
            self.assertFalse((fresh / "queue/long/episode.json").exists())
            restored = PublishJournal(fresh / "queue/long/done/episode.json", fresh)
            self.assertTrue(restored.data["completed"])
            self.assertEqual(restored.video_id("long"), "long")


if __name__ == "__main__":
    unittest.main()
