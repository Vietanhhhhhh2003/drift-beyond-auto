"""Check SQLite conflicts, cross-runner recovery and operational monitoring."""

import json
import os
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

from drift_beyond.application import publishing_monitor as monitor
from drift_beyond.infrastructure.publishing import PublishJournal
from drift_beyond.infrastructure.resumable_upload import publish_slot
from drift_beyond.infrastructure.youtube import UploadOptions


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_stale_sqlite_writer_cannot_overwrite_a_newer_receipt(self):
        episode = self.root / "script.json"
        episode.write_text("{}")
        first = PublishJournal(episode, self.root)
        stale = PublishJournal(episode, self.root)
        first.begin_upload("long")
        first.uploaded("long", "kept-receipt")
        with self.assertRaisesRegex(RuntimeError, "changed concurrently"):
            stale.begin_upload("long")
        self.assertEqual(PublishJournal(episode, self.root).video_id("long"), "kept-receipt")

    def test_conflicting_runner_is_blocked_and_fresh_runner_recovers_remote_intent(self):
        def git(root, *args):
            return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout

        remote = self.root / "remote.git"
        git(self.root, "init", "--bare", "--initial-branch=main", str(remote))
        a, b, c = (self.root / name for name in ("first", "stale", "fresh"))
        git(self.root, "clone", str(remote), str(a))
        git(a, "config", "user.name", "Test")
        git(a, "config", "user.email", "test@example.invalid")
        relative = Path("queue/long/case.json")
        (a / relative).parent.mkdir(parents=True)
        (a / relative).write_text("{}")
        git(a, "add", ".")
        git(a, "commit", "-m", "Initial state")
        git(a, "push", "origin", "main")
        first = PublishJournal(a / relative, a)
        with patch.dict(os.environ, {"PUBLISH_CHECKPOINT_GIT": "true"}):
            first.data["slots"]["long"]["phase"] = "rendered"
            first.save()
            git(self.root, "clone", str(remote), str(b))
            stale = PublishJournal(b / relative, b)
            # Runner A disappears after persisting intent. YouTube accepts its insert.
            first.begin_upload("long")
            upload = MagicMock(side_effect=AssertionError("duplicate insert"))
            out = b / "case.mp4"
            out.write_bytes(b"file")
            stale_slot = stale.data["slots"]["long"]
            from drift_beyond.infrastructure.publishing import file_hash
            from drift_beyond.infrastructure.resumable_upload import render_version
            # The stale runner has a restored render and attempts the same slot.
            stale_slot.update(render_version=render_version(b), rendered_files={out.name: file_hash(out)})
            with self.assertRaises(subprocess.CalledProcessError):
                publish_slot(stale, "long", UploadOptions(video=out), MagicMock(), MagicMock(),
                             lookup=lambda *_: None, uploader=upload)
            self.assertNotEqual(first.data["slots"]["long"]["attempt_id"], stale_slot["attempt_id"])
            git(self.root, "clone", str(remote), str(c))
            fresh = PublishJournal(c / relative, c)
            self.assertFalse(fresh.state.database.exists())
            render = MagicMock(side_effect=AssertionError("unexpected render"))
            with self.assertRaisesRegex(RuntimeError, "uncertain"):
                publish_slot(fresh, "long", UploadOptions(video=c / "case.mp4"), render, MagicMock(),
                             lookup=lambda *_: None, uploader=upload)
            result = publish_slot(fresh, "long", UploadOptions(video=c / "case.mp4"), render, MagicMock(),
                                  lookup=lambda *_: "recovered-video", uploader=upload)
            self.assertEqual(result, "recovered-video")
            snapshot = json.loads(git(remote, "show", "main:queue/publishing/case.json"))
            self.assertEqual(snapshot["slots"]["long"]["video_id"], "recovered-video")
            render.assert_not_called()
            upload.assert_not_called()


class MonitorTests(unittest.TestCase):
    now = datetime(2026, 12, 18, 12, tzinfo=UTC)

    def run_data(self, status, age, conclusion=None, event="workflow_dispatch"):
        stamp = (self.now - age).isoformat()
        return dict(status=status, conclusion=conclusion, created_at=stamp, updated_at=stamp,
                    run_started_at=stamp, event=event, html_url="https://example.invalid/run")

    def test_alerts_when_workflow_failed_is_stalled_or_schedule_disappears(self):
        data = [
            self.run_data("completed", timedelta(hours=2), "timed_out"),
            self.run_data("pending", timedelta(hours=5)),
            self.run_data("in_progress", monitor.WORKFLOWS["daily_youtube.yml"] + timedelta(minutes=16)),
        ]
        alerts = monitor.workflow_alerts("daily_youtube.yml", data, self.now)
        self.assertEqual(len(alerts), 4)
        for expected in ("timed_out", "pending", "in_progress", "last 36 hours"):
            self.assertTrue(any(expected in alert for alert in alerts))

    def test_recent_success_and_active_run_are_healthy_and_weekly_needs_no_heartbeat(self):
        data = [
            self.run_data("completed", timedelta(hours=1), "success", "schedule"),
            self.run_data("queued", timedelta(minutes=10)),
            self.run_data("in_progress", timedelta(minutes=20)),
        ]
        self.assertEqual(monitor.workflow_alerts("daily_youtube.yml", data, self.now), [])
        self.assertEqual(monitor.workflow_alerts("weekly_sleep_3h.yml", [], self.now), [])

    def test_alerts_on_aged_intent_and_legacy_incomplete_checkpoint(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            episode = root / "script.json"
            episode.write_text("{}")
            journal = PublishJournal(episode, root, slots=("long",))
            journal.data["slots"]["long"].update(phase="uploading", started_at="2026-12-17T10:00:00+00:00")
            journal.save()
            legacy = PublishJournal(episode, root, key="legacy", slots=("long",))
            with patch.dict(os.environ, {"PUBLISH_CHECKPOINT_GIT": "true"}), \
                 patch("drift_beyond.infrastructure.publishing.persist_checkpoint"):
                legacy.save()
            with patch.object(monitor, "last_checkpoint_change", return_value=self.now - timedelta(hours=26)):
                alerts = monitor.checkpoint_alerts(root, self.now)
            self.assertEqual(len(alerts), 2)
            self.assertIn("legacy.json", alerts[0])
            self.assertIn("Uncertain upload", alerts[1])
            with self.assertRaises(ValueError):
                monitor.timestamp("2026-12-18T12:00:00")
