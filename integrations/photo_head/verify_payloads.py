"""Verify that restored model payloads match the committed manifest."""
import hashlib
import json
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    manifest = json.loads((root / 'payload_manifest.json').read_text())
    total = 0
    for item in manifest['assets']:
        path = root / item['path']
        if not path.is_file() or path.stat().st_size != item['bytes']:
            raise SystemExit(f'Missing/incomplete payload: {item["path"]}; run restore_models.py')
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            while block := stream.read(1024 * 1024):
                digest.update(block)
        if digest.hexdigest() != item['sha256']:
            raise SystemExit(f'Payload hash mismatch: {item["path"]}')
        total += item['bytes']
    if total != manifest['total_bytes']:
        raise SystemExit('Manifest total size mismatch')
    print(f'Verified {len(manifest["assets"])} payloads, {total} bytes')


if __name__ == '__main__':
    main()
