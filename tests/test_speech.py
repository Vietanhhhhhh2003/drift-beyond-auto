"""Exercise interrupted speech requests and recovery without contacting the service."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiohttp
from edge_tts.exceptions import IncompleteAudio, NoAudioReceived

from drift_beyond.infrastructure import speech


def cue(text="Narration", offset=0):
    return {"type": "SentenceBoundary", "offset": offset, "duration": 10_000_000, "text": text}


def response(audio=b"a" * 6000, text="Narration", error=None):
    async def stream():
        if audio:
            yield {"type": "audio", "data": audio}
            yield cue(text)
        if error is not None:
            raise error
    return SimpleNamespace(stream=stream)


class SpeechTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        sleep = patch.object(speech.asyncio, "sleep", new_callable=AsyncMock)
        sleep.start()
        self.addCleanup(sleep.stop)

    async def test_resume_after_failure_preserves_outputs_and_subtitle_offsets(self):
        first = "First chapter " + "ocean " * 65 + "."
        second = "Second chapter " + "pressure " * 45 + "."
        text = first + " " + second
        self.assertEqual(len(list(speech.narration_segments(text))), 2)
        mp3, srt = self.root / "ch_01.mp3", self.root / "ch_01.srt"
        mp3.write_bytes(b"old audio")
        srt.write_text("old subtitles")
        with patch.object(speech.edge_tts, "Communicate", side_effect=[
            response(text="First"), response(audio=b"", error=RuntimeError("job interrupted")),
        ]):
            with self.assertRaisesRegex(RuntimeError, "job interrupted"):
                await speech.synthesize_tts(text, "en-US-AndrewNeural", "-13%", mp3, srt)
        self.assertEqual(mp3.read_bytes(), b"old audio")
        self.assertEqual(srt.read_text(), "old subtitles")
        self.assertEqual(len(list(mp3.with_suffix(".tts").glob("*.json"))), 1)
        with patch.object(speech.edge_tts, "Communicate", return_value=response(b"b" * 6000, "Second")) as tts:
            await speech.synthesize_tts(text, "en-US-AndrewNeural", "-13%", mp3, srt)
        self.assertEqual(tts.call_count, 1)
        self.assertTrue(tts.call_args.kwargs["text"].startswith("Second chapter"))
        self.assertEqual(mp3.read_bytes(), b"a" * 6000 + b"b" * 6000)
        subtitles = srt.read_text()
        self.assertIn("00:00:00,000 --> 00:00:01,000", subtitles)
        self.assertIn("00:00:01,000 --> 00:00:02,000", subtitles)
        self.assertLess(subtitles.index("First"), subtitles.index("Second"))

    async def test_retry_discards_audio_yielded_before_connection_closed(self):
        with patch.object(speech.edge_tts, "Communicate", side_effect=[
            response(b"partial", error=IncompleteAudio("connection closed")),
            response(b"complete"),
        ]) as tts:
            audio, boundaries = await speech.synthesize_segment("Ocean pressure.", "voice", "-13%", 1)
        self.assertEqual(audio, b"complete")
        self.assertEqual(boundaries, [cue()])
        self.assertEqual(tts.call_count, 2)

    async def test_exhausted_request_splits_without_changing_voice_or_losing_words(self):
        text = ("Ocean pressure changes protein structure. " * 8).strip()
        for failure in (NoAudioReceived("no audio"), IncompleteAudio("connection closed")):
            with self.subTest(failure=type(failure).__name__):
                with patch.object(speech.edge_tts, "Communicate", side_effect=[
                    *(response(b"", error=failure) for _ in range(4)),
                    response(b"a" * 6000, "Left"), response(b"b" * 6000, "Right"),
                ]) as tts:
                    audio, boundaries = await speech.synthesize_segment(text, "voice", "-13%", 7)
                self.assertEqual(audio, b"a" * 6000 + b"b" * 6000)
                self.assertEqual(boundaries, [cue("Left"), cue("Right", 10_000_000)])
                requests = [call.kwargs for call in tts.call_args_list]
                self.assertEqual(" ".join(item["text"] for item in requests[-2:]), text)
                self.assertTrue(all(item["voice"] == "voice" and item["rate"] == "-13%" for item in requests))

    async def test_persistent_failure_is_bounded_and_never_cached(self):
        for failure in (NoAudioReceived("no audio"), aiohttp.ClientConnectionError("offline"), TimeoutError()):
            with self.subTest(failure=type(failure).__name__):
                with patch.object(speech.edge_tts, "Communicate", side_effect=lambda **kw: response(b"", error=failure)) as tts:
                    with self.assertRaisesRegex(RuntimeError, "segment 7 after 4 attempts"):
                        await speech.synthesize_segment("Ocean pressure.", "voice", "-13%", 7, cache_dir=self.root)
                self.assertEqual(tts.call_count, 4)
                self.assertFalse(list(self.root.glob("*.json")))

    async def test_corrupt_checkpoint_is_regenerated_and_input_changes_invalidate_cache(self):
        async def synthesize(text="Ocean pressure.", voice="voice", rate="-13%"):
            return await speech.synthesize_segment(text, voice, rate, 1, cache_dir=self.root)

        with patch.object(speech.edge_tts, "Communicate", side_effect=lambda **kw: response()) as tts:
            await synthesize()
            await synthesize()
            self.assertEqual(tts.call_count, 1)
            checkpoint = next(self.root.glob("*.json"))
            original = checkpoint.read_text()
            corrupt = json.loads(original)
            corrupt["sha256"] = "wrong checksum"
            for content in ("{interrupted", "[]", json.dumps(corrupt)):
                checkpoint.write_text(content)
                await synthesize()
            self.assertEqual(tts.call_count, 4)
            await synthesize(text="Different narration.")
            await synthesize(voice="different-voice")
            await synthesize(rate="+0%")
            with patch.object(speech.edge_tts, "__version__", "future"):
                await synthesize()
            self.assertEqual(tts.call_count, 8)

    async def test_audio_without_subtitles_is_retried(self):
        async def audio_only():
            yield {"type": "audio", "data": b"audio"}
        with patch.object(speech.edge_tts, "Communicate", side_effect=[
            SimpleNamespace(stream=audio_only), response(),
        ]) as tts:
            audio, boundaries = await speech.synthesize_segment("Ocean pressure.", "voice", "-13%", 1)
        self.assertEqual(tts.call_count, 2)
        self.assertTrue(audio and boundaries)

    async def test_empty_narration_never_replaces_finished_files(self):
        mp3, srt = self.root / "ch_01.mp3", self.root / "ch_01.srt"
        mp3.write_bytes(b"old audio")
        srt.write_text("old subtitles")
        with self.assertRaisesRegex(ValueError, "empty"):
            await speech.synthesize_tts(" \n ", "voice", "-13%", mp3, srt)
        self.assertEqual(mp3.read_bytes(), b"old audio")
        self.assertEqual(srt.read_text(), "old subtitles")
