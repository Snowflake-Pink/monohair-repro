# HAIR LAB Workbench Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Rebuild the HAIR LAB workbench UI (`hair_ops/web/workbench.html` and supporting modules) on branch `feat/workbench-redesign` (from `main` `0ca1238`) with iOS 26 Liquid Glass real-time optics, sliding glass droplet switchers, draggable edge-snapping panels, auto-collapse + hover-peek sidebars, Scheme A Shear Caliper, haircut-native creative widgets, and progressive 「理发师 · 专业精调」 disclosure covering 100% of `原版工作台功能清单.md` Sections 1–7.

**Architecture:** Modular zero-build native ESM frontend. Core 3D geometry/rendering (`diy-core.mjs`, `diy-inspect.mjs`, `diy-inspector.js`, `process-viewer.js`, `hair-color.mjs`, `restyle-panel.js`, `reconstruction.js`, `server.py`) stay intact; new UI modules (`workbench-widgets.js`, `workbench-glass.js`) and standalone dual-theme `workbench-theme.css` power the full-bleed `100dvh` Liquid Glass workbench.

**Tech Stack:** Vanilla ES Modules, HTML5 Canvas 2D optical LUT shaders, Three.js, CSS custom properties, Node `node:test`, Python `pytest`.

**Spec:** `docs/superpowers/specs/2026-12-17-workbench-redesign-design.md`

---

## Global Constraints
- Keep zero-build native ESM (`python -m hair_ops serve` serves directly).
- Preserve all `DIYWorkbench` prototype/public APIs required by `tests/operations/diy-root-brush.test.mjs` and `tests/operations/unified-workflow.test.mjs`.
- Preserve all 6 operation schemas, validations, `jsonDirty` lock, `busy` lock, `RestylePanel` IDs, `ReconstructionFlow` hooks, and `?adopt=`/`?asset=`/`?restyle=` query params.
- Motion tokens: `--ease-out: cubic-bezier(0.23, 1, 0.32, 1)`, `--ease-in-out: cubic-bezier(0.77, 0, 0.175, 1)`, `--ease-drawer: cubic-bezier(0.32, 0.72, 0, 1)`. Zero `transition: all`, zero `scale(0)` entrances, `@media (hover: hover) and (pointer: fine)` hover gating, `@media (prefers-reduced-motion: reduce)` fallbacks.

## Review Focus
1. Out-of-range valid numeric values imported from JSON (e.g. `height_below_nose_mm = 320` vs `40–220mm` visual ruler): visual track clamps cleanly while exact value stays preserved and editable in 「理发师 · 专业精调」.
2. Disabled segments in `LiquidGlassSegmented` (`mode-process` / `mode-compare` before preview): clicking or sliding cannot select disabled buttons.
3. Three.js WebGL `drawImage(renderer.domElement)` sampling inside `setAnimationLoop`: runs synchronously right after `renderer.render(...)` so refraction samples fresh hair frames without blank buffers.
4. `ReconstructionFlow` startup inert toggle on `main.lab-layout` + `#restyle-panel` inside drawer Tab 3: `?restyle=<id>` auto-opens drawer Tab 3; clicking `重建我的头部` opens reconstruction overlay cleanly.
5. `DIYWorkbench` headless instantiation in `tests/operations/*.test.mjs`: `Object.create(DIYWorkbench.prototype)` and `appendStep` / `setRootBrush` / `selectRegion` remain DOM-free safe on prototype methods.

---

### Task 1: Creative Haircut Widgets & Pure Math (`workbench-widgets.js` + unit tests)
- **Files:** Create `hair_ops/web/workbench-widgets.js`, `tests/operations/workbench-widgets.test.mjs`
- **Deliverables:** Pure math (`snapValue`, `clampRange`, `ratioForValue`, `valueForRatio`, `computeEdgeSnap`, `permStrandPaths`) + DOM builders (`createHeadPartitionMap`, `createCombRuler`, `createTiltHorizon`, `createElevationProtractor`, `createThinningWidget`, `createPermRodAndStrandWidget`, `createDyePigmentWidget`, `createShearCaliper`, `animateFlipList`, `triggerToolPulse`).
- **Verify:** `node --test tests/operations/workbench-widgets.test.mjs` passes.

### Task 2: iOS 26 Liquid Glass Optics, Sliding Droplets & Drag/Peek (`workbench-glass.js`)
- **Files:** Create `hair_ops/web/workbench-glass.js`
- **Deliverables:** `LiquidGlassOptics` (0.5× squircle LUT refraction + RGB dispersion + curved specular reflections + pointer glint), `LiquidGlassSegmented` (continuous slide + spring squish + 2× Retina label-strip refraction + disabled guard), `DragManager` (magnetic edge snapping + preview guides), `HoverAutoCollapse` (auto-collapse in process/compare + hover-area peek).
- **Verify:** `node --check hair_ops/web/workbench-glass.js`.

### Task 3: Standalone Dual-Theme CSS & Semantic Full-Bleed HTML (`workbench-theme.css`, `workbench.html`)
- **Files:** Overwrite `hair_ops/web/workbench-theme.css`, `hair_ops/web/workbench.html`
- **Deliverables:** Dark Salon (default) + Light Studio palettes, Liquid Glass layered rules, `100dvh` zero-scroll shell, Scheme A Shear Caliper popover, 3-tab slide-over drawer (`方案与模板`, `结果与历史`, `目标规划 / 视频` with all `#restyle-*` hooks), responsive tablet/mobile layout, zero legacy `style.css` link.

### Task 4: Wire Workbench Logic (`diy-editor.js`, `diy-workbench.js`, `diy-local-brush.js`, `app.js`)
- **Files:** Update `hair_ops/web/diy-editor.js`, `hair_ops/web/diy-workbench.js`, `hair_ops/web/diy-local-brush.js`, `hair_ops/web/app.js`
- **Deliverables:** All 6 operations wired to haircut-native widgets + persistent 「理发师 · 专业精调」 layer; FLIP step list + tool pulse; `[`/`]` & `Shift+wheel` in-place brush resize; `LiquidGlassOptics` hooked into Three.js loop; `RestylePanel` & `ReconstructionFlow` & `lab.html` & `detail` view & URL query params fully wired.
- **Verify:** `node --test tests/operations/*.test.mjs` and `.venv/bin/pytest tests/operations/` pass 100%.

### Task 5: Cleanup Demo Files & Browser E2E Verification
- **Files:** Delete `hair_ops/web/workbench-layout-demo.html`, `hair_ops/web/controls-motion-demo.html`, `hair_ops/web/workbench-liquid-glass-demo.html`.
- **Verify:** Start local server, test `workbench.html` end-to-end in browser subagent (themes, sliding droplets, Shear Caliper, all 6 operation editors + pro disclosure, edge-snap dragging, 3-tab drawer, zero console errors), re-run full test suite, stop test server.
