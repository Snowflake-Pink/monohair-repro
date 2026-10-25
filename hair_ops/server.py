"""Local-only C workbench; plans run on complete assets in one worker."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import threading
from urllib.parse import unquote, urlsplit
import uuid
import webbrowser

from . import io
from .pipeline import apply_plan
from .plan import validate_plan
from .preview import build_process_preview

WEB = Path(__file__).with_name("web")


class Backend:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.output = self.root / "runs/operations"
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="hair-operations")
        self.lock = threading.RLock()
        self.jobs = {}
        self.assets = {}
        for config in sorted((self.root / "assets").glob("*/asset.json")):
            value = io.read_json(config); asset_id = value.get("asset_id")
            if isinstance(asset_id, str) and re.fullmatch(r"[A-Za-z0-9_-]+", asset_id):
                self.assets[asset_id] = config

    def close(self):
        self.worker.shutdown(wait=True, cancel_futures=False)

    def catalog(self):
        presets = []
        folder = self.root / "examples/operations"
        for path in sorted(folder.glob("*.json")):
            if path.name == "calibration_example.json": continue
            value = io.read_json(path)
            if "operations" in value:
                presets.append({"id": path.stem, "plan": value})
        history = []
        if self.output.is_dir():
            for path in sorted(self.output.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True)[:100]:
                if not path.is_dir() or not re.fullmatch(r"[A-Za-z0-9_-]+", path.name): continue
                try:
                    manifest = io.read_json(path / "manifest.json")
                    if manifest.get("status") == "ready" and io.read_json(path / "verification.json").get("passed") is True:
                        history.append({"id": path.name, "asset_id": manifest["asset_id"], "created_at": manifest["created_at"],
                                        "operations": [{k: op[k] for k in ("id", "type", "changed_strands")} for op in manifest["operations"]],
                                        "total_strands": manifest["total_strands"]})
                except (ValueError, OSError, KeyError): pass
        return {"assets": list(self.assets), "presets": presets, "history": history, "model_calls": 0}

    def folder(self, run_id):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", run_id): raise ValueError("invalid result ID")
        folder = io.inside(self.output, run_id)
        if not folder.is_dir(): raise FileNotFoundError(run_id)
        return folder

    def submit(self, body):
        if not isinstance(body, dict) or set(body) != {"asset_id", "plan"} or body["asset_id"] not in self.assets:
            raise ValueError("choose an installed asset and provide an operation plan")
        plan = validate_plan(body["plan"])
        if plan["asset_id"] != body["asset_id"]: raise ValueError("asset and plan differ")
        # Local CLI handles explicit auxiliary files. The browser accepts only
        # numeric/selection plans, never arbitrary server-side paths.
        if any(any(k in op for k in ("calibration_file", "length_map")) for op in plan["operations"]):
            raise ValueError("网页方案不接受文件路径；长度图和标定文件请通过 CLI 使用")
        with self.lock:
            if any(job["status"] in ("queued", "running") for job in self.jobs.values()):
                raise ValueError("已有完整资产计算正在运行，请等待完成")
            job_id = uuid.uuid4().hex
            self.jobs[job_id] = {"status": "queued", "progress": 0., "message": "等待完整资产计算", "id": job_id}
        def run():
            def update(value):
                with self.lock: self.jobs[job_id].update(value)
            update({"status": "running"})
            try:
                update({'message': '正在生成本次方案的剪烫过程预览', 'progress': .02})
                preview = build_process_preview(self.assets[body['asset_id']], plan, self.output / ('_preview_' + job_id), root=self.root)
                update({'preview_run_id': preview['id'], 'message': '过程预览已就绪，完整发丝计算继续进行', 'progress': .12})
                def full_progress(value):
                    update({**value, 'progress': .12 + .88 * value['progress']})
                result = apply_plan(self.assets[body["asset_id"]], plan, self.output / job_id, root=self.root, progress=full_progress)
                update({"status": "completed", "progress": 1., "message": "操作及校验完成", "run_id": job_id,
                        "result": {k: result[k] for k in ("total_strands", "changed_length_strands", "operations", "elapsed_seconds")}})
            except Exception as exc:
                update({"status": "failed", "error": f"{type(exc).__name__}: {exc}", "message": str(exc)})
        self.worker.submit(run)
        return {"job_id": job_id}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, address, backend):
        if address[0] != "127.0.0.1": raise ValueError("loopback binding required")
        super().__init__(address, Handler); self.backend = backend


class Handler(BaseHTTPRequestHandler):
    server_version = "HairOperationsLocal/1.0"
    def log_message(self, fmt, *args):
        if args and str(args[0]).startswith("GET /api/jobs/"): return
        super().log_message(fmt, *args)

    def local(self):
        allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        return (self.headers.get("Host") in allowed and self.headers.get("Origin") in (None, *["http://"+x for x in allowed])
                and self.headers.get("Sec-Fetch-Site") != "cross-site")

    def response(self, code, value):
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw))); self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD": self.wfile.write(raw)

    def do_POST(self):
        if not self.local(): return self.response(403, {"error": "只允许本机同源请求"})
        try:
            if self.headers.get("Transfer-Encoding") or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                raise ValueError("expected JSON with a fixed content length")
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536: raise ValueError("request must contain 1–65536 bytes")
            body = json.loads(self.rfile.read(length), parse_constant=lambda x: (_ for _ in ()).throw(ValueError("nonfinite JSON")))
            if urlsplit(self.path).path != "/api/run": return self.response(404, {"error": "unknown endpoint"})
            self.response(202, self.server.backend.submit(body))
        except (ValueError, KeyError, TypeError, UnicodeError) as exc: self.response(400, {"error": str(exc)})

    def do_HEAD(self): self.do_GET()

    def do_GET(self):
        if not self.local(): return self.response(403, {"error": "只允许本机同源请求"})
        try:
            path = unquote(urlsplit(self.path).path)
            if "\\" in path or "\0" in path or ".." in path.split("/"): raise ValueError("invalid path")
            if path == "/api/health": return self.response(200, {"status": "ready", "model_calls": 0})
            if path == "/api/catalog": return self.response(200, self.server.backend.catalog())
            if re.fullmatch(r"/api/jobs/[a-f0-9]{32}", path):
                with self.server.backend.lock: value = dict(self.server.backend.jobs[path.rsplit("/", 1)[1]])
                return self.response(200, value)
            if path.startswith("/runs/"):
                parts = path.split("/")
                if len(parts) != 4: raise ValueError("invalid bundle path")
                folder = self.server.backend.folder(parts[2]); name = parts[3]
                allowed = {"manifest.json", "plan.json", "preview.json", "preview.bin", "verification.json", "current.hair", "rest.hair", "length_map.npz", "rod_state.npz", "material.json", "comparison.png"}
                if name not in allowed: raise ValueError("file is not an exported bundle artifact")
                file = io.inside(folder, name)
            else:
                file = io.inside(WEB, path.lstrip("/") or "index.html")
            if not file.is_file(): raise FileNotFoundError(file.name)
            types = {".html":"text/html; charset=utf-8", ".js":"text/javascript; charset=utf-8", ".mjs":"text/javascript; charset=utf-8", ".css":"text/css; charset=utf-8", ".json":"application/json; charset=utf-8", ".png":"image/png"}
            self.send_response(200); self.send_header("Content-Type", types.get(file.suffix,"application/octet-stream"))
            self.send_header("Content-Length", str(file.stat().st_size)); self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            if urlsplit(self.path).query == "download=1": self.send_header("Content-Disposition", f'attachment; filename="{file.name}"')
            self.end_headers()
            if self.command != "HEAD":
                with file.open("rb") as stream:
                    for block in iter(lambda: stream.read(1024*1024), b""): self.wfile.write(block)
        except (ValueError, KeyError, FileNotFoundError, NotADirectoryError): self.response(404, {"error": "资源不存在"})
        except (BrokenPipeError, ConnectionResetError): pass


def serve(root, port=8770, open_browser=False):
    backend = Backend(root)
    try:
        server = Server(("127.0.0.1", port), backend)
    except BaseException:
        backend.close(); raise
    url = f"http://127.0.0.1:{server.server_port}/"
    print("C 剪烫操作工作台：" + url, flush=True)
    if open_browser: webbrowser.open(url)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close(); backend.close()
