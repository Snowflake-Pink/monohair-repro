# Video Reconstruction Workbench Implementation Plan

> **For agentic workers:** Execute inline with superpowers:executing-plans, in the existing linked worktree. User approved the design and execution on 2026-11-20; no additional execution-choice gate is needed.

**Goal:** Upload three videos, run actual head reconstruction with visible evidence and progress, and automatically edit the new head in the latest workbench.

**Architecture:** Keep existing operators and asset contract. Add a persistent reconstruction job manager, an isolated parameterized Python/Swift pipeline, and a frontend upload/progress overlay bridging into the existing editor.

**Tech Stack:** Python standard-library HTTP/threading/subprocess, OpenCV, PyTorch/BiSeNet, Apple RealityKit, NumPy/SciPy/trimesh, vanilla JavaScript/Three.js.

## Task 1: Baseline and persistent job API

Files: `hair_ops/reconstruction_jobs.py`, `hair_ops/reconstruction_http.py`, `hair_ops/server.py`, `tests/operations/test_reconstruction_jobs.py`.

- [x] Verify linked worktree, existing server and head-adapter tests before editing.
- [x] Write tests for incomplete upload rejection, streamed upload checksums, invalid slots/paths, cancellation, durable interruption recovery, and publication only after success; run to observe missing behavior.
- [x] Implement `ReconstructionJobs(root, runner, capabilities, publish)` with atomic JSON state, sequential worker, fixed upload slots, bounded reads, process-group cancellation, event sequences and registered artifacts.
- [x] Wire HTTP JSON creation/start/cancel/status plus streamed PUT upload and allowlisted GET artifacts; leave old JSON routes unchanged.
- [x] Run targeted pytest and existing server tests; keep raw videos and outputs ignored.

## Task 2: Parameterized real-video pipeline

Files: `integrations/photo_head/reconstruction_source/workbench_pipeline/` (`runtime.py`, `media.py`, `segment.py`, `scan.py`, `scalp.py`, `fit_hair.py`, `run.py`, `reconstruct.swift`), `tests/operations/test_reconstruction_media.py`, `tests/operations/test_reconstruction_geometry.py`.

- [x] Test timestamp-based extraction using a real encoded video and verify rejected duplicate/invalid inputs; run failing tests first.
- [x] Discover dependency paths through configuration/env and standard project-relative locations; expose actionable capability checks, including a compiled RealityKit support probe.
- [x] Implement extraction/selection with timestamp provenance and preview events, then actual head masks with pinned local models.
- [x] Adapt Swift engine to JSON-line events, strict request failure and pose output; export current scan with current camera alignment and UV preservation.
- [x] Refactor current scalp algorithms to explicit current-case paths/parameters, with face/ear protection, current landmarks, anatomy fitting and seam blending; no source-string replacement or another person's cached parameters.
- [x] Fit installed hairstyle onto current scalp with fresh transform/root registration; validate geometry/texture/contact, output portable asset declaration and preview.
- [x] Verify geometry helper behavior, source isolation, real dependency preflight and Swift compilation.

## Task 3: Upload and reconstruction animation in latest workbench

Files: `hair_ops/web/reconstruction.js`, `reconstruction-view.js`, `reconstruction.css`, `reconstruction-core.mjs`, `workbench.html`, `app.js`, `diy-workbench.js`, `tests/operations/reconstruction.test.mjs`.

- [x] Add failing tests for stage/event state, stale event handling and completion selection invariants.
- [x] Implement three-video selection with local preview and streamed upload progress, environment feedback, history and sample experience.
- [x] Add real frame-strip animation, mask previews, explicit stage illustration, actual scan/model preview and honest progress; support reduced motion and pause.
- [x] Persist active task ID, restore after refresh, show cancellation/failure, register and select completed asset without wiping unrelated drafts.
- [x] Run Node tests and inspect upload/progress/completion views in the in-app browser.

## Task 4: Real end-to-end verification and delivery

Files: `integrations/photo_head/RECONSTRUCTION_WORKBENCH.md`, example runtime config, evidence and validation summary under ignored runtime output.

- [x] Upload existing three-video capture through new API; run the actual pipeline and keep measured events/logs. Reuse only content-hash/config-matched stage caches and label cache hits.
- [x] Verify real extraction/masking/reconstruction and final model load in browser, including refresh recovery and actual person/asset ID.
- [x] Run representative cut/dye and a small perm selection on the resulting asset, plus affected Python/Node regression suites and `git diff --check`.
- [x] Document setup, launch, upload limits, actual engine/platform constraints, animation semantics and generated scalp/hair provenance.
- [x] Keep the work local on the personal integration branch; report concrete validation and any remaining limits. No automatic remote publication of private videos.

## Execution evidence (2026-11-20)

- Local browser upload created job `6e1e1dff357048d9adf867d711eedf6e`. Three uploaded source hashes are recorded in its `validation.json`; 572 actual frames, 180 selected, 178 valid masks and 178 registered cameras. Reconstruction plus fitting completed in about 10.5 minutes on this Mac. No reused geometry/stage cache in this successful task.
- Actual automatic neck crop corrected the initially detected upper-body scale issue. The failed first attempt remains failed, with its diagnostic record preserved.
- Final head: 23,492 triangles; closed, consistent winding, one component; OBJ/GLB independent read agrees. Independent identity check retained all 2,169 protected vertices, maximum coordinate rounding difference about 5e-10 m.
- All 145,304 hairstyle strands were fitted afresh. Independent full-asset in-memory dye changed 145,304 strands, cut changed 22,632; a 64-strand perm changed all selected strands with lengths/roots preserved. Source file hashes unchanged. No full physical dynamics export is claimed.
- Browser verified three native file selections, real extraction/mask/model rendering, refresh recovery, automatic final-asset selection, failed-task retry entry, history switching and zero browser errors. Screenshot evidence is in the ignored task evidence directory.
- Final operations regression passed 176 Python tests, including publication/restart and retry. 70 Node tests passed. Existing reconstruction-source tests passed 28, skipped 1 after restoring their missing hash-checked local dependencies (not code changes).
- Retry reuses only verified uploaded video bytes in a fresh task; no cross-stage resume/cache is implemented. Current runtime is supported Apple Silicon/macOS RealityKit. Scalp is an anatomical estimate and installed hair is a sample wig.
- Work remains local on `codex/face-head-adapter`; source videos and generated head assets are ignored by Git.
