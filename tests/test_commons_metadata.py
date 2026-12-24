import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from drift_beyond.infrastructure import media


class CommonsMetadataTest(unittest.TestCase):
    def test_skips_malformed_metadata_before_eligible_video(self):
        metadata = [[], None, {}, {"LicenseShortName": []},
                    {"LicenseShortName": {"value": []}},
                    {"LicenseShortName": {"value": "CC BY"}},
                    {"LicenseShortName": {"value": "CC0"}}]
        pages = {
            str(i): {"pageid": i, "index": i, "imageinfo": [{
                "extmetadata": item, "mime": "video/mp4", "url": f"video{i}",
                "descriptionurl": "source", "width": 1280, "height": 720,
                "size": 50000, "duration": 30,
            }]} for i, item in enumerate(metadata)
        }
        cache = {("rings", 0): {"query": {"pages": pages}}}
        expected = (Path("wiki_6.mp4"), "video")
        with (
            patch.dict(media._COMMONS_VIDEO_SEARCH, cache),
            patch.dict(media._NASA_SELECTED_METADATA),
            patch.object(media, "_download_and_register", return_value=expected) as download,
        ):
            result = media._fetch_wikimedia_video(
                "rings", "video", Path("."), set(), Path("registry"), False, Mock()
            )
            self.assertEqual(result, expected)
            download.assert_called_once()
            self.assertEqual(download.call_args.args[1], "video6")
