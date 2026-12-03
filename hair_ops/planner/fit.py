"""Fit a short sequence of cut operations to a target length map.

Cut operations only ever shorten, and each one's keep length does not depend
on the cuts before it, so a strand ends at the minimum over the operations
that select it. The planner therefore builds the plan one operation at a
time: every stage adds the (section, family, parameters) that removes the most
remaining error, where cutting below the target is charged `over_weight`
times more than leaving hair too long. Operations approach the target from
above, like a stylist who leaves length and refines.

Thinning, perm and dye are never proposed; a `base_operations` prefix may
contain cut-type operations of any kind and is kept as is.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import time

import numpy as np
from scipy.optimize import minimize

from ..plan import validate_plan
from . import metrics, sections
from .families import FAMILIES, family_of, problem
from .forward import cut_to, keep_lengths, selection_mask, wanted_lengths


@dataclass
class Options:
    max_steps: int = 8                  # operations this call may add
    tol_mm: float = 2.                  # a strand within this of its target counts as done
    over_weight: float = 25.            # cost of cutting too short, relative to leaving too long
    min_gain_mm: float = .5             # an operation must improve the RMS length error over all strands by this much
    min_keep_length_mm: float = 20.     # protection written into every operation (hair_ops default)
    margin_mm: float = 0.               # extra length to leave everywhere
    families: tuple = ("uniform", "level", "stationary", "plane", "lifted")
    hypotheses: int = 48
    exact_checks: int = 3
    min_section_strands: int = 12
    polish: bool = True
    refit_rounds: int = 2
    rounds: int = 3                     # grow / refit / prune passes
    seed: int = 7


@dataclass
class Candidate:
    operation: dict
    family: object
    section: sections.Section
    mask: np.ndarray
    gain: float
    keep: np.ndarray
    fitted_section: bool = False

    def score(self):
        # near ties go to the simpler operation and to a named section
        return self.gain * (1 - .01 * self.family.rank) * (.99 if self.fitted_section else 1.)


@dataclass
class Proposal:
    plan: dict
    steps: list
    metrics: dict
    curve: list
    infeasible_strands: int
    elapsed_seconds: float
    options: dict = field(default_factory=dict)


def _rho(error, over_weight):
    return np.where(error >= 0, 1., over_weight) * error * error


def _evaluate(pb, family, operation, section, mask):
    wanted = wanted_lengths(pb.sample, operation, pb.current, mask)
    keep, _ = cut_to(pb.current, wanted, mask, operation["min_keep_length_mm"] / 1000)
    gain = float(np.sum(_rho(pb.current[mask] - pb.target[mask], pb.over_weight) - _rho(keep[mask] - pb.target[mask], pb.over_weight)))
    return Candidate(operation, family, section, mask, gain, keep), wanted


def _search(pb, family, section, mask, rng, options):
    """Best operation of one family on one section, plus its variant on the box around the strands it explains."""
    sec = np.flatnonzero(mask)
    needs = pb.current[sec] - pb.target[sec] > pb.tol
    act = sec[needs]
    if len(act) < options.min_section_strands:
        return None
    params, wanted = family.hypotheses(pb, sec, act, rng, options.hypotheses)
    if not len(params):
        return None
    current, target = pb.current[sec], pb.target[sec]
    keep = np.where((wanted >= pb.min_keep - 1e-12) & (wanted < current - 1e-10), wanted, current)
    gain = (_rho(current - target, pb.over_weight) - _rho(keep - target, pb.over_weight)).sum(1)
    explained = ((np.abs(wanted - target) <= pb.tol) & needs).sum(1)
    most_explained = int(np.argmax(explained))
    best, tried = None, []
    for h in dict.fromkeys([*np.argsort(-gain)[:options.exact_checks], most_explained]):
        operation = {**family.operation(pb, params[h]), "min_keep_length_mm": options.min_keep_length_mm}
        candidate, exact = _evaluate(pb, family, operation, section, mask)
        tried.append((h, candidate, exact))
        if best is None or candidate.score() > best.score():
            best = candidate
    # The same operation on a box around the strands it explains, wherever they are
    # on the head: this is how a section outside the standard partings is found.
    needing, everywhere = pb.current - pb.target > pb.tol, np.ones(pb.sample.count, dtype=bool)
    for h, candidate, _ in tried:
        if h != most_explained and candidate is not best:
            continue
        exact = wanted_lengths(pb.sample, candidate.operation, pb.current, everywhere)
        members = needing & (np.abs(exact - pb.target) <= pb.tol)
        if (members & mask).sum() < options.min_section_strands:
            continue
        harmed = (exact >= pb.min_keep) & (exact < pb.current - 1e-10) & (exact < pb.target - pb.tol)
        for tight in (sections.box(pb.sample, members, harmed), sections.box(pb.sample, members, harmed, height_first=True),
                      sections.box(pb.sample, members), sections.box(pb.sample, members & mask, harmed & mask)):
            tight_mask = selection_mask(pb.sample, tight.selection())
            if np.array_equal(tight_mask, mask) or not tight.selection():
                continue
            if pb.allowed is not None and (tight_mask & ~pb.allowed).any():
                continue
            boxed = _evaluate(pb, family, candidate.operation, tight, tight_mask)[0]
            boxed.fitted_section = True
            if boxed.score() > best.score():
                best = boxed
    return best


def _polish(pb, candidate):
    """Local search on the exact objective, starting from the minimal-sample estimate."""
    family = candidate.family
    x0, scale = family.encode(pb, candidate.operation)

    def cost(x):
        operation = family.decode(pb, x, candidate.operation)
        return 0. if operation is None else -_evaluate(pb, family, operation, candidate.section, candidate.mask)[0].gain

    simplex = np.vstack((x0, x0 + np.diag(scale)))
    result = minimize(cost, x0, method="Nelder-Mead",
                      options={"initial_simplex": simplex, "maxfev": 60 * len(x0), "xatol": 1e-3, "fatol": 1e-12})
    operation = family.decode(pb, result.x, candidate.operation)
    if operation is None:
        return candidate
    polished = _evaluate(pb, family, operation, candidate.section, candidate.mask)[0]
    polished.fitted_section = candidate.fitted_section
    return polished if polished.gain > candidate.gain else candidate


def _widen(pb, candidate, library):
    """Prefer the broadest standard section on which the operation does the same job."""
    for section, mask in sorted(library, key=lambda item: -item[1].sum()):
        if mask.sum() <= candidate.mask.sum():
            break
        if (mask & candidate.mask).sum() == candidate.mask.sum() and (pb.allowed is None or not (mask & ~pb.allowed).any()):
            wider = _evaluate(pb, candidate.family, candidate.operation, section, mask)[0]
            if wider.gain >= candidate.gain * (1 - 1e-3):
                return wider
    return candidate


def _order(operation):
    family = family_of(operation)
    return {"level": 0, "plane": 0, "lifted": 1, "stationary": 2, "uniform": 3}.get(family.name if family else "", 4)


def _step_id(index, operation, taken):
    name = f"s{index:02d}_{family_of(operation).name}"
    while name in taken:
        name += "x"
    taken.add(name)
    return name


def fit_plan(sample, target, options=None, *, base_operations=(), focus=None):
    """Plan cuts that bring `sample` to `target` (keep length per sampled strand, metres).

    `base_operations` are kept in front and already count towards the result;
    `focus` is an optional selection (regions, azimuth_deg, root_height_mm) that
    new operations must stay inside.
    """
    options = options or Options()
    began = time.perf_counter()
    rng = np.random.default_rng(options.seed)
    target = np.asarray(target, float)
    infeasible = int(np.count_nonzero(target > sample.length + 1e-6))        # hair cannot be grown
    goal = np.minimum(target + options.margin_mm / 1000, sample.length)
    base = [dict(op) for op in base_operations]
    current = keep_lengths(sample, base)
    pb = problem(sample, goal, current, tol=options.tol_mm / 1000, min_keep=options.min_keep_length_mm / 1000,
                 over_weight=options.over_weight)
    min_gain = sample.count * (options.min_gain_mm / 1000) ** 2
    families = [FAMILIES[name] for name in options.families]
    library = sections.dictionary(sample, options.min_section_strands)
    if focus is not None:
        pb.allowed = selection_mask(sample, focus)
        whole = sections.Section(tuple(focus.get("regions", ["all"])), tuple(focus["azimuth_deg"]) if "azimuth_deg" in focus else None,
                                 tuple(focus["root_height_mm"]) if "root_height_mm" in focus else None)
        library = [(whole, pb.allowed)] + [(section, mask) for section, mask in library
                                           if not (mask & ~pb.allowed).any() and not np.array_equal(mask, pb.allowed)]

    def progress(count, event):
        m = metrics.compare(pb.current, goal, sample.length, tol_mm=options.tol_mm)
        return {"operations": count, "event": event, "mean_abs_mm": m["mean_abs_mm"], "too_long_mean_mm": m["too_long_mean_mm"],
                "too_short_fraction": m["too_short_fraction"], "within_tol_fraction": m["within_tol_fraction"]}

    def with_selection(candidate):
        selection = candidate.section.selection()
        return {**candidate.operation, **({"selection": selection} if selection else {})}

    def without(k=None):
        return base + [with_selection(c) for i, c in enumerate(chosen) if i != k]

    def grow():
        """Add operations while one of them still removes a real share of the error."""
        added, cache = 0, {}
        pb.current = keep_lengths(sample, without())
        while len(chosen) < options.max_steps:
            best = None
            for index, (section, mask) in enumerate(library):
                if np.sum(_rho(pb.current[mask] - goal[mask], options.over_weight)) < min_gain:
                    continue                                        # nothing left here worth an operation
                for family in families:
                    key = (index, family.name)
                    if key not in cache:
                        cache[key] = _search(pb, family, section, mask, rng, options)
                    candidate = cache[key]
                    if candidate is not None and (best is None or candidate.score() > best.score()):
                        best = candidate
            if best is None or best.gain < min_gain:
                break
            if options.polish:
                best = _polish(pb, best)
            best = _widen(pb, best, library)
            chosen.append(best)
            added += 1
            pb.current = best.keep
            for key in [key for key in cache if (library[key[0]][1] & best.mask).any()]:
                del cache[key]                                      # their remaining error changed
            curve.append(progress(len(base) + len(chosen), "add"))
        return added

    def refit():
        """A stage is chosen while later sections are still uncut, so it leans towards them.
        Revisit every operation with all the others in place."""
        for _ in range(options.refit_rounds):
            for k, candidate in enumerate(chosen):
                pb.current = keep_lengths(sample, without(k))
                again = _evaluate(pb, candidate.family, candidate.operation, candidate.section, candidate.mask)[0]
                again.fitted_section = candidate.fitted_section
                again = _polish(pb, again)
                fresh = _search(pb, candidate.family, candidate.section, candidate.mask, rng, options)
                if fresh is not None and np.array_equal(fresh.mask, candidate.mask) and fresh.gain > again.gain:
                    fresh.section, fresh.fitted_section = candidate.section, candidate.fitted_section
                    again = _polish(pb, fresh)
                chosen[k] = again

    def prune():
        """Drop operations that the others made redundant."""
        removed = 0
        while len(chosen) > 1:
            reference = metrics.loss(keep_lengths(sample, without()), goal, options.over_weight)
            costs = [metrics.loss(keep_lengths(sample, without(k)), goal, options.over_weight) - reference for k in range(len(chosen))]
            if min(costs) >= .25 * min_gain:
                break
            del chosen[int(np.argmin(costs))]
            removed += 1
        return removed

    chosen, curve = [], [progress(len(base), "start")]
    for round_index in range(options.rounds):
        if not grow() and round_index:
            break
        if options.polish and len(chosen) > 1:
            refit()
        prune()
        pb.current = keep_lengths(sample, without())
        curve.append(progress(len(base) + len(chosen), "refit"))
    operations = [with_selection(c) for c in chosen]
    operations.sort(key=_order)
    taken = {op["id"] for op in base}
    operations = [{"id": _step_id(len(base) + k + 1, op, taken), **op} for k, op in enumerate(operations)]
    plan = {"schema_version": "1.0", "asset_id": sample.asset_id, "units": "mm",
            "coordinate_system": "blender_z_up_centered_v1", "operations": base + operations}
    if plan["operations"]:                                      # an empty plan means the target needs no cut
        validate_plan(plan)
    keep, records = keep_lengths(sample, plan["operations"], detail=True)
    steps = [{"id": op["id"], "type": op["type"], "family": family_of(op).name if family_of(op) else None,
              "section": sections.describe(op.get("selection", {})), "changed_strands": record["changed_strands"],
              "mean_removed_mm": record["mean_removed_mm"]} for op, record in zip(plan["operations"], records)]
    return Proposal(plan, steps, metrics.compare(keep, target, sample.length, tol_mm=options.tol_mm), curve, infeasible,
                    time.perf_counter() - began, asdict(options))
