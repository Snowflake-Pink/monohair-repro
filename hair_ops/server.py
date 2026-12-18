"""Local-only C workbench; plans run on complete assets in one worker."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import threading
from urllib.parse import unquote, urlsplit
import uuid
import webbrowser

from . import io
from .pipeline import apply_plan
from .plan import validate_plan
from .preview import build_process_preview, build_source_preview
from .reconstruction_jobs import ReconstructionJobs
from . import reconstruction_http
from .head_review import HeadReviews
from . import head_review_http
from .restyle_jobs import RestyleJobs
from . import restyle_http

WEB = Path(__file__).with_name("web")
WORKBENCH_PREVIEW = {"preview_strands": 12000, "point_limit": 32}


def full_preview_options(plan):
    return {"preview_strands": None, "point_limit": max(4, min(16, 96 // (len(plan["operations"]) + 1)))}


class Backend:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.output = self.root / "runs/operations"
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="hair-operations")
        self.lock = threading.RLock()
        self.jobs = {}
        self.source_cache = {}
        self.result_preview_cache = {}
        self.assets = {}
        for config in sorted((self.root / "assets").glob("*/asset.json")):
            value = io.read_json(config); asset_id = value.get("asset_id")
            reconstruction_id = value.get('head_adapter', {}).get('reconstruction_job_id')
            if reconstruction_id:
                state_file = self.root / 'runs/reconstruction' / reconstruction_id / 'state.json'
                if not state_file.is_file() or io.read_json(state_file).get('status') != 'completed':
                    continue
                if value.get('head_adapter', {}).get('review_confirmed'):
                    review_file=state_file.with_name('review.json')
                    if not review_file.is_file() or not any(r.get('accepted_asset_id')==asset_id for r in io.read_json(review_file).get('revisions',[])):
                        continue
            if isinstance(asset_id, str) and re.fullmatch(r"[A-Za-z0-9_-]+", asset_id):
                self.assets[asset_id] = config
        self.reconstruction = ReconstructionJobs(self.root, publish=self.publish_head)
        self.head_reviews = HeadReviews(self.reconstruction, publish=self.publish_head)
        self.restyle = RestyleJobs(self.root, assets=lambda: dict(self.assets),
                                   validate_plan_for_browser=lambda asset_id, plan: self.validate({"asset_id": asset_id, "plan": plan})["plan"])

    def publish_head(self, result):
        """Discover only a fully written, validated reconstruction asset."""
        asset_id = result['asset_id']
        if not re.fullmatch(r'[A-Za-z0-9_-]+', asset_id):
            raise ValueError('invalid reconstructed asset ID')
        directory = Path(result['asset_directory']).resolve()
        destination = self.root / 'assets' / asset_id
        if result.get('already_installed') is True and directory == destination:
            config=destination/'asset.json';value=io.read_json(config)
            if value.get('asset_id')!=asset_id or not value.get('head_adapter',{}).get('reconstruction_verified'):
                raise ValueError('已安装人物的来源声明不一致')
            self.source_fingerprint(config)
            with self.lock:self.assets[asset_id]=config
            return
        if not directory.is_relative_to(self.root / 'runs/reconstruction'):
            raise ValueError('reconstructed asset must originate in its task directory')
        value = io.read_json(directory / 'asset.json')
        if value.get('asset_id') != asset_id or not value.get('head_adapter', {}).get('reconstruction_verified'):
            raise ValueError('reconstruction asset has not passed validation')
        if destination.exists():
            raise ValueError('preserving existing head asset')
        destination.parent.mkdir(parents=True, exist_ok=True)
        directory.rename(destination)
        config = destination / 'asset.json'
        try:
            self.source_fingerprint(config)
            with self.lock:
                self.assets[asset_id] = config
        except BaseException:
            destination.rename(directory)
            raise

    def close(self):
        self.restyle.close()
        self.head_reviews.close()
        self.reconstruction.close()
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
            folders = (path for path in self.output.iterdir() if path.is_dir()
                       and not path.name.startswith(("_preview_", "_plan_", "_source_")) and re.fullmatch(r"[A-Za-z0-9_-]+", path.name))
            for path in sorted(folders, key=lambda x: x.stat().st_mtime, reverse=True)[:100]:
                try:
                    manifest = io.read_json(path / "manifest.json")
                    if manifest.get("status") == "ready" and io.read_json(path / "verification.json").get("passed") is True:
                        history.append({"id": path.name, "asset_id": manifest["asset_id"], "created_at": manifest["created_at"],
                                        "operations": [{k: op[k] for k in ("id", "type", "changed_strands")} for op in manifest["operations"]],
                                        "total_strands": manifest["total_strands"]})
                except (ValueError, OSError, KeyError): pass
        names = {key: io.read_json(path).get('description', key) for key, path in self.assets.items()}
        ready = {}
        for key, config_path in self.assets.items():
            config = io.read_json(config_path)
            ready[key] = all(isinstance(config.get(field), str) and bool(config[field])
                             and (self.root / config[field]).resolve().is_file()
                             for field in ("hair_path", "bust_path"))
        return {"asset_ready": ready, "assets": list(self.assets), "asset_names": names, "presets": presets, "history": history, "model_calls": 0}

    def folder(self, run_id):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", run_id): raise ValueError("invalid result ID")
        folder = io.inside(self.output, run_id)
        if not folder.is_dir(): raise FileNotFoundError(run_id)
        return folder

    def validate(self, body):
        """Validate a browser draft without scheduling or creating any files."""
        if (not isinstance(body, dict) or set(body) != {"asset_id", "plan"}
                or not isinstance(body["asset_id"], str) or body["asset_id"] not in self.assets):
            raise ValueError("choose an installed asset and provide an operation plan")
        plan = validate_plan(copy.deepcopy(body["plan"]))
        if plan["asset_id"] != body["asset_id"]: raise ValueError("asset and plan differ")
        # Local CLI handles explicit auxiliary files. The browser accepts only
        # numeric/selection plans, never arbitrary server-side paths.
        if any(any(k in op for k in ("calibration_file", "length_map")) for op in plan["operations"]):
            raise ValueError("网页方案不接受文件路径；长度图和标定文件请通过 CLI 使用")
        return {"valid": True, "plan": plan}

    def export_plan(self, body):
        """Save one independently validated plan without scheduling geometry."""
        plan = self.validate(body)["plan"]
        run_id = "_plan_" + uuid.uuid4().hex
        folder = self.output / run_id
        folder.mkdir(parents=True, exist_ok=False)
        io.save_json(folder / "plan.json", plan)
        return {"url": f"/runs/{run_id}/plan.json?download=1", "filename": plan["asset_id"] + "-diy.json"}

    def source_fingerprint(self, asset_config):
        """Content fingerprints include the declaration and every geometry input."""
        config = io.read_json(asset_config)
        paths = [asset_config]
        for key in ("hair_path", "bust_path", "scalp_path", "bust_texture_path"):
            if key in config:
                path = Path(config[key])
                paths.append(path.resolve() if path.is_absolute() else (self.root / path).resolve())
        return tuple((str(path), io.digest(path)) for path in paths)

    def submit_source(self, body):
        """Read the input for DIY picking; never execute an operation or create a result."""
        if (not isinstance(body, dict) or not set(body) <= {"asset_id", "all_strands"}
                or not isinstance(body.get("asset_id"), str) or body["asset_id"] not in self.assets
                or not isinstance(body.get("all_strands", False), bool)):
            raise ValueError("choose an installed asset")
        asset_id = body["asset_id"]
        full = body.get("all_strands", False)
        cache_key = (asset_id, full)
        options = {"preview_strands": None, "point_limit": 20} if full else WORKBENCH_PREVIEW
        asset_config = self.assets[asset_id]
        try:
            fingerprint = self.source_fingerprint(asset_config)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise ValueError("原始模型文件不可用，请检查已安装的资产。") from exc
        with self.lock:
            cached = self.source_cache.get(cache_key)
            if cached and cached["fingerprint"] == fingerprint:
                job = self.jobs[cached["job_id"]]
                folder = self.output / job["preview_run_id"]
                if all((folder / name).is_file() for name in ("preview.json", "preview.bin")):
                    return {"job_id": job["id"], "kind": "source", "preview_only": True}
            if any(job["status"] in ("queued", "running") for job in self.jobs.values()):
                raise ValueError("已有预览或完整资产计算正在运行，请等待完成")
            job_id = uuid.uuid4().hex
            self.jobs[job_id] = {"status": "queued", "progress": 0., "message": "正在读取原始模型",
                                 "id": job_id, "kind": "source", "preview_only": True, "source_only": True}

        def run():
            def update(value):
                with self.lock: self.jobs[job_id].update(value)
            update({"status": "running"})
            try:
                preview = build_source_preview(asset_config, self.output / ("_source_" + job_id),
                                               root=self.root, **options)
                if self.source_fingerprint(asset_config) != fingerprint:
                    raise ValueError("读取期间原始模型发生变化，请重新打开原始模型。")
                if io.read_json(self.output / preview["id"] / "preview.json").get("asset_id") != asset_id:
                    raise ValueError("原始模型声明的资产发生变化，请重新启动工作台。")
                with self.lock:
                    update({"status": "completed", "progress": 1., "preview_run_id": preview["id"],
                            "message": "原始模型已就绪；尚未执行剪烫或全量验收",
                            "result": {k: preview[k] for k in ("displayed_strands", "total_strands")}})
                    self.source_cache[cache_key] = {"fingerprint": fingerprint, "job_id": job_id}
            except Exception as exc:
                update({"status": "failed", "error": f"{type(exc).__name__}: {exc}", "message": str(exc)})

        self.worker.submit(run)
        return {"job_id": job_id, "kind": "source", "preview_only": True}

    def submit(self, body, *, preview_only=False):
        plan = self.validate(body)["plan"]
        asset_config = self.assets[body["asset_id"]]
        kind = "preview" if preview_only else "full"
        with self.lock:
            if any(job["status"] in ("queued", "running") for job in self.jobs.values()):
                raise ValueError("已有预览或完整资产计算正在运行，请等待完成")
            job_id = uuid.uuid4().hex
            self.jobs[job_id] = {"status": "queued", "progress": 0.,
                                 "message": "等待发型预览" if preview_only else "等待完整资产计算",
                                 "id": job_id, "kind": kind, "preview_only": preview_only}
        def run():
            def update(value):
                with self.lock: self.jobs[job_id].update(value)
            update({"status": "running"})
            try:
                update({'message': '正在生成本次方案的剪烫过程预览', 'progress': .02})
                options = full_preview_options(plan)
                if preview_only:
                    preview = build_process_preview(asset_config, plan, self.output / ('_preview_' + job_id),
                                                    root=self.root, **options)
                    update({"status": "completed", "progress": 1., "preview_run_id": preview["id"],
                            "message": "全发丝预览已完成，可查看效果。完整产物尚未导出。",
                            "result": {k: preview[k] for k in ("displayed_strands", "total_strands")}})
                    return
                def publish_preview(folder):
                    # Share the finished display data while the verified result still exports.
                    preview_folder = self.output / ('_preview_' + job_id)
                    try:
                        preview_folder.mkdir()
                        for name in ("preview.bin", "preview.json", "plan.json"):
                            os.link(folder / name, preview_folder / name)
                    except OSError:
                        return
                    update({'preview_run_id': preview_folder.name})
                result = apply_plan(asset_config, plan, self.output / job_id, root=self.root,
                                    progress=update, preview_ready=publish_preview, **options)
                update({"status": "completed", "progress": 1., "message": "操作及校验完成", "run_id": job_id,
                        "result": {k: result[k] for k in ("total_strands", "changed_length_strands", "operations", "elapsed_seconds")}})
            except Exception as exc:
                update({"status": "failed", "error": f"{type(exc).__name__}: {exc}", "message": str(exc)})
        self.worker.submit(run)
        return {"job_id": job_id, "kind": kind, "preview_only": preview_only}

    def submit_result_preview(self, body):
        """Recreate the full viewport data for an older result with a sampled display bundle."""
        if not isinstance(body, dict) or set(body) != {"run_id"} or not isinstance(body["run_id"], str):
            raise ValueError("请选择本机的完整结果。")
        folder = self.folder(body["run_id"])
        manifest = io.read_json(folder / "manifest.json")
        plan_path = folder / "plan.json"
        if (manifest.get("status") != "ready" or
                io.read_json(folder / "verification.json").get("passed") is not True or
                io.digest(plan_path) != manifest.get("files", {}).get("plan.json", {}).get("sha256")):
            raise ValueError("这份完整结果无法用于重建显示数据。")
        asset_id = manifest["asset_id"]
        config = self.assets.get(asset_id)
        if config is None:
            raise ValueError("请先安装这份历史结果使用的原始资产。")
        current = sorted(digest for _, digest in self.source_fingerprint(config))
        original = sorted(record["sha256"] for record in manifest["inputs"].values())
        if current != original:
            raise ValueError("历史结果的原始资产已变化，无法重建与结果匹配的全发丝显示。")
        with self.lock:
            cached = self.result_preview_cache.get(folder.name)
            if cached:
                job = self.jobs[cached["job_id"]]
                if job["status"] in ("queued", "running") or (job["status"] == "completed" and
                        (self.output / job["preview_run_id"] / "preview.bin").is_file()):
                    return cached
            response = self.submit({"asset_id": asset_id, "plan": io.read_json(plan_path)}, preview_only=True)
            self.result_preview_cache[folder.name] = response
            return response


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # The workbench page imports ~50 ES modules at once; the socketserver default backlog of 5 resets some of them.
    request_queue_size = 128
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
            route = urlsplit(self.path).path
            if head_review_http.post(self, route, body): return
            if reconstruction_http.post(self, route, body): return
            if restyle_http.post(self, route, body): return
            if route == "/api/source-preview": return self.response(202, self.server.backend.submit_source(body))
            if route == "/api/result-preview": return self.response(202, self.server.backend.submit_result_preview(body))
            if route == "/api/validate": return self.response(200, self.server.backend.validate(body))
            if route == "/api/export-plan":
                try:
                    return self.response(200, self.server.backend.export_plan(body))
                except OSError:
                    return self.response(500, {"error": "无法保存导出的方案，请检查本机磁盘空间与目录权限。"})
            if route not in ("/api/run", "/api/preview"): return self.response(404, {"error": "unknown endpoint"})
            self.response(202, self.server.backend.submit(body, preview_only=route == "/api/preview"))
        except FileNotFoundError: self.response(404, {"error": "任务或文件不存在"})
        except (ValueError, KeyError, TypeError, UnicodeError, OSError) as exc: self.response(400, {"error": str(exc)})

    def do_PUT(self): reconstruction_http.put(self)

    def do_HEAD(self): self.do_GET()

    def do_GET(self):
        if not self.local(): return self.response(403, {"error": "只允许本机同源请求"})
        try:
            path = unquote(urlsplit(self.path).path)
            if "\\" in path or "\0" in path or ".." in path.split("/"): raise ValueError("invalid path")
            if head_review_http.get(self, path): return
            if reconstruction_http.get(self, path): return
            if restyle_http.get(self, path): return
            if path == "/api/health": return self.response(200, {"status": "ready", "model_calls": 0})
            if path == "/api/catalog": return self.response(200, self.server.backend.catalog())
            if re.fullmatch(r"/api/jobs/[a-f0-9]{32}", path):
                with self.server.backend.lock: value = dict(self.server.backend.jobs[path.rsplit("/", 1)[1]])
                return self.response(200, value)
            if path.startswith("/runs/"):
                parts = path.split("/")
                if len(parts) != 4: raise ValueError("invalid bundle path")
                folder = self.server.backend.folder(parts[2]); name = parts[3]
                allowed = {"manifest.json", "plan.json", "preview.json", "preview.bin", "verification.json", "current.hair", "rest.hair", "length_map.npz", "rod_state.npz", "material.json", "strand_colors.npz", "comparison.png"}
                if parts[2].startswith("_preview_"):
                    allowed = {"plan.json", "preview.json", "preview.bin"}
                elif parts[2].startswith("_plan_"):
                    allowed = {"plan.json"}
                elif parts[2].startswith("_source_"):
                    allowed = {"preview.json", "preview.bin"}
                if name not in allowed: raise ValueError("file is not an exported bundle artifact")
                if (not parts[2].startswith(("_preview_", "_source_"))
                        and name not in {"plan.json", "manifest.json", "verification.json"}):
                    manifest = io.read_json(folder / "manifest.json")
                    verification = io.read_json(folder / "verification.json")
                    if (not isinstance(manifest, dict) or manifest.get("status") != "ready"
                            or not isinstance(verification, dict) or verification.get("passed") is not True):
                        raise ValueError("complete bundle artifacts require a ready, independently checked result")
                file = io.inside(folder, name)
            else:
                file = io.inside(WEB, path.lstrip("/") or "index.html")
            if not file.is_file(): raise FileNotFoundError(file.name)
            types = {".html":"text/html; charset=utf-8", ".js":"text/javascript; charset=utf-8", ".mjs":"text/javascript; charset=utf-8", ".css":"text/css; charset=utf-8", ".json":"application/json; charset=utf-8", ".png":"image/png"}
            self.send_response(200); self.send_header("Content-Type", types.get(file.suffix,"application/octet-stream"))
            self.send_header("Content-Length", str(file.stat().st_size)); self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            if urlsplit(self.path).query == "download=1":
                download_name = file.name
                if path.startswith("/runs/_plan_") and file.name == "plan.json":
                    asset_id = io.read_json(file).get("asset_id")
                    if isinstance(asset_id, str) and re.fullmatch(r"[A-Za-z0-9_-]+", asset_id):
                        download_name = asset_id + "-diy.json"
                self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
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
