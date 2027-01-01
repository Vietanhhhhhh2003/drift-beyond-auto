"""Regression checks for exhausted searches and explicitly approved context footage."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from bs4 import BeautifulSoup
import requests

from drift_beyond.domain.media_selection import broader_visual_queries
from drift_beyond.infrastructure import footage_archives, media
from drift_beyond.rendering import sleep


class ContextFootageTests(unittest.TestCase):
    def test_eso_accepts_archival_visuals_with_credit_and_skips_scored_clips(self):
        listing = BeautifulSoup("""
          <div class="caption"><a href="/public/videos/scored/">Chariklo animation</a></div>
          <div class="caption"><a href="/public/videos/silent/">Chariklo animation</a></div>
        """, "html.parser")

        def detail(asset, audio):
            return BeautifulSoup(f"""
              <div class="left-column">Chariklo animation {audio}
                <div class="credit">ESO/Scientist</div>
                <a>Usage of ESO images, videos, web texts and music</a>
              </div>
              <table><tr><th>Duration:</th><td>40 s</td></tr></table>
              <a href="https://cdn.eso.org/videos/hd_1080p25_screen/{asset}.mp4">HD</a>
            """, "html.parser")

        with patch.object(footage_archives, "_page", side_effect=[
                listing, detail("scored", "Music: example score"), detail("silent", "")]):
            clips = list(footage_archives._search_astronomy_archive(
                MagicMock(), "Chariklo", 16, *footage_archives._ASTRONOMY_ARCHIVES[0]))
        self.assertEqual([clip.download_url.rsplit("/", 1)[1] for clip in clips], ["silent.mp4"])
        self.assertEqual((clips[0].credit, clips[0].license), ("ESO/Scientist", "CC BY 4.0"))

    def test_unavailable_archive_does_not_block_next_catalog(self):
        def unavailable(_session):
            raise requests.Timeout
            yield

        with patch.object(footage_archives, "_astronomy_videos", return_value=iter(())), \
                patch.object(footage_archives, "_sdo_videos", side_effect=unavailable), \
                patch.object(footage_archives, "_soho_videos", return_value=iter(())):
            result = next(footage_archives.archive_videos(MagicMock(), "solar corona", 16))
        self.assertEqual(result.provider, "NRL CCOR")

    def test_observation_timelapse_can_fill_a_shot_by_slowing_playback(self):
        with patch.object(sleep, "get_media_duration", return_value=3.93), \
                patch.object(sleep, "run_cmd") as run:
            sleep.create_part_visual_loop("ffmpeg", Path("goes.mp4"), "video", Path("mascot.mov"),
                                          Path("wm.png"), Path("title.png"), Path("out.mp4"),
                                          16, playback_rate=0.2)
        command = run.call_args.args[0]
        graph = command[command.index("-filter_complex") + 1]
        self.assertIn("setpts=(PTS-STARTPTS)/0.2,trim=duration=16", graph)
        self.assertEqual(command[:4], ["ffmpeg", "-y", "-i", "goes.mp4"])

    def test_ring_particle_search_expands_to_relevant_context(self):
        queries = broader_visual_queries("ring particle simulation")
        self.assertEqual(queries[0], "ring particle")
        self.assertIn("Saturn rings", queries)
        self.assertIn("Uranus rings", queries)

    def test_protoplanet_collision_search_includes_planet_formation_archives(self):
        queries = broader_visual_queries("protoplanet giant collision")
        self.assertIn("planet formation", queries)
        self.assertIn("asteroid impact", queries)
        self.assertIn("solar system", queries)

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
                chapter_opening=False, illustration_caption='ILLUSTRATIVE FOOTAGE / STARRY NIGHT SKY')
        self.assertEqual(label.call_args.args[1], 'ILLUSTRATIVE FOOTAGE / STARRY NIGHT SKY')
        command = run.call_args.args[0]
        self.assertIn('label.png', command)
        self.assertEqual(command[:4], ['ffmpeg', '-y', '-i', 'stars.mp4'])
        self.assertNotIn('mascot.mov', command)
        self.assertNotIn('title.png', command)
        self.assertNotIn('zoompan', command[command.index('-filter_complex') + 1])

    def test_shorter_unused_footage_preserves_the_video_shots(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            selected = []

            def fetch(query, kind, *args, **kwargs):
                if kwargs["min_duration"] > 10:
                    raise RuntimeError("No unused footage of requested length")
                path = root / f"archive_{len(selected)}"
                selected.append(path)
                return path, kind

            with (
                patch.object(sleep, "PROJECT_ROOT", root),
                patch.object(sleep, "ensure_space_mascot"),
                patch.object(sleep, "create_watermark_png"),
                patch.object(sleep, "generate_space_ambient"),
                patch.object(sleep, "create_part_overlay_png"),
                patch.object(sleep, "fetch_nasa_media", side_effect=fetch),
                patch.object(sleep, "get_media_duration", return_value=10),
                patch.object(sleep, "create_part_visual_loop") as render,
                patch.object(sleep, "run_cmd"),
            ):
                sleep._render_scheduled_parts("ffmpeg", [("Star", "galaxy", root / "voice.mp3", 60)],
                                              root, root, root / "out.mp4")
            entries = json.loads((root / "out.visuals.json").read_text())
            self.assertEqual([entry["media_type"] for entry in entries], ["video"] * 4 + ["image"])
            self.assertEqual(len({entry["source"] for entry in entries}), 5)
            for call in render.call_args_list[:4]:
                self.assertAlmostEqual(call.kwargs["playback_rate"], 10 / 12)
                self.assertEqual(call.kwargs["video_credit"], "Playback at 0.83x")

    def test_extended_archive_splits_unavailable_long_shot_and_keeps_provenance(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            selected = []
            def fetch(_query, kind, *args, **kwargs):
                self.assertTrue(kwargs["require_source"])
                if kwargs["min_duration"] > 40:
                    raise RuntimeError("No unused footage of requested length")
                path = root / f"archive_{len(selected)}"
                selected.append(path)
                return path, kind

            with (
                patch.object(sleep, "PROJECT_ROOT", root),
                patch.object(sleep, "ensure_space_mascot"),
                patch.object(sleep, "create_watermark_png"),
                patch.object(sleep, "generate_space_ambient"),
                patch.object(sleep, "create_part_overlay_png"),
                patch.object(sleep, "fetch_nasa_media", side_effect=fetch),
                patch.object(sleep, "selected_media_source", return_value={
                    "source_url": "https://example.invalid/archive", "license": "Public domain",
                    "provider": "Archive", "video_credit": "Archive",
                }),
                patch.object(sleep, "get_media_duration", return_value=40),
                patch.object(sleep, "create_part_visual_loop"),
                patch.object(sleep, "run_cmd"),
            ):
                sleep._render_scheduled_parts("ffmpeg", [("Ocean", "sea", root / "voice.mp3", 150)],
                                              root, root, root / "out.mp4", extended_archive=True, write_history=False)
            entries = json.loads((root / "out.visuals.json").read_text())
            self.assertEqual([entry["duration"] for entry in entries], [30] * 5)
            self.assertEqual([entry["start_frame"] for entry in entries], [n * 30 * sleep.FPS for n in range(5)])
            self.assertEqual([entry["media_type"] for entry in entries], ["video"] * 4 + ["image"])
            self.assertTrue(all(entry["source_url"] and entry["license"] for entry in entries))
            self.assertFalse((root / "queue").exists())

    def test_rejected_short_clip_is_not_reserved_globally(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            candidates = iter(("short", "long"))

            def fetch(query, kind, cache_dir, excluded, *args, **kwargs):
                name = next(candidates)
                excluded.add(name)
                path = root / f"{name}.mp4"
                path.write_bytes(name.encode())
                return path, kind

            with (
                patch.object(media, "_fetch_media_candidate", side_effect=fetch),
                patch("drift_beyond.infrastructure.ffmpeg.get_media_duration", side_effect=[6, 30]),
            ):
                path, _ = media.fetch_nasa_media("galaxy", "video", root, require_video=True, min_duration=16)
            self.assertEqual(path.name, "long.mp4")
            reserved = media.load_used_nasa_ids(root / "used_nasa_ids.json")
            self.assertIn("long", reserved)
            self.assertNotIn("short", reserved)
            self.assertNotIn("file:short.mp4", reserved)


    def test_interrupted_download_never_becomes_a_cached_asset(self):
        def interrupted(**kwargs):
            yield b"x" * 20000
            raise requests.ConnectionError("interrupted")

        for source in ("nasa", "wiki"):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as folder, \
                    patch.dict(media._NASA_SEARCH_CACHE, {}, clear=True), \
                    patch.object(media, "_pick_asset_url", return_value="https://example.invalid/image"):
                root = Path(folder)
                session = MagicMock()
                response = session.get.return_value
                response.status_code = 200
                response.json.return_value = {
                    "collection": {"items": [{"data": [{"nasa_id": "sample"}]}]},
                    "query": {"pages": {"1": {"imageinfo": [{
                        "mime": "image/jpeg", "width": 1920, "height": 1080,
                        "url": "https://example.invalid/image",
                    }]}}},
                }
                stream = response.__enter__.return_value
                stream.status_code = 200
                stream.iter_content.side_effect = interrupted
                args = (root, set(), root / "ids.json", False, session)
                if source == "nasa":
                    result = media._fetch_nasa_only("sample", "image", *args)
                else:
                    result = media._fetch_wikimedia_media("sample", *args)
                self.assertIsNone(result)
                self.assertEqual(list(root.iterdir()), [])

    def test_pixabay_skips_short_videos_and_accepts_minimum_duration(self):
        session = MagicMock()
        session.get.return_value.status_code = 200
        session.get.return_value.json.return_value = {"hits": [
            {"id": seconds, "duration": seconds, "videos": {"large": {"url": str(seconds)}}}
            for seconds in (3, 16)
        ]}
        with patch.object(media, "_provider_key", return_value="mock"), \
                patch.object(media, "_download_and_register") as download:
            media._fetch_pixabay_media("sea", "video", Path("."), set(), Path("ids.json"),
                                       False, session, require_video=True, min_duration=16)
            download.assert_called_once()
            self.assertEqual(download.call_args.args[1], "16")


if __name__ == '__main__':
    unittest.main()
