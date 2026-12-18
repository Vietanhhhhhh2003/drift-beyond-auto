import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from drift_beyond.application.repair_video import replace_upload
from drift_beyond.infrastructure.runtime_state import RuntimeState


class VideoRepairTests(unittest.TestCase):
    def run_repair(self, processing, folder):
        state = Path(folder) / 'repair.json'
        state.write_text(json.dumps({'original_id': 'original', 'replacement_id': 'replacement', 'thumbnail_uploaded': True}))
        service = MagicMock()
        service.videos.return_value.list.return_value.execute.side_effect = [
            {'items': [{'snippet': {}, 'status': {'privacyStatus': 'public'}}]},
            {'items': [{'status': {'uploadStatus': 'processed' if processing == 'succeeded' else 'failed'}, 'processingDetails': {'processingStatus': processing}}]},
        ]
        return state, service

    def test_original_unlisted_only_after_processed_replacement_is_public(self):
        with tempfile.TemporaryDirectory() as folder:
            state, service = self.run_repair('succeeded', folder)
            with patch('drift_beyond.application.repair_video.get_youtube_service', return_value=service):
                replace_upload(Path(folder) / 'video.mp4', 'original', state)
            calls = service.videos.return_value.update.call_args_list
            self.assertEqual([c.kwargs['body']['id'] for c in calls], ['replacement', 'original'])
            self.assertEqual([c.kwargs['body']['status']['privacyStatus'] for c in calls], ['public', 'unlisted'])
            self.assertTrue(all(c.kwargs['body']['status']['embeddable'] for c in calls))
            self.assertTrue(all(c.kwargs['body']['status']['publicStatsViewable'] for c in calls))
            self.assertEqual(RuntimeState(Path(folder)).read(state)['stage'], 'complete')

    def test_failed_replacement_keeps_original_public(self):
        with tempfile.TemporaryDirectory() as folder:
            state, service = self.run_repair('failed', folder)
            with patch('drift_beyond.application.repair_video.get_youtube_service', return_value=service):
                with self.assertRaisesRegex(RuntimeError, 'failed processing'):
                    replace_upload(Path(folder) / 'video.mp4', 'original', state)
            service.videos.return_value.update.assert_not_called()


if __name__ == '__main__':
    unittest.main()
