"""Fit the project's first-order EFFECTIVE curvature model from a CSV.

This fits observable net curvature retention, not chemical rate constants or
independently identified stiffness. Synthetic data never becomes experiment data.
"""
from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares

from . import io
from .geometry import helix_parameters


COLUMNS = ("rod_diameter_mm", "pitch_mm", "time_s", "washes", "initial_curvature_m_inv", "measured_curvature_m_inv")


def fit_csv(path, *, data_source="unverified", fixed_wash_decay=20.):
    if data_source not in ("experiment", "synthetic", "unverified"):
        raise ValueError("data_source must be experiment, synthetic or unverified")
    rows = []
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or set(reader.fieldnames) != set(COLUMNS):
            raise ValueError("CSV header must contain exactly: " + ",".join(COLUMNS))
        for number, row in enumerate(reader, 2):
            try:
                values = [float(row[key]) for key in COLUMNS]
            except (ValueError, TypeError) as exc:
                raise ValueError(f"CSV row {number} has invalid numbers") from exc
            if not np.isfinite(values).all():
                raise ValueError(f"CSV row {number} has nonfinite numbers")
            diameter, pitch, time_s, washes, initial, observed = values
            if not (4 <= diameter <= 150 and 0 <= pitch <= 100 and time_s >= 0 and washes >= 0 and washes.is_integer() and initial >= 0 and observed >= 0):
                raise ValueError(f"CSV row {number} is outside the supported domain")
            rows.append(values)
            if len(rows) > 10000:
                raise ValueError("CSV is limited to 10000 measurements per material/recipe batch")
    if len(rows) < 4:
        raise ValueError("at least four measurements are needed")
    data = np.asarray(rows)
    diameter, pitch, t, washes, initial, observed = data.T
    if len(np.unique(t[t > 0])) < 3:
        raise ValueError("need at least three distinct positive treatment times to identify rate and saturation")
    target = np.array([helix_parameters(d, p)[0] for d, p in zip(diameter, pitch)])
    if np.max(np.abs(target-initial)) < 1e-6:
        raise ValueError("rod and initial curvature are indistinguishable")
    # Require overlapping times across wash counts, so wash loss cannot merely
    # stand in for an unrelated difference in exposure time.
    wash_levels = np.unique(washes)
    fit_wash = len(wash_levels) >= 2 and any(len(np.unique(washes[t == time])) >= 2 for time in np.unique(t))
    if not np.isfinite(fixed_wash_decay) or fixed_wash_decay <= 0:
        raise ValueError("fixed wash decay must be positive")
    def predict(x):
        tau, maximum = np.exp(x[0]), x[1]
        wash_tau = np.exp(x[2]) if fit_wash else fixed_wash_decay
        amount = maximum * (-np.expm1(-t/tau)) * np.exp(-washes/wash_tau)
        return initial + amount * (target-initial)
    x0 = [np.log(max(1., np.median(t[t > 0]))), .8] + ([np.log(20.)] if fit_wash else [])
    lower = [np.log(.01), 0.] + ([np.log(.01)] if fit_wash else [])
    upper = [np.log(1e7), 1.] + ([np.log(1e6)] if fit_wash else [])
    scale = max(1., float(np.ptp(observed)))
    result = least_squares(lambda x: (predict(x)-observed)/scale, x0, bounds=(lower, upper), loss="soft_l1", f_scale=.1,
                           xtol=1e-12, ftol=1e-12, gtol=1e-12, max_nfev=4000)
    if not result.success:
        raise ValueError("kinetics fit did not converge: " + result.message)
    rank = int(np.linalg.matrix_rank(result.jac))
    if rank < len(x0):
        raise ValueError("measurement design cannot identify the requested parameters")
    predicted = predict(result.x)
    warnings = []
    if not fit_wash:
        warnings.append("wash decay was not identified; a fixed default is retained")
    if data_source != "experiment":
        warnings.append("no experimental validation: data_source=" + data_source)
    if np.any(np.isclose(result.x, lower, atol=1e-4)) or np.any(np.isclose(result.x, upper, atol=1e-4)):
        warnings.append("a fitted parameter is on its bound; expand the experiment's treatment times")
    return {"schema_version": "1.0", "model": "first_order_effective_curvature", "data_source": data_source,
            "input_sha256": io.digest(path), "measurement_count": len(rows),
            "parameters": {"tau_set_s": float(np.exp(result.x[0])), "max_setting": float(result.x[1]),
                           "wash_decay_cycles": float(np.exp(result.x[2])) if fit_wash else float(fixed_wash_decay)},
            "wash_decay_fitted": bool(fit_wash), "jacobian_condition": float(np.linalg.cond(result.jac)),
            "rmse_curvature_m_inv": float(np.sqrt(np.mean((predicted-observed)**2))),
            "max_error_curvature_m_inv": float(np.max(np.abs(predicted-observed))),
            "observed_curvature_m_inv": observed.tolist(), "predicted_curvature_m_inv": predicted.tolist(),
            "warnings": warnings, "prediction_validation": "training fit only; independent measurements still required",
            "identifiability": "max_setting captures net retention; chemical setting and mechanical spring-back are not separately identified"}


def write_template(path):
    path = Path(path)
    with path.open("x", encoding="utf-8", newline="") as stream:
        csv.writer(stream).writerow(COLUMNS)
