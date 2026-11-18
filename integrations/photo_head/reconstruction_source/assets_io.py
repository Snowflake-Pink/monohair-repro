"""Offline-first, pinned upstream download helper."""
import base64
import concurrent.futures
import hashlib
import json
import ssl
import urllib.request
from pathlib import Path


def ensure_assets(root=None):
    root = Path(root or Path(__file__).resolve().parent)
    manifest = json.loads((root / 'assets_manifest.json').read_text())
    try:
        import certifi
        context = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        context = ssl.create_default_context()

    def obtain(item):
        path = root / item['destination']

        def verified(data):
            return hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest() == item['sha']

        if path.exists() and verified(path.read_bytes()):
            return
        request = urllib.request.Request(
            item.get('url', f"https://api.github.com/repos/{item.get('repository', manifest['repository'])}/git/blobs/{item['sha']}"),
            headers={'User-Agent': 'course-face-reconstruction'})
        last_error = None
        for _ in range(3):
            try:
                with urllib.request.urlopen(request, timeout=45, context=context) as stream:
                    payload = stream.read()
                data = payload if 'url' in item else base64.b64decode(json.loads(payload)['content'])
                if not verified(data):
                    raise ValueError(f'Checksum mismatch: {item["path"]}')
                path.parent.mkdir(parents=True, exist_ok=True)
                temporary = path.with_suffix(path.suffix + '.download')
                temporary.write_bytes(data)
                temporary.replace(path)
                print(f'Downloaded and verified: {item["destination"]}', flush=True)
                return
            except Exception as error:
                last_error = error
        raise RuntimeError(f'Could not download {item["path"]}: {last_error}')

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(obtain, manifest['files']))


if __name__ == '__main__':
    ensure_assets()
