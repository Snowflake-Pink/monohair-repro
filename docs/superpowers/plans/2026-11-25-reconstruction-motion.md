# Reconstruction Motion Implementation Plan

> Execute inline with executing-plans in the existing isolated `codex/face-head-adapter` worktree. User explicitly authorized skill installation and implementation; preserve the unrelated 11-18 plan.

**Goal:** Rich, coherent capture-to-review animation driven by real job evidence.
**Architecture:** Pure motion/replay state, disposable Three.js effects, GSAP presentation controller; existing job/review APIs remain authoritative.
**Tech Stack:** Existing Three.js WebGL, locally vendored GSAP 3.15.1, vanilla JS/CSS, Node tests.

- [x] Install animate/choreograph, gsap-core/timeline/performance, threejs-shaders/animation using skill-installer; read applicable skills.
- [x] Add meaningful tests in `tests/operations/reconstruction-motion.test.mjs`: identical elapsed motion at30/60fps, paused/hidden no catchup, stage reset of unknown progress, replay cannot expose final GLB before recorded artifact event, frame/video sampling bounded. Observe failure, implement pure helpers in `hair_ops/web/reconstruction-motion-core.mjs`, then verify.
- [x] Vendor checksum-verified GSAP and original license notices, add scoped lifecycle controller in `reconstruction-motion.js` with show/stage/frame/pause/hide/dispose and no unbounded global tween creation.
- [x] Add `reconstruction-effects.js`: silver orbit apparatus, generic acquisition particles, bounded observation rays, scan plane; generate point/line layers only from actual loaded mesh. Update with elapsed seconds, dispose all owned resources.
- [x] Integrate effects into `reconstruction-view.js`, replace index reveal by y-position shader reveal, retain material switch/hair/camera APIs and guard stale loads.
- [x] Integrate phase panels, three video channels, real numeric dashboard, replay controls and transitions in `reconstruction.js` / CSS. Add real-history replay to head review. Replay cancellation/back must never accept or mutate job.
- [x] Run Node tests and affected Python HTTP tests; browser view real historical frames and actual GLBs via replay, verify pause/resume/back, review/enter continuity and mobile/reduced-motion behavior. Save screenshots and local evidence, document actual results and known limits.


## Verified delivery

- Seven local skills installed from official GitHub repositories with skill-installer: Emil animate/choreograph, GSAP core/timeline/performance, CloudAI-X shaders/animation. Existing UI UX Pro Max retained.
- GSAP3.15.1 official npm tarball SHA512 matches registry integrity; browser uses the original ESM index/core/CSSPlugin with preserved copyright headers and individual SHA256 records. UMD import did not work in this browser environment and was replaced; no UMD file remains.
- Six new behavioral tests were red before implementation. Final Node regression:80 passed. Affected Python HTTP/revision regression:10 passed. Syntax and diff checks passed.
- Actual completed capture eda6801559404ff3ae0a7eb0d2490ec9 replayed its519 observed frames and180 selected/masked/registered views; no new photogrammetry job claimed. Real scan and photo-textured head loaded only after their recorded artifact events.
- Browser verified pause at19.2s remains19.2s after450ms, resumed to20.6s, and arbitrary phase seek/back. Desktop1440×900 and mobile390×844 checked; mobile shell width equals viewport390px. Photo/clay, return to review, and explicit Enter Workbench worked. Console had no new errors/warnings after ESM correction.
- Normal UI transitions finish to readable state when paused. Bounded36 spatial photos,1300 abstract particles,10000 sampled real mesh vertices, and80 filmstrip thumbnails. Anonymous pre-mesh particles are explicitly stage illustration, never a synthesized face or solver point cloud.
- Evidence and test output are local/ignored under integrations/photo_head/runs/motion-validation-20261125/. Original videos, head geometry, textures and reconstruction engine were not modified.
