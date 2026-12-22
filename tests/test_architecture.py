"""Regression checks for module relocation and legacy entry points."""
import ast
import importlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from drift_beyond.paths import PROJECT_ROOT
from drift_beyond.rendering import sleep


class ArchitectureTests(unittest.TestCase):
    def test_legacy_imports_are_same_module(self):
        for old, new in {
            'build_video': 'rendering.documentary',
            'make_sleep_3h': 'rendering.sleep',
            'make_shorts': 'rendering.shorts',
            'run_long_pipeline': 'application.long_pipeline',
            'upload_youtube': 'infrastructure.youtube',
        }.items():
            self.assertIs(importlib.import_module(old), importlib.import_module('drift_beyond.' + new))

    def test_domain_has_no_outward_dependencies(self):
        for path in (PROJECT_ROOT / 'drift_beyond/domain').glob('*.py'):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse((node.module or '').startswith(('drift_beyond.application', 'drift_beyond.infrastructure', 'drift_beyond.rendering')))

    def test_pillow_imagemath_is_not_used(self):
        # CVE-2026-137940 has no patched release. Its CI audit exception is valid
        # only while we avoid Pillow's ImageMath integer divide/modulo operations.
        forbidden = ('PIL.ImageMath', 'PIL._imagingmath')
        for path in (PROJECT_ROOT / 'drift_beyond').rglob('*.py'):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
                if isinstance(node, ast.Import):
                    self.assertFalse(any(name.name.startswith(forbidden) for name in node.names), str(path))
                elif isinstance(node, ast.ImportFrom):
                    self.assertFalse((node.module or '').startswith(forbidden), str(path))
                    if node.module == 'PIL':
                        self.assertFalse(any(name.name in ('ImageMath', '_imagingmath', '*') for name in node.names), str(path))

    def test_cli_from_another_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            for script in ('auto_daily.py', 'run_pipeline.py', 'run_long_pipeline.py', 'build_video.py', 'make_sleep_3h.py', 'make_shorts.py', 'upload_youtube.py', 'generate_long_episode.py', 'thumbnail_gen.py'):
                result = subprocess.run([sys.executable, str(PROJECT_ROOT / script), '--help'], cwd=temp, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('usage:', result.stdout)

    def test_parts_build_multiple_visuals_without_changing_audio_duration(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            commands = []
            assets = [(work / f'asset_{i}.jpg' if (i + 1) % 5 == 0 else work / f'asset_{i}.mp4',
                       'image' if (i + 1) % 5 == 0 else 'video') for i in range(25)]
            with patch.object(sleep, 'ensure_space_mascot', return_value=work / 'mascot.mov'), \
                 patch.object(sleep, 'PROJECT_ROOT', work), \
                 patch.object(sleep, 'create_watermark_png', return_value=work / 'watermark.png'), \
                 patch.object(sleep, 'generate_space_ambient', return_value=work / 'ambient.wav'), \
                 patch.object(sleep, 'create_part_overlay_png', return_value=work / 'overlay.png'), \
                 patch.object(sleep, 'fetch_nasa_media', side_effect=assets) as fetch, \
                 patch.object(sleep, 'create_part_visual_loop') as render, \
                 patch.object(sleep, 'run_cmd', side_effect=commands.append):
                chapters, _ = sleep._render_scheduled_parts('ffmpeg', [('Moon', 'moon', work / 'voice.mp3', 120.0), ('Ice', 'ice', work / 'voice2.mp3', 180.0)], work, work, work / 'out.mp4')
            self.assertEqual(fetch.call_count, 25)
            self.assertEqual(render.call_count, 25)
            self.assertEqual(sum(c.kwargs['require_video'] for c in fetch.call_args_list), 20)
            self.assertEqual(chapters, ['00:00 Part 1: Moon', '02:00 Part 2: Ice'])
            for index, count in ((1, 10), (2, 15)):
                self.assertEqual(len((work / f'part_{index:02d}_visuals.txt').read_text().splitlines()), count)
            mux = [c for c in commands if str(c[-1]).endswith(('part_full_01.mp4', 'part_full_02.mp4'))]
            self.assertEqual([c[c.index('-t') + 1] for c in mux], ['120.00', '180.00'])
            self.assertTrue(all('-stream_loop' not in c for c in mux))

    def test_extended_duration_is_checked_before_footage_and_after_mux(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'episode.json'
            source.write_text('{"title":"Dust","extended_runtime":true,"scenes":[{"narration":"Dust in space."}]}',
                              encoding='utf-8')
            work = root / 'work' / 'long_episode'
            work.mkdir(parents=True)
            for name in ('ch_01.mp3', 'ch_01.srt'):
                (work / name).write_text('placeholder', encoding='utf-8')
            with patch.object(sleep, 'PROJECT_ROOT', root), \
                 patch.object(sleep, 'get_media_duration', side_effect=[10799, 14400, 18001]), \
                 patch.object(sleep, '_render_scheduled_parts', return_value=([], None)) as render:
                with self.assertRaisesRegex(ValueError, 'hours of narration'):
                    sleep.build_long_from_episode(source, root / 'out.mp4')
                render.assert_not_called()
                with self.assertRaisesRegex(RuntimeError, 'must render'):
                    sleep.build_long_from_episode(source, root / 'out.mp4')
                self.assertTrue(render.call_args.kwargs['limit_bitrate'])

    def test_repeated_visual_stops_production(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            with patch.object(sleep, 'PROJECT_ROOT', work), patch.object(sleep, 'ensure_space_mascot'), patch.object(sleep, 'create_watermark_png'), patch.object(sleep, 'generate_space_ambient'), patch.object(sleep, 'create_part_overlay_png'), patch.object(sleep, 'create_part_visual_loop'), patch.object(sleep, 'fetch_nasa_media', return_value=(work / 'same.mp4', 'video')):
                with self.assertRaisesRegex(RuntimeError, 'Repeated visual'):
                    sleep._render_scheduled_parts('ffmpeg', [('Moon', 'moon', work / 'voice.mp3', 120.0)], work, work, work / 'out.mp4')

    def test_resume_does_not_reserve_sources_for_completed_clips_again(self):
        import json
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            entries = [{'part': 1, 'visual': i, 'query': 'moon', 'source': f'asset{i}.mp4', 'duration': 0.8,
                        'style_version': sleep.VISUAL_STYLE_VERSION, 'media_type': 'image' if i == 5 else 'video'} for i in range(1, 6)]
            (work / 'out.visuals.json').write_text(json.dumps(entries))
            for i in range(1, 6):
                (work / f'part_01_visual_{i:02d}.mp4').write_bytes(b'completed clip')
            with patch.object(sleep, 'PROJECT_ROOT', work), patch.object(sleep, 'ensure_space_mascot'), patch.object(sleep, 'create_watermark_png'), patch.object(sleep, 'generate_space_ambient'), patch.object(sleep, 'create_part_overlay_png'), patch.object(sleep, 'get_media_duration', return_value=0.8), patch.object(sleep, 'run_cmd'), patch.object(sleep, 'fetch_nasa_media') as fetch, patch.object(sleep, 'create_part_visual_loop') as render:
                sleep._render_scheduled_parts('ffmpeg', [('Moon', 'moon', work / 'voice.mp3', 4.0)], work, work, work / 'out.mp4', visual_seconds=2.0, resume=True)
            fetch.assert_not_called()
            render.assert_not_called()


if __name__ == '__main__':
    unittest.main()
