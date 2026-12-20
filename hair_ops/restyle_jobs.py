"""Workbench jobs that plan a restyle towards a target hairstyle and film plans as a stylist's procedure.

Two kinds of job, run one at a time in the background (both are CPU-heavy), each in runs/restyle_web/<id>/:

  plan   the target's hairstyle (another installed asset) re-expressed on this head, then the steps that get there:
         `solver` runs hair_ops.restyle (cuts fitted by the planner, styling along the target's flow, dry trim);
         `agent`  runs hair_ops.agent.restyle_env prepare, then Claude Code (claude -p) commits every step through the
                  environment's tools (hair_ops.agent.claude_code, mode restyle); needs the `claude` executable.
         Both write the same files (plan.json, report.json, styled_paths.npz, ...). The summary lists the steps the
         film will show, the comparison with the target, and the part of the plan the browser editor can run (the
         salon cuts and perms; the dry trim needs a server-side length map and the styling is not an operator).
  film   the procedure film (hair_ops.film.restyle_film for a plan job, hair_ops.film for an editor plan), at preview
         or full quality, with a chapter list. Frames are deleted once the video is encoded.
  track  the same procedure as data for the browser's 3D step player (hair_ops.film.track): nothing is rendered, so it
         takes well under a minute. A plan job asked for with "track" writes one into its own folder when it is done.

Every command runs as a subprocess with the data root as its working directory; a job's state is kept in state.json so
finished results survive a restart of the workbench.

Where the work runs (environment of the workbench server):
  HAIR_COMPUTE_PREFIX       prefix for the CPU-heavy commands (solver, prepare, films), e.g.
                            "srun --jobid=<allocation> --overlap -N1 -n1 -c24 --gres=gpu:0"; empty = this machine
  HAIR_FILM_WORKERS         render processes per film (default: the CPUs of the prefix's -c, or of this process, minus one)
  HAIR_AGENT_SERVER_PREFIX  prefix for the agent's tool server (default: the compute prefix with software EGL); Claude Code
                            itself always runs here, since it needs the network

Built-in demos: `python -m hair_ops.restyle_jobs install-demos` turns the finished results listed in
examples/restyle_demos.json (those present on this machine) into read-only completed jobs under demos/restyle/<key>/
(tracked in git: 720p video, chapters, poster, plan, report, precomputed summary; relative paths), so a fresh clone
shows their steps and films without running anything. They are listed by /api/restyle/demos and kept out of the history.
Re-rendering a demo's film needs its full planning result (render_from) and loading it into the editor needs its asset:
`python -m hair_ops.restyle_jobs fetch-demo-data` downloads both from the Hugging Face repo named in the manifest.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import copy
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid

from . import io
from .plan import validate_plan

CODE_ROOT = Path(__file__).resolve().parents[1]
MODELS = ("haiku", "sonnet", "opus")
QUALITY = {"preview": {"strands": 12000, "size": "960x540", "supersample": 1, "crf": 27, "label": "预览"},
           "full": {"strands": 80000, "size": "1920x1080", "supersample": 2, "crf": 21, "label": "完整"}}
MESA = Path("/usr/share/glvnd/egl_vendor.d/50_mesa.json")
ARTIFACTS = {"plan.json", "report.json", "poster.jpg", "track.json", "track.bin", "bust.jpg",
             *(f"film_{q}{suffix}" for q in QUALITY for suffix in (".mp4", ".chapters.json"))}
TRACK_STRANDS = 12000
DEMO_FOLDER = CODE_ROOT / "demos/restyle"
DEMO_NAMESPACE = uuid.UUID("6f1d3a52-0c4e-4d55-9a57-1d6b6c2b7e10")          # fixed: installing a demo again replaces it
LOG_LINES = 400
FRAMES = re.compile(r"^\s*(\d+)/(\d+) frames")


def local_settings(path=CODE_ROOT / "examples/agent/local.env"):
    """CLAUDE_BIN / CLAUDE_PROXY / CLAUDE_TMPDIR as the agent example scripts read them; the environment wins."""
    values = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            match = re.fullmatch(r"\s*(CLAUDE_BIN|CLAUDE_PROXY|CLAUDE_TMPDIR)=(.*?)\s*", line)
            if match:
                values[match[1]] = os.path.expandvars(os.path.expanduser(match[2].strip("\"'")))
    for key in ("CLAUDE_BIN", "CLAUDE_PROXY", "CLAUDE_TMPDIR"):
        if os.environ.get(key):
            values[key] = os.environ[key]
    return values


def _metrics(value):
    if not isinstance(value, dict):
        return None
    return {"iou_mean": round(value["iou_mean"], 3), "iou": {k: round(v, 3) for k, v in value["iou"].items()},
            "width_error_mm": round(value["width_error_mm"], 1)}


def summarise(result_dir, root):
    """What the browser shows for a finished plan: steps as the film titles them, the comparison, the editable part."""
    from .film.restyle_film import script_for
    from .model import load_asset
    result_dir = Path(result_dir)
    plan, report = io.read_json(result_dir / "plan.json"), io.read_json(result_dir / "report.json")
    state = load_asset(report["source"], root)
    styled = result_dir / "styled_paths.npz"
    script = script_for(plan, state, report, styled if styled.is_file() else None)
    records = {s["id"]: s for s in report.get("planning", {}).get("cut_fit", {}).get("steps", [])}
    steps = []
    for op in plan["operations"]:
        record = records.get(op["id"], {})
        if op["type"] == "perm":
            steps.append({"id": op["id"], "type": "perm", "title": f"烫发 · {op['rod_diameter_mm']:.0f} mm 卷杠", "phase": "烫发",
                          "editable": True})
            continue
        text = script["steps"].get(op["id"], {})
        steps.append({"id": op["id"], "type": op["type"], "title": text.get("title", op["id"]), "phase": text.get("phase", ""),
                      "purpose": text.get("purpose", ""), "mean_removed_mm": record.get("mean_removed_mm"),
                      "editable": "length_map" not in op})
    perms = any(op["type"] == "perm" for op in plan["operations"])
    if styled.is_file() and not perms:                      # the blow-dry is filmed between the cuts and the dry trim
        at = next((i for i, op in enumerate(plan["operations"]) if "length_map" in op), len(steps))
        steps.insert(at, {"id": "styling", "type": "styling", "title": "吹干定型", "phase": "定型", "editable": False,
                          "purpose": script["steps"].get("styling", {}).get("purpose", "")})
    editable = [copy.deepcopy(op) for op in plan["operations"] if "length_map" not in op and "calibration_file" not in op]
    editable_plan = validate_plan({**copy.deepcopy(plan), "operations": editable}) if editable else None
    agent = report.get("planning", {}).get("agent")
    return {"title": script["title"], "steps": steps, "editable_plan": editable_plan,
            "has_dry_trim": any("length_map" in op for op in plan["operations"]), "has_styling": styled.is_file(), "perm": perms,
            "metrics": {k: _metrics(report.get(k)) for k in ("before", "cut_only", "result", "ceiling")},
            "target_length_mm": report.get("target_style", {}).get("length_mm"),
            "agent": None if not agent else {"model": agent.get("model"), "summary": agent.get("summary"),
                                             "tool_calls": agent.get("tool_calls")}}


def _ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def video_seconds(path):
    text = subprocess.run([_ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr
    match = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    return int(match[1]) * 3600 + int(match[2]) * 60 + float(match[3]) if match else None


def asset_id_of(config, root):
    path = Path(config) if Path(config).is_absolute() else Path(root) / config
    try:
        return io.read_json(path).get("asset_id") or path.parent.name
    except (OSError, ValueError):
        return path.parent.name


def install_demos(root, manifest, *, out=DEMO_FOLDER, height=720, crf=23, only=None, tracks=TRACK_STRANDS, log=print):
    """Install the demos of `manifest` whose files exist under the data root `root` into `out`; returns the keys installed.
    Each demo gets out/<key>/film/ (video, chapters, poster, state; the plan too for an editor plan) and, for a planned
    restyle, out/<key>/plan/ (plan, report, the dry trim's length maps, state with the precomputed summary). With
    `tracks` (strands shown), the 3D step track goes into plan/ too, or into out/<key>/track/ for an editor plan."""
    root, out = Path(root).resolve(), Path(out).resolve()
    resolve = lambda value: Path(value) if Path(value).is_absolute() else root / value
    env = dict(os.environ, OPENBLAS_NUM_THREADS="1")
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(CODE_ROOT), env.get("PYTHONPATH", ""))))
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    installed = []
    for demo in io.read_json(manifest)["demos"]:
        key = demo["key"]
        if only and key not in only:
            continue
        film = resolve(demo["film"])
        restyle = resolve(demo["restyle"]) if demo.get("restyle") else None
        plan_file = resolve(demo["plan"]) if demo.get("plan") else None
        missing = [str(p) for p in (film, restyle, plan_file) if p is not None and not p.exists()]
        if missing:
            log(f"skip {key}: not on this machine: {', '.join(missing)}")
            continue
        plan_id = uuid.uuid5(DEMO_NAMESPACE, f"plan:{key}").hex if restyle else None
        film_id = uuid.uuid5(DEMO_NAMESPACE, f"film:{key}").hex
        card = {"key": key, "order": demo.get("order", 99), "title": demo["title"], "blurb": demo.get("blurb", "")}
        base = out / key
        shutil.rmtree(base, ignore_errors=True)
        film_dir = base / "film"
        film_dir.mkdir(parents=True)
        video = film_dir / "film_full.mp4"
        log(f"{key}: chapters")
        if restyle:
            command = [sys.executable, "-m", "hair_ops.film.restyle_film", "--restyle", str(restyle), "--out", str(video), "--chapters-only"]
        else:
            command = [sys.executable, "-m", "hair_ops.film", "--asset-config", str(resolve(demo["asset_config"])), "--plan", str(plan_file),
                       "--out", str(video), "--root", str(root), "--strands", str(demo.get("strands", 40000)), "--chapters-only"]
            if demo.get("script"):
                command += ["--script", str(resolve(demo["script"]))]
        subprocess.run(command, cwd=root, env=env, check=True, capture_output=True, text=True)
        log(f"{key}: video" + (f" (re-encoded to {height}p)" if height else ""))
        if height:
            subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-i", str(film), "-vf", f"scale=-2:{height}:flags=lanczos", "-an",
                            "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                            str(video)], check=True)
        else:
            shutil.copyfile(film, video)
        chapters_file = video.with_suffix(".chapters.json")
        chapters = io.read_json(chapters_file)
        seconds = video_seconds(video)
        if seconds is None or abs(seconds - chapters["duration"]) > .2:      # a film made by older code: its chapters would lie
            log(f"{key}: chapters ({chapters['duration']:.2f}s) do not match the video ({seconds}s); left out")
            chapters_file.unlink()
        marks = {mark["kind"]: mark["start"] for mark in chapters["chapters"]}
        at = marks["compare"] + 2. if "compare" in marks else marks.get("outro", (seconds or 4.) - 2.) + 1.5
        at = max(0., min(at, (seconds or at + 1.) - .5))
        subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", str(video), "-frames:v", "1",
                        "-vf", "scale=640:-2", "-q:v", "4", str(film_dir / "poster.jpg")], check=True)
        common = {"status": "completed", "progress": 1., "message": "示例：预先算好的结果", "log": [], "created_at": stamp}
        film_state = {"id": film_id, "kind": "film", **common, "quality": "full", "video": video.name,
                      "chapters": chapters_file.name if chapters_file.is_file() else None, "poster": "poster.jpg",
                      "size_mb": round(video.stat().st_size / 1e6, 1), "duration_s": round(seconds or chapters["duration"], 2)}
        if restyle:
            report, summary = io.read_json(restyle / "report.json"), summarise(restyle, root)
            plan_dir = base / "plan"
            plan_dir.mkdir()
            names = ["plan.json", "report.json"] + [op["length_map"] for op in io.read_json(restyle / "plan.json")["operations"]
                                                    if "length_map" in op]
            for name in names:                                              # what the plan download refers to
                if Path(name).name != name:
                    raise ValueError(f"{key}: length map outside the result folder: {name}")
                shutil.copyfile(restyle / name, plan_dir / name)
            for field in ("source", "target"):                              # asset paths relative to the data root, as in a clone
                path = Path(report[field])
                if path.is_absolute() and path.is_relative_to(root):
                    report[field] = path.relative_to(root).as_posix()
            io.save_json(plan_dir / "report.json", report)
            try:
                render_from = restyle.relative_to(root).as_posix()        # the full result, for re-rendering on this machine
            except ValueError:
                render_from = str(restyle)
            plan_state = {"id": plan_id, "kind": "plan", **common, "planner": demo.get("planner", "solver"),
                          "asset_id": asset_id_of(report["source"], root), "target_id": asset_id_of(report["target"], root),
                          "perm": summary["perm"], "result_dir": ".", "render_from": render_from, "summary": summary,
                          "demo": {**card, "film_job": film_id}}
            if demo.get("model"):
                plan_state["model"] = demo["model"]
            if (restyle / "agent_run.json").is_file():
                run = io.read_json(restyle / "agent_run.json")
                plan_state["agent_run"] = {k: run.get(k) for k in ("num_turns", "cost_usd", "wall_seconds", "tool_uses")}
            if tracks:
                log(f"{key}: 3D track")
                subprocess.run([sys.executable, "-m", "hair_ops.film.track", "--restyle", str(restyle), "--out", str(plan_dir),
                                "--root", str(root), "--strands", str(tracks)], cwd=root, env=env, check=True, capture_output=True, text=True)
                plan_state["track"] = True
            io.save_json(plan_dir / "state.json", plan_state)
            film_state.update(plan_job=plan_id, asset_id=plan_state["asset_id"], target_id=plan_state["target_id"],
                              planner=plan_state["planner"], demo_of=key)
        else:
            plan = validate_plan(io.read_json(plan_file))
            io.save_json(film_dir / "plan.json", plan)
            film_state.update(source="editor", asset_id=plan["asset_id"], demo={**card, "steps": len(plan["operations"])})
            if tracks:
                log(f"{key}: 3D track")
                track_dir, track_id = base / "track", uuid.uuid5(DEMO_NAMESPACE, f"track:{key}").hex
                command = [sys.executable, "-m", "hair_ops.film.track", "--asset-config", str(resolve(demo["asset_config"])), "--plan",
                           str(plan_file), "--out", str(track_dir), "--root", str(root), "--strands", str(tracks)]
                if demo.get("script"):
                    command += ["--script", str(resolve(demo["script"]))]
                subprocess.run(command, cwd=root, env=env, check=True, capture_output=True, text=True)
                io.save_json(track_dir / "plan.json", plan)
                io.save_json(track_dir / "state.json", {"id": track_id, "kind": "track", **common, "source": "editor", "asset_id": plan["asset_id"],
                                                         "track": True, "demo_of": key})
                film_state["demo"]["track_job"] = track_id
        io.save_json(film_dir / "state.json", film_state)
        installed.append(key)
        log(f"{key}: installed ({film_state['size_mb']} MB, {film_state['duration_s']:.0f}s)")
    return installed


def place_fetched(source, root, *, log=print):
    """Move the files under `source` (a downloaded copy of the data root's layout) to the same places under `root`.
    Only assets/ and runs/ are written; a file already there is kept (same size: already fetched; else: a local
    version, reported). Returns (placed, kept_different)."""
    source, root = Path(source), Path(root).resolve()
    placed, different = [], []
    for file in sorted(p for p in source.rglob("*") if p.is_file()):
        rel = file.relative_to(source)
        if rel.parts[0] not in ("assets", "runs") or ".." in rel.parts:
            raise ValueError(f"unexpected path in the demo data: {rel.as_posix()}")
        target = root / rel
        if target.exists():
            if target.stat().st_size != file.stat().st_size:
                different.append(rel.as_posix())
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(file, target)
        placed.append(rel.as_posix())
    for rel in different:
        log(f"kept the local version: {rel}")
    return placed, different


def fetch_demo_data(root, manifest, *, log=print):
    """Download the data behind the demos (see the manifest's "data") into the data root; returns the files placed."""
    try:
        from huggingface_hub import HfApi, snapshot_download
    except ImportError as error:
        raise SystemExit("需要 huggingface_hub：pip install -e '.[demos]'") from error
    data = io.read_json(manifest)["data"]
    root = Path(root).resolve()
    repo, prefix, kind = data["hf_repo"], data["hf_path"].strip("/"), data.get("hf_repo_type", "model")
    wanted = [name for name in HfApi().list_repo_files(repo, repo_type=kind)
              if name.startswith(prefix + "/") and not (root / name[len(prefix) + 1:]).exists()]
    if not wanted:
        log("all demo data is already here")
        return []
    staging = root / ".hf_demo_data"
    log(f"downloading {len(wanted)} files from {repo}/{prefix} ...")
    try:
        snapshot_download(repo_id=repo, repo_type=kind, allow_patterns=wanted, local_dir=staging)
        placed, _ = place_fetched(staging / prefix, root, log=log)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    log(f"placed {len(placed)} files under {root}; restart the workbench to use them")
    return placed


def _stop(process):
    """Stop a job's command and what it started (its process group; on Windows only the command itself)."""
    try:
        if hasattr(os, "killpg"):
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
    except (ProcessLookupError, OSError):
        pass


class Cancelled(RuntimeError):
    pass


class RestyleJobs:
    def __init__(self, root, *, assets, validate_plan_for_browser=None, settings=None, demo_folder=DEMO_FOLDER):
        self.root = Path(root).resolve()
        self.folder = self.root / "runs/restyle_web"
        self.assets = assets                                # callable: {asset_id: asset.json path}
        self.validate_browser = validate_plan_for_browser   # callable(asset_id, plan) -> plan, the workbench's own check
        self.settings = local_settings() if settings is None else settings
        self.compute = shlex.split(os.environ.get("HAIR_COMPUTE_PREFIX", ""))
        self.lock = threading.RLock()
        self.dense_lock = threading.Lock()
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="restyle")
        self.jobs, self.dirs, self.processes, self.cancelled = {}, {}, {}, set()
        if self.folder.is_dir():
            for state_file in sorted(self.folder.glob("*/state.json")):
                try:
                    state = io.read_json(state_file)
                except (OSError, ValueError):
                    continue
                if state.get("status") in ("queued", "running"):
                    state.update(status="interrupted", message="工作台重启时任务中断，请重新生成")
                    io.save_json(state_file, state)
                self.jobs[state["id"]] = state
                self.dirs[state["id"]] = state_file.parent
        demo_folder = Path(demo_folder)
        for state_file in sorted(demo_folder.glob("*/*/state.json")) if demo_folder.is_dir() else []:
            try:
                state = io.read_json(state_file)
            except (OSError, ValueError):
                continue
            state["builtin"] = True                                         # read-only: never saved back
            self.jobs[state["id"]] = state
            self.dirs[state["id"]] = state_file.parent

    # ---- what this machine can do ----------------------------------------------------------------------------
    def claude_bin(self):
        name = self.settings.get("CLAUDE_BIN", "claude")
        found = shutil.which(name) or (name if Path(name).is_file() and os.access(name, os.X_OK) else None)
        return found

    def capabilities(self):
        try:
            import moderngl  # noqa: F401
            film, film_reason = True, ""
        except ImportError:
            film, film_reason = False, "缺少 moderngl，演示视频无法渲染（pip install -e '.[film]'）"
        claude = self.claude_bin()
        return {"solver": True, "agent": bool(claude), "models": list(MODELS), "where": "计算节点" if self.compute else "本机",
                "agent_reason": "" if claude else "本机找不到 Claude Code（claude）；可在 examples/agent/local.env 里设置 CLAUDE_BIN",
                "film": film, "film_reason": film_reason, "cpus": os.cpu_count() or 1, "workers": self.film_workers(),
                "quality": {k: {"label": v["label"], "strands": v["strands"], "size": v["size"]} for k, v in QUALITY.items()}}

    def film_workers(self):
        configured = os.environ.get("HAIR_FILM_WORKERS")
        if configured and configured.isdigit() and int(configured) > 0:
            return int(configured)
        cpus = None
        for i, word in enumerate(self.compute):                # the CPUs the prefix asks for
            match = re.fullmatch(r"(?:-c|--cpus-per-task=?)(\d*)", word)
            if match:
                value = match[1] or (self.compute[i + 1] if i + 1 < len(self.compute) else "")
                cpus = int(value) if value.isdigit() else None
        if cpus is None:
            cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 2)
        return max(1, min(48, cpus - 1))

    def agent_server_prefix(self):
        if os.environ.get("HAIR_AGENT_SERVER_PREFIX"):
            return os.environ["HAIR_AGENT_SERVER_PREFIX"]
        egl = [f"__EGL_VENDOR_LIBRARY_FILENAMES={MESA}"] if sys.platform.startswith("linux") and MESA.is_file() else []
        return shlex.join([*self.compute, "env", *egl, "CUDA_VISIBLE_DEVICES=", "LP_NUM_THREADS=4"])   # `render` on a CPU node

    # ---- creating jobs ---------------------------------------------------------------------------------------
    def _new(self, kind, fields):
        job_id = uuid.uuid4().hex
        folder = self.folder / job_id
        folder.mkdir(parents=True)
        self.dirs[job_id] = folder
        state = {"id": job_id, "kind": kind, "status": "queued", "progress": 0., "message": "排队等待", "log": [],
                 "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"), **fields}
        with self.lock:
            self.jobs[job_id] = state
            self._save(job_id)
        return job_id

    def _asset(self, asset_id, what):
        assets = self.assets()
        if not isinstance(asset_id, str) or asset_id not in assets:
            raise ValueError(f"请选择已安装的{what}")
        return Path(assets[asset_id])

    def create_plan(self, body):
        if not isinstance(body, dict) or not set(body) <= {"asset_id", "target_id", "planner", "perm", "model", "request", "budget_usd", "track"}:
            raise ValueError("规划请求的字段不受支持")
        source, target = self._asset(body.get("asset_id"), "头发"), self._asset(body.get("target_id"), "目标发型")
        if body["asset_id"] == body["target_id"]:
            raise ValueError("目标发型要选另一份头发")
        planner = body.get("planner", "solver")
        if planner not in ("solver", "agent"):
            raise ValueError("规划方式只能是 solver 或 agent")
        perm = body.get("perm", False)
        if not isinstance(perm, bool):
            raise ValueError("perm 应为 true 或 false")
        if not isinstance(body.get("track", False), bool):
            raise ValueError("track 应为 true 或 false")
        fields = {"asset_id": body["asset_id"], "target_id": body["target_id"], "planner": planner, "perm": perm,
                  "want_track": body.get("track", False)}
        if planner == "agent":
            if not self.claude_bin():
                raise ValueError(self.capabilities()["agent_reason"])
            model = body.get("model", "haiku")
            if model not in MODELS:
                raise ValueError("模型只能是 " + " / ".join(MODELS))
            request = body.get("request", "")
            if not isinstance(request, str) or len(request) > 300:
                raise ValueError("给 Agent 的说明最多 300 字")
            budget = body.get("budget_usd", 3.)
            if not isinstance(budget, (int, float)) or isinstance(budget, bool) or not 0 < budget <= 20:
                raise ValueError("Agent 的预算应在 0–20 美元之间")
            fields.update(model=model, request=request.strip(), budget_usd=float(budget))
        job_id = self._new("plan", fields)
        self.worker.submit(self._run, job_id, lambda: self._plan(job_id, source, target))
        return self.snapshot(job_id)

    def create_film(self, body):
        if not isinstance(body, dict) or body.get("quality", "preview") not in QUALITY:
            raise ValueError("演示视频的质量只能是 preview 或 full")
        quality = body.get("quality", "preview")
        if set(body) <= {"plan_job", "quality"} and "plan_job" in body:
            plan_job = self._state(body["plan_job"])
            if plan_job["kind"] != "plan" or plan_job["status"] != "completed":
                raise ValueError("先完成规划，再生成它的演示视频")
            render = self._render_dir(plan_job["id"])
            if render is None:
                raise ValueError(f"这个示例只带了结果和视频；重新渲染需要它的完整规划数据（{plan_job.get('render_from')}），本机没有")
            job_id = self._new("film", {"quality": quality, "plan_job": plan_job["id"], "asset_id": plan_job["asset_id"],
                                        "target_id": plan_job["target_id"], "planner": plan_job["planner"]})
            self.worker.submit(self._run, job_id, lambda: self._film_restyle(job_id, render, quality))
            return self.snapshot(job_id)
        if set(body) <= {"asset_id", "plan", "quality"} and {"asset_id", "plan"} <= set(body):
            config = self._asset(body["asset_id"], "头发")
            plan = validate_plan(copy.deepcopy(body["plan"]))
            if self.validate_browser:
                plan = self.validate_browser(body["asset_id"], plan)
            if plan["asset_id"] != body["asset_id"]:
                raise ValueError("方案和头发不一致")
            if not any(op["type"].startswith("cut_") or op["type"] in ("thin", "perm") for op in plan["operations"]):
                raise ValueError("方案里没有剪、打薄或烫的步骤，演示视频只拍这些步骤")
            job_id = self._new("film", {"quality": quality, "asset_id": body["asset_id"], "source": "editor"})
            io.save_json(self.folder / job_id / "plan.json", plan)
            self.worker.submit(self._run, job_id, lambda: self._film_plan(job_id, config, quality))
            return self.snapshot(job_id)
        raise ValueError("演示视频需要一个已完成的规划（plan_job），或者编辑器里的方案（asset_id 和 plan）")

    def create_track(self, body):
        """The 3D step track of a finished plan job, or of an editor plan."""
        if isinstance(body, dict) and set(body) == {"plan_job"}:
            plan_job = self._state(body["plan_job"])
            if plan_job["kind"] != "plan" or plan_job["status"] != "completed":
                raise ValueError("先完成规划，再生成它的 3D 演示")
            render = self._render_dir(plan_job["id"])
            if render is None:
                raise ValueError(f"生成 3D 演示需要完整的规划数据（{plan_job.get('render_from')}），本机没有")
            job_id = self._new("track", {"plan_job": plan_job["id"], "asset_id": plan_job["asset_id"], "target_id": plan_job["target_id"],
                                         "planner": plan_job["planner"]})
            self.worker.submit(self._run, job_id, lambda: self._track(job_id, ["--restyle", str(render)]))
            return self.snapshot(job_id)
        if isinstance(body, dict) and {"asset_id", "plan"} <= set(body) <= {"asset_id", "plan", "full_density"}:
            config = self._asset(body["asset_id"], "头发")
            plan = validate_plan(copy.deepcopy(body["plan"]))
            if self.validate_browser:
                plan = self.validate_browser(body["asset_id"], plan)
            if plan["asset_id"] != body["asset_id"]:
                raise ValueError("方案和头发不一致")
            if not any(op["type"].startswith("cut_") or op["type"] in ("thin", "perm") for op in plan["operations"]):
                raise ValueError("方案里没有剪、打薄或烫的步骤，3D 演示只演这些步骤")
            full_density = body.get("full_density", False)
            if not isinstance(full_density, bool):
                raise ValueError("full_density 必须为布尔值")
            job_id = self._new("track", {"asset_id": body["asset_id"], "source": "editor", "full_density": full_density})
            io.save_json(self.folder / job_id / "plan.json", plan)
            self.worker.submit(self._run, job_id, lambda: self._track(job_id, ["--asset-config", str(config), "--plan",
                                                                               str(self.folder / job_id / "plan.json")]))
            return self.snapshot(job_id)
        raise ValueError("3D 演示需要一个已完成的规划（plan_job），或者编辑器里的方案（asset_id 和 plan）")

    # ---- running -----------------------------------------------------------------------------------------------
    def _run(self, job_id, work):
        if job_id in self.cancelled:                       # cancelled while it was waiting in the queue
            return
        self.update(job_id, status="running", message="开始计算", started_at=time.time())
        try:
            work()
            self.update(job_id, status="completed", progress=1., finished_at=time.time())
        except Cancelled:
            self.update(job_id, status="cancelled", message="已取消")
        except Exception as error:                            # shown to the user, with the log for details
            self.update(job_id, status="failed", message=str(error) or type(error).__name__)

    def _command(self, job_id, args, *, progress=None, environment=None, span=(0., 1.), compute=True):
        """Run one step's subprocess, streaming its output into the job log and its frame counts into the progress."""
        if job_id in self.cancelled:
            raise Cancelled()
        name = args[args.index("-m") + 1] if "-m" in args else Path(args[0]).name
        args = [*self.compute, *args] if compute else args
        env = dict(os.environ if environment is None else environment)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(CODE_ROOT), env.get("PYTHONPATH", ""))))
        env.setdefault("OPENBLAS_NUM_THREADS", "1")
        env["PYTHONUNBUFFERED"] = "1"                      # progress lines as they are printed, not when the command ends
        process = subprocess.Popen(args, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                   env=env, text=True, bufsize=1, start_new_session=True)
        with self.lock:
            self.processes[job_id] = process
        try:
            for line in process.stdout:
                line = line.rstrip()
                if not line:
                    continue
                self.log(job_id, line)
                frames = FRAMES.match(line)
                if frames and int(frames[2]):
                    self.update(job_id, progress=span[0] + (span[1] - span[0]) * int(frames[1]) / int(frames[2]),
                                message=f"渲染画面 {frames[1]} / {frames[2]} 帧" + ("，接着编码视频" if frames[1] == frames[2] else ""))
                elif progress:
                    progress(line)
            process.wait()
        finally:
            with self.lock:
                self.processes.pop(job_id, None)
        if job_id in self.cancelled:
            raise Cancelled()
        if process.returncode:
            tail = [line for line in self.jobs[job_id]["log"][-8:] if line.strip()]
            raise RuntimeError(f"{name} 失败（退出码 {process.returncode}）：" + (tail[-1] if tail else ""))

    def _plan(self, job_id, source, target):
        job, folder, python = self.jobs[job_id], self.folder / job_id, sys.executable
        if job["planner"] == "solver":
            self.update(job_id, message="规划器：对齐目标、描定型路径、拟合剪法", progress=.05)
            args = [python, "-m", "hair_ops.restyle", "--asset-config", str(source), "--target", str(target), "--out", str(folder / "plan"),
                    "--root", str(self.root)]
            if not job["perm"]:
                args += ["--no-perm", "--trim-margin-mm", "10"]
            steps = {"target ...": .1, "planning": .3, "styled paths": .55, "cuts:": .7, "evaluating": .8}
            self._command(job_id, args, progress=lambda line: self._mark(job_id, line, steps))
            result = folder / "plan"
        else:
            self.update(job_id, message="准备：把目标对齐到这颗头上，描出每根头发的定型路径", progress=.03)
            self._command(job_id, [python, "-m", "hair_ops.agent.restyle_env", "prepare", "--asset-config", str(source), "--target",
                                   str(target), "--out", str(folder / "prep"), "--root", str(self.root)])
            self.update(job_id, message=f"Agent（{job['model']}）逐步规划中：每一步都由它提交", progress=.35)
            request = job["request"] or "把现在的发型通过剪发、定型和干剪修形，变得尽量接近目标发型。"
            if not job["perm"]:
                request += " 目标是直发，不要烫发。"
            args = [python, "-m", "hair_ops.agent.claude_code", "--prepared", str(folder / "prep"), "--mode", "restyle",
                    "--out", str(folder / "agent"), "--root", str(self.root), "--model", job["model"], "--request", request,
                    "--claude", self.claude_bin(), "--timeout", "3600", "--max-budget-usd", str(job["budget_usd"]),
                    "--server-prefix", self.agent_server_prefix()]
            self._command(job_id, args, environment=self._claude_environment(), compute=False)   # Claude Code needs the network
            result = folder / "agent/session/final"
            if not (result / "plan.json").is_file():
                raise RuntimeError("Agent 没有定稿（没有调用 finalize）；可以看日志，或换一个模型再试")
            run = io.read_json(folder / "agent/run.json")
            self.update(job_id, agent_run={k: run.get(k) for k in ("num_turns", "cost_usd", "wall_seconds", "tool_uses")})
        self.update(job_id, message="整理结果", progress=.95, result_dir=str(result))
        summary = summarise(result, self.root)
        unasked = summary["perm"] and not job["perm"]
        done = "规划完成" + ("（注意：没勾选烫发，但方案里有烫发）" if unasked else "")
        self.update(job_id, summary=summary, message=done)
        if job.get("want_track"):
            self._track(job_id, ["--restyle", str(result)], progress=.97)
            self.update(job_id, message=done)

    def _track(self, job_id, source, progress=.2):
        """Write the 3D step track (track.json, track.bin, bust.jpg) into the job's folder."""
        self.update(job_id, message="生成 3D 步骤演示", progress=progress)
        out = self._dir(job_id)
        self._command(job_id, [sys.executable, "-m", "hair_ops.film.track", *source, "--out", str(out), "--root", str(self.root),
                               "--strands", str(0 if self._state(job_id).get("full_density") else TRACK_STRANDS)])
        if not (out / "track.json").is_file():
            raise RuntimeError("没有生成 3D 演示数据")
        self.update(job_id, track=True, message="3D 演示已生成")

    def _mark(self, job_id, line, steps):
        for key, value in steps.items():
            if line.strip().startswith(key) or key in line:
                self.update(job_id, progress=max(self.jobs[job_id]["progress"], value), message=line.strip()[:120])

    def _claude_environment(self):
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_EFFORT", "CLAUDE_CODE_CHILD_SESSION")}
        proxy = self.settings.get("CLAUDE_PROXY")
        if proxy:
            env.pop("ALL_PROXY", None); env.pop("all_proxy", None)
            env.update(HTTP_PROXY=proxy, HTTPS_PROXY=proxy, http_proxy=proxy, https_proxy=proxy)
        if self.settings.get("CLAUDE_TMPDIR"):
            Path(self.settings["CLAUDE_TMPDIR"]).mkdir(parents=True, exist_ok=True)
            env.update(CLAUDE_CODE_TMPDIR=self.settings["CLAUDE_TMPDIR"], TMPDIR=self.settings["CLAUDE_TMPDIR"])
        return env

    def _film_environment(self):
        env = dict(os.environ)
        if sys.platform.startswith("linux") and MESA.is_file() and "__EGL_VENDOR_LIBRARY_FILENAMES" not in env:
            env["__EGL_VENDOR_LIBRARY_FILENAMES"] = str(MESA)       # software GL in every worker: the workers are the parallelism
        return env

    def _film_args(self, quality):
        q = QUALITY[quality]
        return ["--strands", str(q["strands"]), "--size", q["size"], "--supersample", str(q["supersample"]), "--crf", str(q["crf"]),
                "--workers", str(self.film_workers())]

    def _film_restyle(self, job_id, result_dir, quality):
        out = self.folder / job_id / f"film_{quality}.mp4"
        self.update(job_id, message=f"搭建场景，按 {QUALITY[quality]['label']}质量渲染", progress=.02)
        self._command(job_id, [sys.executable, "-m", "hair_ops.film.restyle_film", "--restyle", str(result_dir), "--out", str(out),
                               *self._film_args(quality)], environment=self._film_environment(), span=(.05, .97))
        self._finish_film(job_id, out)

    def _film_plan(self, job_id, config, quality):
        folder = self.folder / job_id
        out = folder / f"film_{quality}.mp4"
        self.update(job_id, message=f"搭建场景，按 {QUALITY[quality]['label']}质量渲染", progress=.02)
        self._command(job_id, [sys.executable, "-m", "hair_ops.film", "--asset-config", str(config), "--plan", str(folder / "plan.json"),
                               "--out", str(out), "--root", str(self.root), *self._film_args(quality)],
                      environment=self._film_environment(), span=(.05, .97))
        self._finish_film(job_id, out)

    def _finish_film(self, job_id, out):
        if not out.is_file():
            raise RuntimeError("没有生成视频文件")
        shutil.rmtree(out.with_name(out.stem + "_work"), ignore_errors=True)      # frames are large; the video is kept
        chapters = out.with_suffix(".chapters.json")
        self.update(job_id, message="演示视频已生成", video=out.name, chapters=chapters.name if chapters.is_file() else None,
                    size_mb=round(out.stat().st_size / 1e6, 1))

    # ---- state -------------------------------------------------------------------------------------------------
    def _state(self, job_id):
        if not isinstance(job_id, str) or not re.fullmatch(r"[a-f0-9]{32}", job_id):
            raise ValueError("任务编号无效")
        with self.lock:
            if job_id not in self.jobs:
                raise FileNotFoundError(job_id)
            return self.jobs[job_id]

    def _dir(self, job_id):
        return self.dirs.get(job_id, self.folder / job_id)

    def _result_dir(self, job_id):
        path = Path(self.jobs[job_id]["result_dir"])
        return path if path.is_absolute() else self._dir(job_id) / path

    def _render_dir(self, job_id):
        """Where the full planning result of a plan job is (what a film is rendered from), or None."""
        state = self.jobs[job_id]
        for folder in ([self.root / state["render_from"]] if state.get("render_from") else []) + [self._result_dir(job_id)]:
            plan = folder / "plan.json"
            if not (plan.is_file() and (folder / "report.json").is_file() and (folder / "target_style.npz").is_file()):
                continue
            if state["summary"].get("has_styling") and not (folder / "styled_paths.npz").is_file():
                continue
            if all((folder / op["length_map"]).is_file() for op in io.read_json(plan)["operations"] if "length_map" in op):
                return folder
        return None

    def _save(self, job_id):
        if not self.jobs[job_id].get("builtin"):
            io.save_json(self._dir(job_id) / "state.json", self.jobs[job_id])

    def update(self, job_id, **values):
        with self.lock:
            self.jobs[job_id].update(values)
            self._save(job_id)

    def log(self, job_id, line):
        with self.lock:
            log = self.jobs[job_id]["log"]
            log.append(line[:300])
            del log[:-LOG_LINES]
            if len(log) % 20 == 0:
                self._save(job_id)

    def snapshot(self, job_id):
        state = copy.deepcopy(self._state(job_id))
        state["log"] = state["log"][-60:]
        if state["kind"] == "plan" and state["status"] == "completed":
            state["renderable"] = self._render_dir(job_id) is not None
        state.pop("result_dir", None)
        return state

    def demos(self):
        """The built-in demos as cards: what was done, how close it got, where the film is."""
        with self.lock:
            cards = []
            for state in self.jobs.values():
                demo = state.get("demo")
                if not demo or state.get("status") != "completed":
                    continue
                film = self.jobs.get(demo.get("film_job")) if state["kind"] == "plan" else state
                if not film:
                    continue
                card = {**{k: demo[k] for k in ("key", "order", "title", "blurb")}, "kind": "restyle" if state["kind"] == "plan" else "editor",
                        "plan_id": state["id"] if state["kind"] == "plan" else None, "film_id": film["id"],
                        "asset_id": state.get("asset_id"), "target_id": state.get("target_id"), "planner": state.get("planner"),
                        "model": state.get("model"), "duration_s": film.get("duration_s"),
                        "poster": f"/restyle/{film['id']}/poster.jpg" if film.get("poster") else None,
                        "track_id": state["id"] if state["kind"] == "plan" and state.get("track") else demo.get("track_job")}
                if state["kind"] == "plan":
                    metrics = state["summary"]["metrics"]
                    card["iou"] = [metrics["before"]["iou_mean"], metrics["result"]["iou_mean"]] if metrics.get("before") and metrics.get("result") else None
                    card["steps"] = len(state["summary"]["steps"])
                else:
                    card["steps"] = demo.get("steps")
                card["full_track"] = bool(card["track_id"] and self._dense_dir(card["track_id"]))
                cards.append(card)
            return sorted(cards, key=lambda c: (c["order"], c["title"]))

    def history(self):
        with self.lock:
            own = [s for s in self.jobs.values() if not s.get("demo") and not s.get("demo_of")]      # demos have their own list
            items = sorted(own, key=lambda s: s.get("created_at", ""), reverse=True)[:60]
            return [{k: s.get(k) for k in ("id", "kind", "status", "message", "asset_id", "target_id", "planner", "model", "quality",
                                            "plan_job", "source", "created_at", "video", "track", "full_density")} for s in items]

    def _dense_dir(self, job_id):
        folder = self.root / "runs/demo-density" / job_id
        if all((folder / name).is_file() for name in ("track.json", "track.bin")):
            return folder
        return None

    def prepare_dense_demo(self, body):
        if not isinstance(body, dict) or set(body) != {"track_id"} or not isinstance(body["track_id"], str):
            raise ValueError("请选择内置演示")
        card = next((card for card in self.demos() if card["track_id"] == body["track_id"]), None)
        if card is None:
            raise ValueError("请选择内置演示")
        if not card["full_track"]:
            from .film.demo_density import build_demo
            specs = io.read_json(CODE_ROOT / "examples/restyle_demos.json")["demos"]
            spec = next((item for item in specs if item["key"] == card["key"]), None)
            if spec is None:
                raise ValueError("本机没有该样例的生成配置")
            with self.dense_lock:
                if not self._dense_dir(card["track_id"]):
                    build_demo(self.root, spec)
        return {"full_track": bool(self._dense_dir(card["track_id"]))}

    def dense_artifact(self, job_id, name):
        state = self._state(job_id)
        folder = self._dense_dir(job_id) if state.get("builtin") else None
        if folder is None or name not in ("track.json", "track.bin", "bust.jpg") or not (folder / name).is_file():
            raise FileNotFoundError(name)
        return folder / name

    def artifact(self, job_id, name):
        state = self._state(job_id)
        if name not in ARTIFACTS:
            raise ValueError("不是可下载的文件")
        if name in ("plan.json", "report.json") and state["kind"] == "plan":
            if state["status"] != "completed":
                raise FileNotFoundError(name)
            file = self._result_dir(job_id) / name
        elif name == "report.json":
            raise FileNotFoundError(name)
        else:
            file = self._dir(job_id) / name
        if not file.is_file():
            raise FileNotFoundError(name)
        return file

    def cancel(self, job_id):
        state = self._state(job_id)
        if state["status"] not in ("queued", "running"):
            return self.snapshot(job_id)
        self.cancelled.add(job_id)
        with self.lock:
            process = self.processes.get(job_id)
        if process and process.poll() is None:
            _stop(process)
        if state["status"] == "queued":
            self.update(job_id, status="cancelled", message="已取消")
        return self.snapshot(job_id)

    def close(self):
        with self.lock:
            running = list(self.processes.values())
            self.cancelled.update(self.processes)
        for process in running:
            _stop(process)
        self.worker.shutdown(wait=False, cancel_futures=True)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m hair_ops.restyle_jobs", description="工作台的规划和演示任务")
    sub = parser.add_subparsers(dest="command", required=True)
    demos = sub.add_parser("install-demos", help="把清单里列出的、本机已有的结果装成工作台的内置示例")
    demos.add_argument("--manifest", default=str(CODE_ROOT / "examples/restyle_demos.json"))
    demos.add_argument("--root", default=".", help="工作台的数据根目录（serve --root）")
    demos.add_argument("--out", default=str(DEMO_FOLDER), help="示例装到哪里（默认仓库里的 demos/restyle，随 git 提交）")
    demos.add_argument("--height", type=int, default=720, help="视频重新编码的高度；0 表示原样复制")
    demos.add_argument("--crf", type=int, default=23)
    demos.add_argument("--only", nargs="*", help="只装这些 key")
    demos.add_argument("--track-strands", type=int, default=TRACK_STRANDS, help="3D 步骤演示里的发丝根数；0 表示不生成")
    fetch = sub.add_parser("fetch-demo-data", help="从 Hugging Face 下载示例的完整规划数据和头发资产（约 1 GB），放到数据根目录下")
    fetch.add_argument("--manifest", default=str(CODE_ROOT / "examples/restyle_demos.json"))
    fetch.add_argument("--root", default=".", help="工作台的数据根目录（serve --root）")
    args = parser.parse_args(argv)
    if args.command == "fetch-demo-data":
        fetch_demo_data(args.root, args.manifest)
        return 0
    installed = install_demos(args.root, args.manifest, out=args.out, height=args.height, crf=args.crf, only=args.only,
                              tracks=args.track_strands)
    print(f"{len(installed)} demos installed: {', '.join(installed)}; restart the workbench to list them")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
