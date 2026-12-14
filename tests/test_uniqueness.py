import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from PIL import Image, ImageDraw

from drift_beyond.infrastructure import media
from drift_beyond.application.duplicates import check_episode_uniqueness


class UniquenessTests(unittest.TestCase):
    def test_nasa_search_uses_results_beyond_first_thirty(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            ids = {f'asset-{i}' for i in range(30)}
            fresh = cache / f'nasa_{media._slug_hash("asset-30")}.jpg'
            fresh.write_bytes(b'x' * 20000)
            session = MagicMock()
            response = session.get.return_value
            response.status_code = 200
            response.json.return_value = {'collection': {'items': [{'data': [{'nasa_id': f'asset-{i}'}]} for i in range(31)]}}
            with patch.object(media, '_pick_asset_url', return_value='https://example.invalid/photo.jpg'):
                selected = media._fetch_nasa_only('test result beyond thirty', 'image', cache, ids, cache / 'used.json', False, session)
            self.assertEqual(selected, (fresh, 'image'))
            self.assertIn('asset-30', ids)

    def test_resized_copy_has_same_visual_signature(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            photo = Image.new('RGB', (320, 240), 'navy')
            ImageDraw.Draw(photo).ellipse((55, 45, 175, 190), fill='white')
            photo.save(cache / 'original.png')
            photo.resize((640, 480)).save(cache / 'resized.png')
            signature = media.image_signature(cache / 'original.png')
            resized = media.image_signature(cache / 'resized.png')
            self.assertTrue(media.similar_image(resized, {signature}))

    def test_history_loaded_even_with_explicit_empty_set(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            (cache / 'used_nasa_ids.json').write_text('["old-id"]')
            asset = cache / 'new.jpg'
            asset.write_bytes(b'new photo')
            def provider(query, kind, folder, ids, record):
                self.assertIn('old-id', ids)
                ids.add('new-id')
                return asset, 'image'
            with patch.object(media, '_fetch_media_candidate', side_effect=provider):
                media.fetch_nasa_media('moon', 'image', cache, used_ids=set(), strict=True)
            stored = media.load_used_nasa_ids(cache / 'used_nasa_ids.json')
            self.assertTrue({'old-id', 'new-id', 'file:new.jpg'} <= stored)
            self.assertTrue(any(i.startswith('sha256:') for i in stored))

    def test_same_bytes_under_new_id_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            first, duplicate, fresh = [cache / n for n in ('first.jpg', 'renamed.jpg', 'fresh.jpg')]
            first.write_bytes(b'same image')
            duplicate.write_bytes(b'same image')
            fresh.write_bytes(b'new image')
            with patch.object(media, '_fetch_media_candidate', return_value=(first, 'image')):
                media.fetch_nasa_media('moon', 'image', cache)
            with patch.object(media, '_fetch_media_candidate', side_effect=[(duplicate, 'image'), (fresh, 'image')]):
                selected, _ = media.fetch_nasa_media('moon', 'image', cache)
            self.assertEqual(selected, fresh)

    def test_strict_render_rejects_generated_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            with patch.object(media, '_fetch_media_candidate', return_value=(cache / 'starfield_fallback.png', 'image')):
                with self.assertRaisesRegex(RuntimeError, 'No unused real'):
                    media.fetch_nasa_media('moon', 'image', cache, strict=True)

    def test_narration_checked_across_short_and_long_archives(self):
        with tempfile.TemporaryDirectory() as temp:
            queue = Path(temp)
            (queue / 'long/done').mkdir(parents=True)
            candidate = queue / 'new.json'
            narration = 'This old scientific sentence contains many distinctive words. Another scientific sentence explains many more unusual details.'
            candidate.write_text(json.dumps({'title': 'New title', 'scenes': [{'narration': narration}]}))
            (queue / 'long/done/old.json').write_text(json.dumps({'title': 'Different title', 'scenes': [{'narration': narration}]}))
            self.assertTrue(any('REPEATED_NARRATION' in i for i in check_episode_uniqueness(candidate, queue)))

    def test_original_episode_archive_is_also_checked(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            queue = root / 'queue'
            queue.mkdir()
            (root / 'episodes').mkdir()
            data = {'title': 'An old documentary title', 'scenes': [{'narration': 'An old scientific narration with many distinctive words.'}]}
            candidate = queue / 'new.json'
            candidate.write_text(json.dumps(data))
            (root / 'episodes/old.json').write_text(json.dumps(data))
            self.assertTrue(any('EXACT_TITLE_DUP' in i for i in check_episode_uniqueness(candidate, queue)))


if __name__ == '__main__':
    unittest.main()
