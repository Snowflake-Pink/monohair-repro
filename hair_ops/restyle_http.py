"""HTTP routes of the restyle planning and film jobs (hair_ops.restyle_jobs); videos are served with byte ranges."""
import re

PREFIX = '/api/restyle'
JOB = r'([a-f0-9]{32})'
TYPES = {'.mp4': 'video/mp4', '.json': 'application/json; charset=utf-8', '.jpg': 'image/jpeg', '.bin': 'application/octet-stream'}


def post(handler, path, body):
    jobs = handler.server.backend.restyle
    if path == PREFIX + '/plans':
        handler.response(202, jobs.create_plan(body)); return True
    if path == PREFIX + '/films':
        handler.response(202, jobs.create_film(body)); return True
    if path == PREFIX + '/demo-density':
        handler.response(200, jobs.prepare_dense_demo(body)); return True
    if path == PREFIX + '/tracks':
        handler.response(202, jobs.create_track(body)); return True
    match = re.fullmatch(PREFIX + '/jobs/' + JOB + '/cancel', path)
    if match:
        if body != {}:
            raise ValueError('expected empty JSON object')
        handler.response(200, jobs.cancel(match[1])); return True
    return False


def get(handler, path):
    jobs = handler.server.backend.restyle
    if path == PREFIX + '/capabilities':
        handler.response(200, jobs.capabilities()); return True
    if path == PREFIX + '/jobs':
        handler.response(200, {'jobs': jobs.history()}); return True
    if path == PREFIX + '/demos':
        handler.response(200, {'demos': jobs.demos()}); return True
    match = re.fullmatch(PREFIX + '/jobs/' + JOB, path)
    if match:
        handler.response(200, jobs.snapshot(match[1])); return True
    match = re.fullmatch('/restyle/' + JOB + r'/dense/(track\.json|track\.bin|bust\.jpg)', path)
    if match:
        send(handler, jobs.dense_artifact(match[1], match[2])); return True
    match = re.fullmatch('/restyle/' + JOB + r'/([A-Za-z0-9_.-]{1,64})', path)
    if match:
        send(handler, jobs.artifact(match[1], match[2])); return True
    return False


def send(handler, file):
    """The whole file, or the one byte range a video element asks for when it seeks."""
    size = file.stat().st_size
    start, end, partial = 0, size - 1, False
    wanted = re.fullmatch(r'bytes=(\d*)-(\d*)', handler.headers.get('Range', '') or '')
    if wanted and size and (wanted[1] or wanted[2]):
        if wanted[1]:
            start, end = int(wanted[1]), min(int(wanted[2]) if wanted[2] else size - 1, size - 1)
        else:
            start, end = max(size - int(wanted[2]), 0), size - 1
        if start > end:
            handler.send_response(416); handler.send_header('Content-Range', f'bytes */{size}'); handler.end_headers(); return
        partial = True
    handler.send_response(206 if partial else 200)
    handler.send_header('Content-Type', TYPES.get(file.suffix, 'application/octet-stream'))
    handler.send_header('Accept-Ranges', 'bytes')
    handler.send_header('Content-Length', str(end - start + 1))
    if partial:
        handler.send_header('Content-Range', f'bytes {start}-{end}/{size}')
    handler.send_header('Cache-Control', 'no-store')
    handler.send_header('X-Content-Type-Options', 'nosniff')
    handler.end_headers()
    if handler.command == 'HEAD':
        return
    with file.open('rb') as stream:
        stream.seek(start)
        left = end - start + 1
        while left > 0:
            chunk = stream.read(min(1024 ** 2, left))
            if not chunk:
                break
            handler.wfile.write(chunk)
            left -= len(chunk)
