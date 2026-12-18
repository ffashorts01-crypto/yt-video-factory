#!/usr/bin/env python3
"""Minimal YouTube Data API v3 uploader (OAuth2 refresh token + resumable upload), pure requests.

Secrets (env): YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN_<CHANNEL_UPPER> or YT_REFRESH_TOKEN.
If they are missing the script prints a notice and exits 0 (build artifacts stay available).
Usage: python3 builder/youtube_upload.py --channel blech_asphalt --ep-dir episodes/blech_asphalt/ep07_x
"""
import os, sys, json, argparse, time
from pathlib import Path
import requests

TOKEN_URL = 'https://oauth2.googleapis.com/token'
UPLOAD_URL = 'https://www.googleapis.com/upload/youtube/v3/videos'
API = 'https://www.googleapis.com/youtube/v3'

def access_token(channel):
    cid, cs = os.environ.get('YT_CLIENT_ID', '').strip(), os.environ.get('YT_CLIENT_SECRET', '').strip()
    rt = os.environ.get('YT_REFRESH_TOKEN_' + channel.upper(), '').strip() or os.environ.get('YT_REFRESH_TOKEN', '').strip()
    if not (cid and cs and rt):
        return None
    r = requests.post(TOKEN_URL, data={'client_id': cid, 'client_secret': cs, 'refresh_token': rt, 'grant_type': 'refresh_token'}, timeout=60)
    if r.status_code != 200:
        raise SystemExit(f'OAuth refresh failed: HTTP {r.status_code} {r.json().get("error", "") if r.headers.get("content-type", "").startswith("application/json") else ""}')
    return r.json()['access_token']

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--channel', default='blech_asphalt'); ap.add_argument('--ep-dir', required=True)
    a = ap.parse_args()
    tok = access_token(a.channel)
    if not tok:
        print(f'YouTube OAuth secrets not configured (YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN_{a.channel.upper()}); skipping upload. Video is in the workflow artifacts / release.')
        return 0
    ep = Path(a.ep_dir); meta = json.loads((ep / 'youtube_metadata.json').read_text())
    video = Path(meta['video']) if Path(meta['video']).exists() else next(ep.glob('ep*_full_1440p.mp4'))
    size = video.stat().st_size
    if size >= 480 * 1024 * 1024: raise SystemExit(f'video too large: {size / 1e6:.1f} MB')
    publish_at = meta.get('publish_at')
    body = {'snippet': {'title': meta['title'][:100], 'description': meta['description'], 'tags': meta.get('tags', []),
                        'categoryId': str(meta.get('category_id', '2')), 'defaultLanguage': meta.get('default_language', 'de'),
                        'defaultAudioLanguage': meta.get('default_language', 'de')},
            'status': {'privacyStatus': 'private' if publish_at else 'public', 'selfDeclaredMadeForKids': False}}
    if publish_at: body['status']['publishAt'] = publish_at
    H = {'Authorization': 'Bearer ' + tok}
    r = requests.post(UPLOAD_URL + '?uploadType=resumable&part=snippet,status', headers={**H, 'Content-Type': 'application/json; charset=UTF-8',
                      'X-Upload-Content-Type': 'video/mp4', 'X-Upload-Content-Length': str(size)}, data=json.dumps(body), timeout=60)
    r.raise_for_status(); loc = r.headers['Location']
    chunk = 64 * 1024 * 1024; pos = 0; vid = None
    with open(video, 'rb') as f:
        while pos < size:
            f.seek(pos); data = f.read(chunk); end = pos + len(data) - 1
            for attempt in range(5):
                try:
                    u = requests.put(loc, headers={**H, 'Content-Length': str(len(data)), 'Content-Range': f'bytes {pos}-{end}/{size}'}, data=data, timeout=600)
                    break
                except requests.RequestException:
                    time.sleep(10 * (attempt + 1))
            else: raise SystemExit('upload failed after retries')
            if u.status_code in (200, 201): vid = u.json()['id']; pos = size
            elif u.status_code == 308:
                rg = u.headers.get('Range'); pos = int(rg.split('-')[1]) + 1 if rg else 0
                print(f'uploaded {pos / size:.0%}', flush=True)
            else: raise SystemExit(f'upload error HTTP {u.status_code}: {u.text[:300]}')
    print('video id', vid, 'https://youtu.be/' + vid)
    thumb = Path(meta.get('thumbnail', ''))
    if not thumb.exists(): thumb = next(ep.glob('thumbnail_ep*.png'), None)
    if thumb:
        t = requests.post(f'https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={vid}', headers={**H, 'Content-Type': 'image/png'}, data=thumb.read_bytes(), timeout=120)
        print('thumbnail', t.status_code)
    pl = meta.get('playlist_id')
    if pl:
        p = requests.post(API + '/playlistItems?part=snippet', headers=H, json={'snippet': {'playlistId': pl, 'resourceId': {'kind': 'youtube#video', 'videoId': vid}}}, timeout=60)
        print('playlist', p.status_code)
    (ep / 'youtube_upload_result.json').write_text(json.dumps({'video_id': vid, 'url': 'https://youtu.be/' + vid, 'publish_at': publish_at}, indent=1))
    return 0

if __name__ == '__main__':
    sys.exit(main())
