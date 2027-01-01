"""Prevent archive-photo substitution and artificial camera movement."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from drift_beyond.infrastructure import media
from drift_beyond.rendering import sleep
from drift_beyond.rendering.editorial import footage_plan, sentence_cues


class NaturalVisualTests(unittest.TestCase):
    def test_footage_ratio_is_eighty_percent_by_duration(self):
        for duration in (4.0, 120.0, 180.0, 881.73):
            plan = footage_plan(duration)
            self.assertAlmostEqual(sum(d for _, d in plan), duration)
            self.assertAlmostEqual(sum(d for kind, d in plan if kind == 'video') / duration, 0.8)
            self.assertTrue(all(0 < d <= 16 for _, d in plan))

    def test_extended_archive_uses_long_uncut_shots_and_preserves_ratio(self):
        plan = footage_plan(4 * 3600, extended_archive=True)
        footage = [seconds for kind, seconds in plan if kind == "video"]
        self.assertEqual(len(footage), 96)
        self.assertEqual(sum(footage), 192 * 60)
        self.assertEqual(sum(seconds for _, seconds in plan), 4 * 3600)

    def test_captions_stop_before_sleep_portion(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'voice.srt'
            path.write_text('1\n00:00:10,000 --> 00:00:16,000\nThe depth is 30 kilometers.\n\n2\n00:03:10,000 --> 00:03:16,000\nIt lasted 40 seconds.\n', encoding='utf-8')
            cues = sentence_cues(path)
        self.assertEqual(cues, [{'text': '30 KILOMETERS', 'start': 10.0, 'end': 15.0}])

    def test_video_search_tries_other_providers_before_any_photo(self):
        with tempfile.TemporaryDirectory() as folder:
            video = Path(folder) / 'footage.mp4'
            with patch.object(media, '_fetch_nasa_only', return_value=None), \
                 patch.object(media, '_fetch_pexels_media', return_value=(video, 'video')) as pexels, \
                 patch.object(media, '_fetch_openverse_media') as photos:
                result = media._fetch_media_candidate('nebula', 'video', Path(folder), set(), False, require_video=True)
            self.assertEqual(result, (video, 'video'))
            self.assertTrue(pexels.call_args.kwargs['require_video'])
            photos.assert_not_called()

    def test_nasa_video_search_never_requests_images(self):
        session = MagicMock()
        session.get.return_value.status_code = 200
        session.get.return_value.json.return_value = {'collection': {'items': []}}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            result = media._fetch_nasa_only('unique-video-test', 'video', root, set(), root / 'ids.json', False, session, require_video=True)
        self.assertIsNone(result)
        self.assertEqual([c.kwargs['params']['media_type'] for c in session.get.call_args_list], ['video'])

    def test_photos_have_no_camera_motion_and_keep_whole_frame(self):
        with patch.object(sleep, 'run_cmd') as run, patch.object(sleep, 'archive_label', return_value=Path('archive.png')):
            sleep.create_part_visual_loop('ffmpeg', Path('photo.jpg'), 'image', Path('mascot.mov'), Path('watermark.png'), Path('overlay.png'), Path('out.mp4'), 4)
        command = run.call_args.args[0]
        filters = command[command.index('-filter_complex') + 1]
        self.assertNotIn('zoompan', filters)
        self.assertNotIn('reverse', filters)
        self.assertIn('force_original_aspect_ratio=decrease', filters)

    def test_short_footage_stops_instead_of_looping(self):
        with patch.object(sleep, 'get_media_duration', return_value=2), patch.object(sleep, 'run_cmd') as run:
            with self.assertRaisesRegex(RuntimeError, 'looping is disabled'):
                sleep.create_part_visual_loop('ffmpeg', Path('clip.mp4'), 'video', Path('mascot.mov'), Path('watermark.png'), Path('overlay.png'), Path('out.mp4'), 4)
        run.assert_not_called()
