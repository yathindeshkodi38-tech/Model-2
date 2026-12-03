"""Counterfactual verification engine using NearestNeighbors and Difference-in-Differences."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np
from scipy.stats import norm
from sklearn.neighbors import NearestNeighbors
from sklearn.preprocessing import StandardScaler

MIN_PRE_OBS_FOR_DID = 3
MIN_POST_OBS_FOR_DID = 3
MAX_BASELINE_NDVI_DIFF = 0.25
MAX_BASELINE_MNDWI_DIFF = 0.35
MAX_PRE_TREND_DIFF_PER_YR = 0.12


def _clean_float(val: float, decimals: int = 4) -> float:
    """Round float and snap near-zero values (< 0.005) to 0.0 to avoid '-0.00' in UI."""
    if abs(val) < 0.005:
        return 0.0
    rounded = round(float(val), decimals)
    return 0.0 if rounded == 0.0 else rounded


def _date_to_year_frac(date_str: str) -> float:
    """Convert YYYY-MM or YYYY-MM-DD string to fractional year."""
    parts = [int(x) for x in date_str[:10].split("-")]
    year = parts[0]
    month = parts[1] if len(parts) > 1 else 1
    day = parts[2] if len(parts) > 2 else 1
    return year + (month - 1) / 12.0 + (day - 1) / 365.0


def _linear_slope(dates: list[str], values: list[float]) -> float:
    """Compute ordinary least-squares slope per year."""
    if len(dates) < 2:
        return 0.0
    x = np.array([_date_to_year_frac(d) for d in dates], dtype=np.float64)
    y = np.array(values, dtype=np.float64)
    if np.ptp(x) < 0.15:
        return 0.0
    slope, _ = np.polyfit(x, y, 1)
    return float(slope)


def _compute_features(dates: list[str], ndvis: list[float], mndwis: list[float]) -> np.ndarray:
    """Extract [baseline_ndvi, baseline_mndwi, pre_trend_per_year] feature vector."""
    return np.array(
        [
            float(np.mean(ndvis)) if ndvis else 0.0,
            float(np.mean(mndwis)) if mndwis else 0.0,
            _linear_slope(dates, ndvis),
        ],
        dtype=np.float64,
    )


def _obs_key(pt: dict[str, Any]) -> str:
    return str(pt.get("acquisition_date") or pt.get("date", ""))[:10]


def run_counterfactual_analysis(
    claim: dict[str, Any],
    ts_rows: list[dict[str, Any]],
    n_neighbors: int = 5,
) -> dict[str, Any]:
    """Match claim against closest coastal control patches, test DiD assumptions, and compute DiD stats."""
    planting_iso = str(claim["claimed_planting_date"])[:10]

    claim_pts: list[dict[str, Any]] = []
    controls: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for row in ts_rows:
        if row["plot_type"] == "claim":
            claim_pts.append(row)
        elif row["plot_type"] == "control_pool" and row.get("control_id"):
            controls[str(row["control_id"])].append(row)

    claim_pts.sort(key=lambda r: str(r.get("acquisition_date") or r["date"]))
    for cid in controls:
        controls[cid].sort(key=lambda r: str(r.get("acquisition_date") or r["date"]))

    if not claim_pts:
        return {
            "has_post_planting_observations": False,
            "pre_obs_count": 0,
            "post_obs_count": 0,
            "pre_claim_ndvi": None,
            "post_claim_ndvi": None,
            "pre_claim_mndwi": None,
            "post_claim_mndwi": None,
            "did_valid": False,
            "did_assumption_issues": ["No clear-sky satellite observations retrieved for this plot."],
            "matched_control_ids": [],
            "matched_control_count": 0,
            "delta_claim": 0.0,
            "delta_controls_mean": 0.0,
            "delta_controls_std": 0.0,
            "did_effect_size": 0.0,
            "z_score": 0.0,
            "percentile_rank": 50.0,
            "p_value": 1.0,
            "pre_planting_ndvi_delta": 0.0,
            "pre_planting_mndwi_delta": 0.0,
            "post_planting_ndvi_delta": 0.0,
            "ndvi_slope_per_year": 0.0,
            "control_slope_per_year": 0.0,
            "pre_trend_diff_per_year": 0.0,
            "time_series": [],
        }

    pre_claim = [r for r in claim_pts if _obs_key(r) < planting_iso]
    post_claim = [r for r in claim_pts if _obs_key(r) >= planting_iso]

    has_post = len(post_claim) > 0
    feat_seed_pts = pre_claim if pre_claim else claim_pts[:2]
    claim_feat = _compute_features(
        [_obs_key(r) for r in feat_seed_pts],
        [float(r["ndvi"]) for r in feat_seed_pts],
        [float(r["mndwi"]) for r in feat_seed_pts],
    )

    control_ids = sorted(controls.keys())
    control_feats: list[np.ndarray] = []
    valid_control_ids: list[str] = []
    for cid in control_ids:
        pts = controls[cid]
        pre_c = [r for r in pts if _obs_key(r) < planting_iso] or pts[:2]
        if not pre_c:
            continue
        valid_control_ids.append(cid)
        control_feats.append(
            _compute_features(
                [_obs_key(r) for r in pre_c],
                [float(r["ndvi"]) for r in pre_c],
                [float(r["mndwi"]) for r in pre_c],
            )
        )

    k = min(n_neighbors, len(valid_control_ids))
    if k > 0:
        feat_matrix = np.vstack(control_feats)
        scaler = StandardScaler()
        scaled_controls = scaler.fit_transform(feat_matrix)
        scaled_claim = scaler.transform(claim_feat.reshape(1, -1))
        nn = NearestNeighbors(n_neighbors=k, metric="euclidean")
        nn.fit(scaled_controls)
        _, indices = nn.kneighbors(scaled_claim)
        matched_ids = [valid_control_ids[idx] for idx in indices[0]]
    else:
        matched_ids = []

    pre_claim_mean = float(np.mean([r["ndvi"] for r in pre_claim])) if pre_claim else float(claim_pts[0]["ndvi"])
    post_claim_mean = float(np.mean([r["ndvi"] for r in post_claim])) if post_claim else pre_claim_mean
    pre_claim_mndwi = float(np.mean([r["mndwi"] for r in pre_claim])) if pre_claim else float(claim_pts[0]["mndwi"])
    post_claim_mndwi = float(np.mean([r["mndwi"] for r in post_claim])) if post_claim else pre_claim_mndwi
    delta_claim = (post_claim_mean - pre_claim_mean) if (pre_claim and post_claim) else 0.0

    matched_deltas: list[float] = []
    matched_pre_means: list[float] = []
    matched_pre_mndwis: list[float] = []
    matched_post_means: list[float] = []
    matched_post_slopes: list[float] = []
    matched_pre_slopes: list[float] = []

    for cid in matched_ids:
        pts = controls[cid]
        pre_c = [r for r in pts if _obs_key(r) < planting_iso]
        post_c = [r for r in pts if _obs_key(r) >= planting_iso]
        if pre_c:
            pre_m = float(np.mean([r["ndvi"] for r in pre_c]))
            pre_mw = float(np.mean([r["mndwi"] for r in pre_c]))
            matched_pre_means.append(pre_m)
            matched_pre_mndwis.append(pre_mw)
            if len(pre_c) >= 3:
                matched_pre_slopes.append(
                    _linear_slope([_obs_key(r) for r in pre_c], [float(r["ndvi"]) for r in pre_c])
                )
        if pre_c and post_c:
            post_m = float(np.mean([r["ndvi"] for r in post_c]))
            matched_post_means.append(post_m)
            matched_deltas.append(post_m - float(np.mean([r["ndvi"] for r in pre_c])))
            matched_post_slopes.append(
                _linear_slope([_obs_key(r) for r in post_c], [float(r["ndvi"]) for r in post_c])
            )

    delta_controls_mean = float(np.mean(matched_deltas)) if matched_deltas else 0.0
    delta_controls_std = (
        float(np.std(matched_deltas, ddof=1)) if len(matched_deltas) >= 2 else 0.02
    )
    did_effect = (delta_claim - delta_controls_mean) if (pre_claim and post_claim and matched_deltas) else delta_claim
    z_score = (did_effect / max(delta_controls_std, 0.015)) if (pre_claim and post_claim and matched_deltas) else 0.0
    p_value = float(np.clip(2.0 * norm.sf(abs(z_score)), 0.0001, 1.0)) if (pre_claim and post_claim and matched_deltas) else 1.0

    all_deltas: list[float] = []
    for cid in valid_control_ids:
        pts = controls[cid]
        pre_c = [r for r in pts if _obs_key(r) < planting_iso]
        post_c = [r for r in pts if _obs_key(r) >= planting_iso]
        if pre_c and post_c:
            all_deltas.append(
                float(np.mean([r["ndvi"] for r in post_c])) - float(np.mean([r["ndvi"] for r in pre_c]))
            )
    percentile_rank = (
        float(np.mean([delta_claim > d for d in all_deltas]) * 100.0) if (all_deltas and post_claim and pre_claim) else 50.0
    )

    claim_post_slope = (
        _linear_slope([_obs_key(r) for r in post_claim], [float(r["ndvi"]) for r in post_claim])
        if len(post_claim) >= 2
        else 0.0
    )
    control_post_slope = float(np.mean(matched_post_slopes)) if matched_post_slopes else 0.0

    pre_ctrl_mean = float(np.mean(matched_pre_means)) if matched_pre_means else pre_claim_mean
    pre_ctrl_mndwi = float(np.mean(matched_pre_mndwis)) if matched_pre_mndwis else pre_claim_mndwi
    post_ctrl_mean = float(np.mean(matched_post_means)) if matched_post_means else post_claim_mean

    pre_ndvi_delta = pre_claim_mean - pre_ctrl_mean
    pre_mndwi_delta = pre_claim_mndwi - pre_ctrl_mndwi
    claim_pre_slope = (
        _linear_slope([_obs_key(r) for r in pre_claim], [float(r["ndvi"]) for r in pre_claim])
        if len(pre_claim) >= 3
        else 0.0
    )
    ctrl_pre_slope = float(np.mean(matched_pre_slopes)) if matched_pre_slopes else 0.0
    pre_trend_diff = claim_pre_slope - ctrl_pre_slope

    # Validate explicit DiD assumptions
    did_issues: list[str] = []
    if len(pre_claim) < MIN_PRE_OBS_FOR_DID:
        did_issues.append(
            f"Only {len(pre_claim)} pre-planting observation(s) prior to {planting_iso} (minimum {MIN_PRE_OBS_FOR_DID} required to verify baseline trend)."
        )
    if len(post_claim) < MIN_POST_OBS_FOR_DID:
        did_issues.append(
            f"Only {len(post_claim)} post-planting observation(s) available (minimum {MIN_POST_OBS_FOR_DID} required)."
        )
    if len(matched_ids) < 3 or not matched_deltas:
        did_issues.append("Insufficient ecologically matched unplanted control patches on overlapping dates.")
    if pre_claim and matched_pre_means and abs(pre_ndvi_delta) > MAX_BASELINE_NDVI_DIFF:
        did_issues.append(
            f"Baseline NDVI mismatch against matched controls (|Δ| = {abs(pre_ndvi_delta):.2f} > {MAX_BASELINE_NDVI_DIFF:.2f}; plot {pre_claim_mean:.2f} vs controls {pre_ctrl_mean:.2f})."
        )
    if pre_claim and matched_pre_mndwis and abs(pre_mndwi_delta) > MAX_BASELINE_MNDWI_DIFF:
        did_issues.append(
            f"Baseline surface wetness (MNDWI) differs sharply from controls (|Δ| = {abs(pre_mndwi_delta):.2f} > {MAX_BASELINE_MNDWI_DIFF:.2f})."
        )
    if len(pre_claim) >= 3 and matched_pre_slopes and abs(pre_trend_diff) > MAX_PRE_TREND_DIFF_PER_YR:
        did_issues.append(
            f"Pre-planting NDVI trends diverge from controls (Δslope = {pre_trend_diff:+.2f}/yr > ±{MAX_PRE_TREND_DIFF_PER_YR:.2f}/yr), violating parallel trends."
        )

    did_valid = len(did_issues) == 0

    matched_by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for cid in matched_ids:
        for pt in controls[cid]:
            matched_by_date[_obs_key(pt)].append(pt)

    aligned_series: list[dict[str, Any]] = []
    for pt in claim_pts:
        dt_key = _obs_key(pt)
        c_pts = matched_by_date.get(dt_key, [])
        c_ndvis = [float(x["ndvi"]) for x in c_pts]
        c_mndwis = [float(x["mndwi"]) for x in c_pts]
        if c_ndvis:
            q25, q75 = np.percentile(c_ndvis, [25, 75])
            ctrl_ndvi_mean = round(float(np.mean(c_ndvis)), 4)
            ctrl_ndvi_iqr = [round(float(q25), 4), round(float(q75), 4)]
            ctrl_mndwi_mean = round(float(np.mean(c_mndwis)), 4)
        else:
            ctrl_ndvi_mean = None
            ctrl_ndvi_iqr = None
            ctrl_mndwi_mean = None

        aligned_series.append(
            {
                "date": str(pt.get("acquisition_date") or pt["date"])[:10],
                "date_ym": str(pt["date"])[:7],
                "scene_id": pt.get("scene_id"),
                "claim_ndvi": round(float(pt["ndvi"]), 4),
                "control_ndvi_mean": ctrl_ndvi_mean,
                "control_ndvi_iqr": ctrl_ndvi_iqr,
                "claim_mndwi": round(float(pt["mndwi"]), 4),
                "control_mndwi_mean": ctrl_mndwi_mean,
                "valid_pixel_ratio": round(float(pt.get("valid_pixel_ratio", 0.0)), 4),
                "aoi_pixels": pt.get("aoi_pixels"),
                "clear_pixels": pt.get("clear_pixels"),
            }
        )

    return {
        "has_post_planting_observations": has_post,
        "pre_obs_count": len(pre_claim),
        "post_obs_count": len(post_claim),
        "pre_claim_ndvi": round(pre_claim_mean, 4) if pre_claim else None,
        "post_claim_ndvi": round(post_claim_mean, 4) if post_claim else None,
        "pre_claim_mndwi": round(pre_claim_mndwi, 4) if pre_claim else None,
        "post_claim_mndwi": round(post_claim_mndwi, 4) if post_claim else None,
        "did_valid": did_valid,
        "did_assumption_issues": did_issues,
        "matched_control_ids": matched_ids,
        "matched_control_count": len(matched_ids),
        "delta_claim": _clean_float(delta_claim, 4),
        "delta_controls_mean": _clean_float(delta_controls_mean, 4),
        "delta_controls_std": _clean_float(delta_controls_std, 4),
        "did_effect_size": _clean_float(did_effect, 4),
        "z_score": _clean_float(float(z_score), 2),
        "percentile_rank": round(percentile_rank, 1),
        "p_value": round(p_value, 4),
        "pre_planting_ndvi_delta": _clean_float(pre_ndvi_delta, 4),
        "pre_planting_mndwi_delta": _clean_float(pre_mndwi_delta, 4),
        "post_planting_ndvi_delta": _clean_float(post_claim_mean - post_ctrl_mean, 4),
        "ndvi_slope_per_year": _clean_float(claim_post_slope, 4),
        "control_slope_per_year": _clean_float(control_post_slope, 4),
        "pre_trend_diff_per_year": _clean_float(pre_trend_diff, 4),
        "time_series": aligned_series,
    }
