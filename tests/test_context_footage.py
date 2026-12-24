"""Regression checks for exhausted searches and explicitly approved context footage."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from drift_beyond.domain.media_selection import broader_visual_queries
from drift_beyond.infrastructure import media
from drift_beyond.rendering import sleep


class ContextFootageTests(unittest.TestCase):
    def test_ring_particle_search_expands_to_relevant_context(self):
        queries = broader_visual_queries("ring particle simulation")
        self.assertEqual(queries[0], "ring particle")
        self.assertIn("Saturn rings", queries)
        self.assertIn("Uranus rings", queries)

    def test_nasa_science_skips_short_photojournal_clips_and_duplicate_encodes(self):
        session = MagicMock()
        base = "https://assets.science.nasa.gov/content/dam/science/psd/photojournal/pia"
        items = [
            {"source_url": f"{base}/{asset}/clip.{extension}", "title": {"rendered": asset},
             "media_details": {"width": 1280, "height": 720, "filesize": 900_000, "length_formatted": duration}}
            for asset, extension, duration in [
                ("pia1", "mp4", "00:15"), ("pia2", "mov", "00:24"),
                ("pia2", "mp4", "00:24"), ("pia3", "mp4", "00:28"),
            ]
        ]
        session.get.return_value.json.return_value = items
        session.get.return_value.status_code = 200
        with tempfile.TemporaryDirectory() as folder, patch.dict(media._NASA_SCIENCE_SEARCH, {}, clear=True), \
                patch.dict(media._NASA_SELECTED_METADATA, {}, clear=True):
            root = Path(folder)
            used: set[str] = set()

            def download(_session, _url, path, asset_id, kind, used_ids, *_):
                if asset_id in used_ids:
                    return None
                used_ids.add(asset_id)
                return path, kind

            with patch.object(media, "_download_and_register", side_effect=download):
                for expected in ("pia2", "pia3"):
                    result = media._fetch_nasa_science_video("Saturn rings", "video", root, used,
                                                           root / "ids.json", False, session, min_duration=16)
                    self.assertEqual(result[1], "video")
                    self.assertEqual(media._NASA_SELECTED_METADATA[result[0].name]["title"], expected)
            session.get.assert_called_once()

    def test_noaa_uses_raw_project_segments_and_records_credit(self):
        session = MagicMock()
        session.post.return_value.json.return_value = {"data": [
            {"attributes": {"title": "Video highlight from a dive for 40 seconds"}},
            {"attributes": {"title": "Video segment from DIVE01 for 40 seconds",
                            "gcmdProjects": ["NOAAOceanExploration"], "links": [
                                {"linkUrl": "https://data.nodc.noaa.gov/oer/video/dive.mp4"},
                            ]}},
        ]}
        with tempfile.TemporaryDirectory() as folder, patch.dict(media._NOAA_VIDEO_SEARCH, {}, clear=True), \
                patch.dict(media._NASA_SELECTED_METADATA, {}, clear=True):
            root = Path(folder)
            with patch.object(media, "_download_and_register", return_value=(root / "dive.mp4", "video")) as download:
                result = media._fetch_noaa_video("hydrothermal vent", "video", root, set(),
                                                 root / "ids.json", False, session, min_duration=16)
                self.assertEqual(result, download.return_value)
                download.assert_called_once()
            self.assertEqual(media._NASA_SELECTED_METADATA[download.call_args.args[2].name]["video_credit"],
                             "NOAA OCEAN EXPLORATION")

    def test_commons_skips_short_or_non_public_domain_videos(self):
        session = MagicMock()
        pages = {}
        for index, (duration, license_name) in enumerate([(6, "CC0"), (25, "CC BY-NC"), (25, "Public domain")], 1):
            pages[str(index)] = {"pageid": index, "index": index, "title": f"File:{index}.webm", "imageinfo": [{
                "duration": duration, "mime": "video/webm", "size": 1_000_000, "width": 1280, "height": 720,
                "url": f"https://example.invalid/{index}.webm", "descriptionurl": f"https://example.invalid/{index}",
                "extmetadata": {"LicenseShortName": {"value": license_name}},
            }]}
        session.get.return_value.json.return_value = {"query": {"pages": pages}}
        with tempfile.TemporaryDirectory() as folder, patch.dict(media._COMMONS_VIDEO_SEARCH, {}, clear=True), \
             patch.dict(media._NASA_SELECTED_METADATA, {}, clear=True), patch.object(media, "_download_and_register") as download:
            root = Path(folder)
            download.return_value = (root / "wiki_3.webm", "video")
            result = media._fetch_wikimedia_video("deep sea", "video", root, set(), root / "ids.json",
                                                 False, session, min_duration=16)
            self.assertEqual(result, download.return_value)
            download.assert_called_once()
            self.assertEqual(media._NASA_SELECTED_METADATA["wiki_3.webm"]["source_url"], "https://example.invalid/3")

    def test_pexels_photos_paginate_and_reuse_search_responses(self):
        session = MagicMock()
        first = MagicMock(status_code=200)
        first.json.return_value = {'photos': [{'id': 1}], 'next_page': 'page2'}
        second = MagicMock(status_code=200)
        second.json.return_value = {'photos': [{'id': 2, 'src': {'original': 'https://example.invalid/2.jpg'}}]}
        session.get.side_effect = [first, second]
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict(os.environ, {'PEXELS_API_KEY': 'test'}), \
                patch.dict(media._PEXELS_SEARCH_CACHE, {}, clear=True), \
                patch.object(media, '_download_and_register', return_value=(Path(folder) / '2.jpg', 'image')) as download:
            root = Path(folder)
            for _ in range(2):
                result = media._fetch_pexels_media('asteroid', 'image', root,
                    {'pexels_i_1'}, root / 'ids.json', False, session)
                self.assertEqual(result[1], 'image')
            self.assertEqual([c.kwargs['params']['page'] for c in session.get.call_args_list], [1, 2])
            self.assertTrue(all(c.args[3] == 'pexels_i_2' for c in download.call_args_list))

    def test_pexels_pages_past_used_results_and_skips_short_clips(self):
        session = MagicMock()
        responses = []
        for payload in (
            {'videos': [{'id': 1, 'duration': 30}], 'next_page': 'page2'},
            {'videos': [
                {'id': 2, 'duration': 2},
                {'id': 3, 'duration': 30, 'video_files': [
                    {'width': 1280, 'file_type': 'video/mp4', 'link': 'https://example.invalid/3.mp4'}]},
            ]},
        ):
            response = MagicMock(status_code=200)
            response.json.return_value = payload
            responses.append(response)
        session.get.side_effect = responses
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict(os.environ, {'PEXELS_API_KEY': 'test'}), \
                patch.dict(media._PEXELS_SEARCH_CACHE, {}, clear=True), \
                patch.object(media, '_download_and_register', return_value=(Path(folder) / '3.mp4', 'video')) as download:
            root = Path(folder)
            for _ in range(2):
                result = media._fetch_pexels_media('star field', 'video', root,
                    {'pexels_v_1'}, root / 'ids.json', False, session, require_video=True, min_duration=16)
                self.assertEqual(result[1], 'video')
            self.assertEqual([call.kwargs['params']['page'] for call in session.get.call_args_list], [1, 2])
            self.assertTrue(all(call.args[3] == 'pexels_v_3' for call in download.call_args_list))

    def test_context_is_used_only_after_exact_search_fails_and_is_labeled(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            counter = 0
            def fetch(query, kind, *args, **kwargs):
                nonlocal counter
                if query == 'Delta Cephei variable':
                    raise RuntimeError('No unused footage')
                counter += 1
                return root / f'{counter}.{"mp4" if kind == "video" else "jpg"}', kind
            with patch.object(sleep, 'PROJECT_ROOT', root), \
                    patch.object(sleep, 'ensure_space_mascot'), \
                    patch.object(sleep, 'create_watermark_png'), \
                    patch.object(sleep, 'generate_space_ambient'), \
                    patch.object(sleep, 'create_part_overlay_png'), \
                    patch.object(sleep, 'fetch_nasa_media', side_effect=fetch) as search, \
                    patch.object(sleep, 'create_part_visual_loop') as render, \
                    patch.object(sleep, 'run_cmd'):
                sleep._render_scheduled_parts('ffmpeg', [('Star', 'Delta Cephei variable', root / 'voice.mp3', 60)],
                    root, root, root / 'out.mp4', context_queries_by_part={1: ['starry night sky']})
            self.assertEqual(search.call_args_list[0].args[0], 'Delta Cephei variable')
            self.assertTrue(all(c.kwargs['strict'] for c in search.call_args_list))
            self.assertTrue(all(c.kwargs['illustration_caption'].startswith('ILLUSTRATIVE') for c in render.call_args_list))
            entries = json.loads((root / 'out.visuals.json').read_text())
            self.assertTrue(all(e['illustrative'] for e in entries))
            self.assertEqual(len({e['source'] for e in entries}), len(entries))

    def test_specialist_asteroid_query_automatically_broadens_and_labels(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            counter = 0
            def fetch(query, kind, *args, **kwargs):
                nonlocal counter
                if query != 'asteroid':
                    raise RuntimeError('No unused media')
                counter += 1
                return root / f'{counter}.{"mp4" if kind == "video" else "jpg"}', kind
            with patch.object(sleep, 'PROJECT_ROOT', root), \
                    patch.object(sleep, 'ensure_space_mascot'), \
                    patch.object(sleep, 'create_watermark_png'), \
                    patch.object(sleep, 'generate_space_ambient'), \
                    patch.object(sleep, 'create_part_overlay_png'), \
                    patch.object(sleep, 'fetch_nasa_media', side_effect=fetch) as search, \
                    patch.object(sleep, 'create_part_visual_loop') as render, \
                    patch.object(sleep, 'run_cmd'):
                sleep._render_scheduled_parts('ffmpeg', [('Warmth', 'NASA Yarkovsky animation', root / 'voice.mp3', 60)],
                    root, root, root / 'out.mp4')
            self.assertEqual(search.call_args_list[0].args[0], 'NASA Yarkovsky animation')
            self.assertTrue(all(c.kwargs['strict'] for c in search.call_args_list))
            self.assertTrue(all(c.kwargs['illustration_caption'].startswith('ILLUSTRATIVE') for c in render.call_args_list))
            entries = json.loads((root / 'out.visuals.json').read_text())
            self.assertTrue(all(e['query'] == 'asteroid' and e['illustrative'] for e in entries))

    def test_context_video_caption_is_rendered_without_looping_source(self):
        with patch.object(sleep, 'get_media_duration', return_value=30), \
                patch.object(sleep, 'archive_label', return_value=Path('label.png')) as label, \
                patch.object(sleep, 'run_cmd') as run:
            sleep.create_part_visual_loop('ffmpeg', Path('stars.mp4'), 'video', Path('mascot.mov'),
                Path('wm.png'), Path('title.png'), Path('out.mp4'), 16,
                illustration_caption='ILLUSTRATIVE FOOTAGE / STARRY NIGHT SKY')
        self.assertEqual(label.call_args.args[1], 'ILLUSTRATIVE FOOTAGE / STARRY NIGHT SKY')
        command = run.call_args.args[0]
        self.assertIn('label.png', command)
        self.assertEqual(command[:4], ['ffmpeg', '-y', '-i', 'stars.mp4'])
        self.assertNotIn('zoompan', command[command.index('-filter_complex') + 1])


if __name__ == '__main__':
    unittest.main()
