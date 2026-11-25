"""Small HTTP bridge; uploads never share the JSON request parser."""
import mimetypes
import re
from urllib.parse import parse_qs, unquote, urlsplit

PREFIX = '/api/reconstruction'
JOB = r'([a-f0-9]{32})'


def post(handler, path, body):
    jobs = handler.server.backend.reconstruction
    if path == PREFIX+'/jobs':
        handler.response(201, jobs.create(body)); return True
    match = re.fullmatch(PREFIX+'/jobs/'+JOB+r'/(start|cancel|retry)', path)
    if match:
        if body != {}:
            raise ValueError('expected empty JSON object')
        result = getattr(jobs, match[2])(match[1])
        handler.response(202 if match[2] == 'start' else 200, result); return True
    return False


def get(handler, path):
    jobs = handler.server.backend.reconstruction
    if path == PREFIX+'/capabilities':
        handler.response(200, jobs.capabilities()); return True
    if path == PREFIX+'/jobs':
        handler.response(200, {'jobs': jobs.history()}); return True
    match = re.fullmatch(PREFIX+'/jobs/'+JOB, path)
    if match:
        after = int(parse_qs(urlsplit(handler.path).query).get('after', ['0'])[0])
        if after < 0:
            raise ValueError('invalid sequence')
        handler.response(200, jobs.snapshot(match[1], after)); return True
    match = re.fullmatch('/reconstruction/'+JOB+r'/([A-Za-z0-9_-]{1,100})', path)
    if match:
        file = jobs.artifact(match[1], match[2])
        handler.send_response(200)
        handler.send_header('Content-Type', mimetypes.guess_type(file.name)[0] or 'application/octet-stream')
        handler.send_header('Content-Length', str(file.stat().st_size))
        handler.send_header('Cache-Control', 'no-store')
        handler.send_header('X-Content-Type-Options', 'nosniff')
        handler.end_headers()
        if handler.command != 'HEAD':
            with file.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024**2), b''):
                    handler.wfile.write(chunk)
        return True
    return False


def put(handler):
    if not handler.local():
        return handler.response(403, {'error': '只允许本机同源请求'})
    try:
        path = urlsplit(handler.path).path
        match = re.fullmatch(PREFIX+'/jobs/'+JOB+r'/videos/(level|high|low)', path)
        if not match:
            return handler.response(404, {'error': 'unknown upload endpoint'})
        if handler.headers.get('Transfer-Encoding') or handler.headers.get('Content-Type', '').split(';')[0] not in {'application/octet-stream', 'video/mp4', 'video/quicktime', 'video/x-m4v'}:
            raise ValueError('expected video bytes with a fixed content length')
        handler.connection.settimeout(120)
        length = int(handler.headers.get('Content-Length', '0'))
        value = handler.server.backend.reconstruction.upload(match[1], match[2], handler.rfile, length,
                    filename=unquote(handler.headers.get('X-Video-Filename', match[2]+'.mov')))
        handler.response(200, value)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
        handler.close_connection = True
        handler.response(400, {'error': str(error)})
