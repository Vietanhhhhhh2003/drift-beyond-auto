"""Publish a verified replacement, then unlist the superseded upload."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

from googleapiclient.http import MediaFileUpload

from drift_beyond.infrastructure.youtube import get_youtube_service, parse_meta_file
from drift_beyond.paths import PROJECT_ROOT


def replace_upload(video: Path, original_id: str, state_path: Path) -> str:
    """Resume from saved state; keep the original public until its replacement works."""
    service = get_youtube_service(PROJECT_ROOT / 'client_secrets.json', PROJECT_ROOT / 'youtube_token.json')
    original = service.videos().list(part='snippet,status', id=original_id).execute()['items'][0]
    preserved_status = {
        'license': original['status'].get('license', 'youtube'),
        'embeddable': original['status'].get('embeddable', True),
        'publicStatsViewable': original['status'].get('publicStatsViewable', True),
        'selfDeclaredMadeForKids': original['status'].get('selfDeclaredMadeForKids', False),
    }
    state = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {'original_id': original_id}
    if state['original_id'] != original_id:
        raise ValueError('Repair state belongs to another video')
    state_path.parent.mkdir(parents=True, exist_ok=True)

    def save():
        state_path.write_text(json.dumps(state, indent=2), encoding='utf-8')

    if not state.get('replacement_id'):
        title, description, tags = parse_meta_file(video.with_name(video.stem + '_youtube_meta.txt'))
        if 'ko-fi.com/driftbeyond' not in description:
            description += '\n\nSupport Drift Beyond: https://ko-fi.com/driftbeyond'
        request = service.videos().insert(
            part='snippet,status',
            body={'snippet': {'title': title, 'description': description, 'tags': tags,
                              'categoryId': original['snippet'].get('categoryId', '28'),
                              'defaultLanguage': 'en', 'defaultAudioLanguage': 'en'},
                  'status': {'privacyStatus': 'unlisted', 'selfDeclaredMadeForKids': False}},
            media_body=MediaFileUpload(str(video), mimetype='video/mp4', resumable=True, chunksize=8 * 1024 * 1024),
        )
        response = None
        while response is None:
            progress, response = request.next_chunk(num_retries=5)
            if progress:
                print(f'Upload: {progress.progress():.0%}', flush=True)
        state['replacement_id'] = response['id']
        state['stage'] = 'uploaded'
        save()
    replacement = state['replacement_id']
    if not state.get('thumbnail_uploaded'):
        thumb = video.with_name(video.stem + '_thumbnail.jpg')
        if thumb.exists():
            service.thumbnails().set(videoId=replacement, media_body=MediaFileUpload(str(thumb), mimetype='image/jpeg')).execute()
        state['thumbnail_uploaded'] = True
        save()
    deadline = time.monotonic() + 1800
    while True:
        details = service.videos().list(part='status,processingDetails,contentDetails', id=replacement).execute()['items'][0]
        processing = details.get('processingDetails', {}).get('processingStatus')
        uploaded = details['status'].get('uploadStatus')
        print('YouTube processing:', processing, uploaded, flush=True)
        if processing == 'succeeded' or uploaded == 'processed':
            break
        if processing in ('failed', 'terminated') or uploaded in ('failed', 'rejected', 'deleted'):
            raise RuntimeError(f'Replacement failed processing: {details}')
        if time.monotonic() > deadline:
            raise TimeoutError('Replacement is still processing; original remains public')
        time.sleep(20)
    service.videos().update(part='status', body={'id': replacement, 'status': {**preserved_status, 'privacyStatus': 'public'}}).execute()
    state['stage'] = 'replacement_public'
    save()
    service.videos().update(part='status', body={'id': original_id, 'status': {**preserved_status, 'privacyStatus': 'unlisted'}}).execute()
    state['stage'] = 'complete'
    save()
    print(f'REPLACEMENT_PUBLIC https://youtu.be/{replacement}', flush=True)
    print(f'ORIGINAL_UNLISTED https://youtu.be/{original_id}', flush=True)
    return replacement


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--video', type=Path, required=True)
    parser.add_argument('--original-id', required=True)
    parser.add_argument('--state', type=Path, required=True)
    args = parser.parse_args()
    if not args.video.is_file():
        raise FileNotFoundError(args.video)
    replace_upload(args.video, args.original_id, args.state)


if __name__ == '__main__':
    main()
