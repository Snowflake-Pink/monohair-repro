"""Restore the versioned model volumes and verify every payload hash."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import tempfile


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        while block := stream.read(1024 * 1024):
            result.update(block)
    return result.hexdigest()


def restore(destination=None):
    bundle = Path(__file__).resolve().parent
    destination = Path(destination).resolve() if destination else bundle
    archive = json.loads((bundle / 'archive_parts.json').read_text())
    payload = json.loads((bundle / 'payload_manifest.json').read_text())
    expected = {item['path']: item for item in payload['assets']}
    if len(expected) != len(payload['assets']):
        raise ValueError('Duplicate payload paths')
    for name in expected:
        if not (destination / name).resolve().is_relative_to(destination):
            raise ValueError(f'Invalid payload path: {name}')

    with tempfile.TemporaryDirectory(prefix='photo-head-restore-') as temp:
        temp = Path(temp)
        joined = temp / 'models.tar.gz'
        combined = hashlib.sha256()
        with joined.open('wb') as output:
            for part in archive['parts']:
                source = (bundle / part['path']).resolve()
                if not source.is_relative_to(bundle) or not source.is_file():
                    raise ValueError(f'Missing model volume: {part["path"]}')
                if source.stat().st_size != part['bytes'] or digest(source) != part['sha256']:
                    raise ValueError(f'Model volume hash mismatch: {part["path"]}')
                with source.open('rb') as stream:
                    while block := stream.read(1024 * 1024):
                        output.write(block)
                        combined.update(block)
        if joined.stat().st_size != archive['archive_bytes'] or combined.hexdigest() != archive['archive_sha256']:
            raise ValueError('Combined archive hash mismatch')

        stage = temp / 'payload'
        seen = set()
        with tarfile.open(joined, 'r:gz') as source:
            for member in source:
                if not member.isfile() or member.name not in expected or member.name in seen:
                    raise ValueError(f'Unexpected archive entry: {member.name}')
                item = expected[member.name]
                if member.size != item['bytes']:
                    raise ValueError(f'Payload size mismatch: {member.name}')
                target = stage / member.name
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.extractfile(member) as stream, target.open('wb') as output:
                    shutil.copyfileobj(stream, output, 1024 * 1024)
                if digest(target) != item['sha256']:
                    raise ValueError(f'Payload hash mismatch: {member.name}')
                seen.add(member.name)
        if seen != set(expected):
            raise ValueError('Archive is missing payloads')
        for name in expected:
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(stage / name, target)
    print(f'Restored and verified {len(seen)} payloads to {destination}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', type=Path, help='optional separate output directory')
    restore(parser.parse_args().destination)
