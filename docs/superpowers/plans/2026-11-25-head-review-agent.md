# Head review, adjustment agent and shared workbench theme

> Execute inline using superpowers:executing-plans. User approved the design and said 开始执行; no further execution-choice gate. Preserve existing uncommitted reconstruction work.

**Goal:** Unify the capture/reconstruction UI with HAIR LAB and require explicit acceptance of a reviewed head after reversible real adjustments.

**Architecture:** Add a durable revision manager alongside reconstruction jobs, a subprocess adjustment engine and provider-neutral head tool session with MCP/HTTP transports. Keep the existing editor/operator contracts; bridge only accepted revisions into the editor.

**Tech:** Python HTTP/threading, NumPy/SciPy/trimesh/OpenCV, existing face landmarks and UV exporter, HTTP Agent adapters and optional Claude Code/MCP, vanilla JS/Three.js.

## 1. Durable review and explicit publication

Files: `hair_ops/head_review.py`, `head_review_http.py`, `reconstruction_jobs.py`, `server.py`; tests `test_head_review.py`, `test_reconstruction_http.py`.

- [x] Add failing tests: completed computation must not publish; original revision survives restart; selection rejects foreign/failed revisions; accepting a selected revision is idempotent; active adjustment blocks acceptance.
- [x] Implement `HeadReviews(jobs, publish, runner=None)`: `open(job_id)`, `select(job_id, revision_id)`, `adjust(job_id, body)`, `accept(job_id, revision_id)`, `cancel(job_id, adjustment_id)`, status. Atomic review.json with immutable versions and per-adjustment logs. Register only job-local artifacts, strip private paths from public state.
- [x] Change reconstruction `_run` to save staged `result.json` and completed computation only. New HTTP accept installs via existing atomic `publish_head`. Legacy completed assets remain readable and can be reviewed.
- [x] Route review endpoints independently; add tests through real HTTP and rerun affected old tests updated for explicit acceptance.

## 2. Real constrained adjustments

Files: `head_adjust.py`, reconstruction `workbench_pipeline/adjust.py`, `head_texture.py`; tests `test_head_adjust.py`.

- [x] Test capped geometry movement, unchanged outside ROI, preserved topology/UV and actual texture differences; bad source frame rejects instead of publishing.
- [x] Bind each revision to original scan landmarks, source mapping and current texture. Use current anatomical/semantic masks for ROI.
- [x] Implement local geometry smoothing/normal displacement with boundary fade and maximum 2mm change; scalp seam color interpolation restricted to the scalp/transition chart; real-frame eye/brow/lip projection using landmark alignment and visible UV rasterization, retaining provenance and rejecting invalid alignment.
- [x] Export head OBJ/GLB/texture/scalp, independent readback topology/normal/difference reports. For scalp geometry changes fit original installed hair afresh; otherwise reuse verified hair and registration in a new portable staged asset.
- [x] Exercise on a real completed capture with independent hashes and outside-region checks.

## 3. Agent bridge

Files: `head_agent.py`, `head_agent_mcp.py`, `head_agent_http.py`; tests `test_head_agent.py`.

- [x] Test tool allowlist, invalid arguments, trace and provider failure, and prohibition on accepting a head from agent tools.
- [x] Reuse Claude Code's strict MCP launch pattern with head-specific schemas/session. Bind tools to job and revision; expose inspect/preview/evaluate/compare/select/undo only. Background job forwards actual tool events and failures.
- [x] Validate provider configuration without exposing secrets; keep live model/auth readiness separate. Keep manual edits available if unavailable. Record whether a live model call was verified.

## 4. Unified frontend and review screen

Files: `reconstruction.css`, `reconstruction-view.js`, `reconstruction.js`, `head-review.js`, `reconstruction-core.mjs`, `app.js`; tests `reconstruction.test.mjs`.

- [x] Test explicit accepted-revision invariant and review state reducer; remove automatic activation on completed.
- [x] Inherit workbench palette/fonts/header/cards/buttons; matching gray Three.js scene; coherent upload/progress/review layout.
- [x] Build revision list, real model preview, original/current comparison, local region/strength controls, Agent request/trace, progress/cancel, undo and explicit enter action. Poll active adjustment and restore on refresh.
- [x] Enter calls accept with selected revision ID, verifies returned asset then uses original editor bridge; old drafts preserved.

## 5. Integration and delivery

- [x] Run operations Python and Node regression; compile/type syntax checks and diff check.
- [x] Real capture: review original, adjust, compare/undo, accept and verify installed OBJ/texture hashes; existing cut/dye preview still works.
- [x] Browser verify capture theme, completed stays in review, manual/agent states, explicit transition, refresh; screenshots and runtime logs in ignored evidence folder.
- [x] Document setup, supported edits, confidence limits, API, agent configuration and actual validation. Restart service detached only after active work is complete; verify page/API and open it.


## Execution evidence and scope

- Merged upstream aggregate `feat/planner-film-restyle-agent@f176ccb`; original local reconstruction work preserved with a retained stash backup.
- Reused completed real video scan `6e1e1dff357048d9adf867d711eedf6e` for review/edit/accept testing, rather than claiming a new full capture. Actual r001 nose smoothing, r006 eyebrow reprojection and r007 scalp blending were computed locally. Source r000 remains intact. Independent checks recorded unchanged topology, 6144×4096 texture retention, and unchanged geometry for texture-only repair. A legacy 2×2 damaged candidate was preserved and made ineligible; fixed mismatched OBJ material and authoritative texture loading.
- Browser verified original/current comparison, undo/reselect, sample hair preview, explicit accept, confirmed status after service restart, and a cut+dye sampled preview on the adopted asset. Four installed head file hashes match selected r007. Sample hair has 145,304 full strands; sparse display is not complete physical collision verification.
- Added and reproduced acceptance crash recovery: if install moves the directory before confirmation state is saved, both same-service retry and post-restart retry recover the expected identity, check hashes and require explicit user acceptance. Agent has no accept tool.
- Final regression: 285 Python tests passed, 8 skipped; 74 Node tests passed; compileall and diff checks passed. Results are recorded in the local ignored evidence folder and workbench guide. HTTP Agent tests use loopback fake services and simulated compute; actual group endpoint/model has not been tested.
- Restarted original port 8772 as a detached service, checked workbench/catalog/review HTTP responses; stopped temporary port 8778 after confirming no active work.
- [ ] Live group Agent integration: awaiting actual endpoint/protocol or group client source. Manual adjustments/review/accept remain usable; do not request Claude login for this user's selected workflow.
