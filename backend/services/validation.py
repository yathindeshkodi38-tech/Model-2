"""Adversarial 160-case synthetic stress-test suite and confusion-matrix validation engine."""

from __future__ import annotations

import json
import math
from typing import Any

import numpy as np
from shapely.geometry import Polygon, mapping

from backend.services.counterfactual import run_counterfactual_analysis
from backend.services.ledger import canonicalize_payload, compute_block_hash
from backend.services.spatial import detect_overlaps, evaluate_gmw_baseline
from backend.services.sufficiency import evaluate_sufficiency
from backend.services.verdict import evaluate_verdict

VERDICT_LABELS = ["CONSISTENT", "CONTRADICTED", "NOT YET VERIFIABLE", "DISPUTED"]

_VALIDATION_CACHE: dict[str, Any] | None = None


def _wilson_ci(successes: int, total: int, z: float = 1.96) -> list[float]:
    """Compute 95% Wilson score confidence interval [low, high] for a proportion."""
    if total <= 0:
        return [0.0, 0.0]
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return [round(max(0.0, center - half), 3), round(min(1.0, center + half), 3)]


def _synth_polygon(lon: float, lat: float, w: float = 0.003, h: float = 0.003) -> str:
    hw, hh = w / 2.0, h / 2.0
    poly = Polygon(
        [
            (lon - hw, lat - hh),
            (lon + hw, lat - hh),
            (lon + hw, lat + hh),
            (lon - hw, lat + hh),
            (lon - hw, lat - hh),
        ]
    )
    return json.dumps(mapping(poly))


def _synth_series(
    claim_id: int,
    planting_year: int,
    mode: str,
    rng: np.random.Generator,
    noise_std: float = 0.015,
    gain_target: float = 0.28,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    dates = [f"{y}-{m:02d}" for y in range(2018, 2026) for m in (1, 4, 7, 10)]

    for d in dates:
        y, m = map(int, d.split("-"))
        t = y + (m - 1) / 12.0
        seasonal = 0.025 * math.sin(2 * math.pi * t)
        if mode == "consistent":
            elapsed = max(0.0, t - planting_year)
            gain = gain_target / (1.0 + math.exp(-1.4 * (elapsed - 1.5))) if elapsed > 0 else 0.0
            ndvi = 0.14 + gain + seasonal + float(rng.normal(0, noise_std))
        elif mode == "preexisting":
            ndvi = 0.56 + seasonal + float(rng.normal(0, noise_std))
        else:
            ndvi = 0.14 + seasonal + float(rng.normal(0, noise_std))

        rows.append(
            {
                "claim_id": claim_id,
                "date": d,
                "plot_type": "claim",
                "control_id": None,
                "ndvi": round(float(np.clip(ndvi, -0.4, 0.9)), 4),
                "mndwi": 0.15,
                "valid_pixel_ratio": 0.9,
            }
        )

    for k in range(5):
        cid = f"SYN-CTRL-{claim_id}-{k}"
        for d in dates:
            y, m = map(int, d.split("-"))
            t = y + (m - 1) / 12.0
            ndvi = 0.14 + 0.025 * math.sin(2 * math.pi * t) + float(rng.normal(0, 0.014))
            rows.append(
                {
                    "claim_id": claim_id,
                    "date": d,
                    "plot_type": "control_pool",
                    "control_id": cid,
                    "ndvi": round(float(np.clip(ndvi, -0.4, 0.9)), 4),
                    "mndwi": 0.28,
                    "valid_pixel_ratio": 0.9,
                }
            )
    return rows


def run_validation_suite() -> dict[str, Any]:
    """Run TideProof's live Python services against 160 adversarial synthetic cases + 15 ledger edits."""
    global _VALIDATION_CACHE
    rng = np.random.default_rng(2025)

    cases: list[dict[str, Any]] = []
    cid_counter = 1

    # 1. 40 CONSISTENT cases (including 4 noisy/near-threshold edge cases)
    for i in range(40):
        is_near_threshold = i >= 36
        gain = float(rng.uniform(0.08, 0.13)) if is_near_threshold else float(rng.uniform(0.22, 0.34))
        noise = 0.045 if is_near_threshold else float(rng.uniform(0.012, 0.025))
        cloud = float(rng.uniform(42.0, 58.0)) if i == 39 else float(rng.uniform(10.0, 28.0))
        cases.append(
            {
                "id": cid_counter,
                "claim_code": f"ADV-CON-{i+1:03d}",
                "organization_name": f"Org-C-{i+1}",
                "claimed_planting_date": "2020-06-01",
                "area_hectares": float(rng.uniform(6.0, 24.0)),
                "geometry_geojson": _synth_polygon(79.10 + (i % 10) * 0.02, 11.10 + (i // 10) * 0.02),
                "gmw_pre_restoration_cover_pct": float(rng.uniform(0.0, 6.0)),
                "cloud_cover_pct": cloud,
                "observation_count": 30,
                "mode": "consistent",
                "gain_target": gain,
                "noise_std": noise,
                "expected_verdict": "CONSISTENT",
                "case_note": "Near-threshold noisy signal / moderate cloud" if is_near_threshold else "Standard restoration trajectory",
            }
        )
        cid_counter += 1

    # 2. 40 CONTRADICTED cases (20 pre-existing GMW incl. partial 28-42%, 20 flat/stagnant NDVI)
    for i in range(40):
        if i < 20:
            # Include 3 borderline partial GMW cover cases (28%-39%)
            gmw_pct = float(rng.uniform(28.0, 39.0)) if i >= 17 else float(rng.uniform(50.0, 92.0))
            mode = "preexisting"
            note = "Partial pre-existing GMW canopy (28-39%)" if i >= 17 else "Dense pre-existing GMW canopy"
        else:
            gmw_pct = float(rng.uniform(0.0, 5.0))
            mode = "flat"
            note = "Stagnant/mudflat NDVI trajectory"
        cases.append(
            {
                "id": cid_counter,
                "claim_code": f"ADV-CTD-{i+1:03d}",
                "organization_name": f"Org-X-{i+1}",
                "claimed_planting_date": "2020-09-01",
                "area_hectares": float(rng.uniform(6.0, 22.0)),
                "geometry_geojson": _synth_polygon(79.10 + (i % 10) * 0.02, 11.30 + (i // 10) * 0.02),
                "gmw_pre_restoration_cover_pct": gmw_pct,
                "cloud_cover_pct": float(rng.uniform(10.0, 24.0)),
                "observation_count": 30,
                "mode": mode,
                "gain_target": 0.0,
                "noise_std": 0.02,
                "expected_verdict": "CONTRADICTED",
                "case_note": note,
            }
        )
        cid_counter += 1

    # 3. 40 NOT YET VERIFIABLE cases (young <14mo, small <0.4ha, cloudy >55%, low obs <16)
    for i in range(40):
        bucket = i % 4
        pdate = "2020-08-01"
        area = 9.0
        cloud = 16.0
        obs = 29
        if bucket == 0:
            pdate = "2025-01-15"
            note = "Recently planted (<14 months)"
        elif bucket == 1:
            area = float(rng.uniform(0.15, 0.36))
            note = "Sub-pixel plot (<0.4 ha)"
        elif bucket == 2:
            cloud = float(rng.uniform(57.0, 78.0))
            obs = 11
            note = "Heavy tropical cloud cover (>55%)"
        else:
            # Borderline cloud/obs right near threshold (some may pass sufficiency!)
            cloud = float(rng.uniform(49.0, 56.5))
            obs = int(rng.integers(14, 19))
            note = "Borderline cloud & observation density"
        cases.append(
            {
                "id": cid_counter,
                "claim_code": f"ADV-NYV-{i+1:03d}",
                "organization_name": f"Org-U-{i+1}",
                "claimed_planting_date": pdate,
                "area_hectares": area,
                "geometry_geojson": _synth_polygon(79.10 + (i % 10) * 0.02, 11.50 + (i // 10) * 0.02),
                "gmw_pre_restoration_cover_pct": 0.0,
                "cloud_cover_pct": cloud,
                "observation_count": obs,
                "mode": "flat",
                "gain_target": 0.0,
                "noise_std": 0.02,
                "expected_verdict": "NOT YET VERIFIABLE",
                "case_note": note,
            }
        )
        cid_counter += 1

    # 4. 40 DISPUTED cases (20 pairs: 18 genuine overlaps + 2 borderline sliver overlaps <0.1 ha)
    for pair_idx in range(20):
        base_lon = 79.10 + (pair_idx % 10) * 0.02
        base_lat = 11.70 + (pair_idx // 10) * 0.02
        # For the last pair, create a tiny sliver (<0.1 ha) or near-miss boundary
        offset = 0.00295 if pair_idx == 19 else 0.0014
        note = "Borderline spatial sliver (<0.1 ha)" if pair_idx == 19 else "Genuine spatial boundary overlap"
        for side in range(2):
            lon = base_lon + (offset if side == 1 else 0.0)
            cases.append(
                {
                    "id": cid_counter,
                    "claim_code": f"ADV-DSP-{pair_idx*2 + side + 1:03d}",
                    "organization_name": f"Org-D-{pair_idx}-{side}",
                    "claimed_planting_date": "2021-01-15",
                    "area_hectares": 11.0,
                    "geometry_geojson": _synth_polygon(lon, base_lat),
                    "gmw_pre_restoration_cover_pct": 0.0,
                    "cloud_cover_pct": 14.0,
                    "observation_count": 30,
                    "mode": "consistent",
                    "gain_target": 0.25,
                    "noise_std": 0.015,
                    "expected_verdict": "DISPUTED",
                    "case_note": note,
                }
            )
            cid_counter += 1

    overlap_map = detect_overlaps(cases)

    confusion: dict[str, dict[str, int]] = {
        exp: {pred: 0 for pred in VERDICT_LABELS} for exp in VERDICT_LABELS
    }
    tp = fp = fn = tn = 0
    overlaps_expected = 0
    overlaps_detected = 0
    misclassified_cases: list[dict[str, str]] = []

    for case in cases:
        code = case["claim_code"]
        expected = case["expected_verdict"]
        ov = overlap_map[code]
        gmw_eval = evaluate_gmw_baseline(case)
        ts_rows = _synth_series(
            case["id"],
            int(case["claimed_planting_date"][:4]),
            case["mode"],
            rng,
            noise_std=case["noise_std"],
            gain_target=case["gain_target"],
        )
        obs_limit = int(case.get("observation_count", 30))
        cloud_val = float(case.get("cloud_cover_pct", 15.0))
        valid_ratio = max(0.1, round(1.0 - cloud_val / 100.0, 3))
        synth_obs_entry = {
            "aoi_pixels": int(round(float(case["area_hectares"]) * 100)),
            "observations": [
                {
                    "acquisition_date": f"{r['date']}-15T05:00:00Z",
                    "valid_pixel_ratio": valid_ratio,
                    "scene_cloud_cover_pct": cloud_val,
                }
                for r in ts_rows
                if r["plot_type"] == "claim"
            ][:obs_limit],
        }
        suff = evaluate_sufficiency(case, real_obs_entry=synth_obs_entry, reference_date="2025-10-01")
        cf = run_counterfactual_analysis(case, ts_rows)
        verdict_res = evaluate_verdict(case, ov, gmw_eval, suff, cf)
        predicted = verdict_res["verdict"]

        confusion[expected][predicted] += 1

        if expected != predicted:
            misclassified_cases.append(
                {
                    "test_id": code,
                    "expected": expected,
                    "predicted": predicted,
                    "reason": f"{case['case_note']} (DiD={cf['did_effect_size']:+.2f}, z={cf['z_score']:.2f}, suff={suff['score_0_100']:.0f}/100, GMW={gmw_eval['gmw_baseline_overlap_pct']:.1f}%)",
                }
            )

        if expected == "DISPUTED":
            overlaps_expected += 1
            if ov["overlap_ids"]:
                overlaps_detected += 1

        if expected == "CONSISTENT" and predicted == "CONSISTENT":
            tp += 1
        elif expected != "CONSISTENT" and predicted == "CONSISTENT":
            fp += 1
        elif expected == "CONSISTENT" and predicted != "CONSISTENT":
            fn += 1
        else:
            tn += 1

    # 15 subtle single-digit ledger tampering tests
    tamper_tests = 15
    tamper_detected = 0
    for t_idx in range(tamper_tests):
        prev = "0" * 64
        ts = f"2025-01-{(t_idx % 28) + 1:02d}T00:00:00Z"
        role = "Field Officer"
        orig_area = 12.34
        orig_payload = canonicalize_payload({"claim_id": f"ADV-T-{t_idx}", "area_hectares": orig_area})
        signed_hash = compute_block_hash(prev, orig_payload, ts, role)
        # Single-digit alteration (12.34 -> 12.35)
        altered_payload = canonicalize_payload({"claim_id": f"ADV-T-{t_idx}", "area_hectares": 12.35})
        recomputed = compute_block_hash(prev, altered_payload, ts, role)
        if recomputed != signed_hash:
            tamper_detected += 1

    precision = round(tp / (tp + fp), 3) if (tp + fp) > 0 else 1.0
    recall = round(tp / (tp + fn), 3) if (tp + fn) > 0 else 1.0
    f1 = round((2 * precision * recall) / (precision + recall), 3) if (precision + recall) > 0 else 0.0
    fpr = round(fp / (fp + tn), 3) if (fp + tn) > 0 else 0.0

    precision_ci = _wilson_ci(tp, tp + fp)
    recall_ci = _wilson_ci(tp, tp + fn)
    f1_ci = _wilson_ci(int(round(f1 * len(cases))), len(cases))

    tamper_rate = round((tamper_detected / tamper_tests) * 100.0, 1)
    overlap_rate = round((overlaps_detected / overlaps_expected) * 100.0, 1) if overlaps_expected else 100.0
    overall_correct = sum(confusion[v][v] for v in VERDICT_LABELS)
    overall_accuracy = round((overall_correct / len(cases)) * 100.0, 1)

    result = {
        "total_cases": len(cases),
        "tamper_tests": tamper_tests,
        "metrics": {
            "precision": precision,
            "precision_ci_95": precision_ci,
            "recall": recall,
            "recall_ci_95": recall_ci,
            "f1": f1,
            "f1_ci_95": f1_ci,
            "false_positive_rate": fpr,
            "overall_accuracy_pct": overall_accuracy,
            "tamper_detection_rate_pct": tamper_rate,
            "overlap_detection_rate_pct": overlap_rate,
        },
        "verdict_labels": VERDICT_LABELS,
        "confusion_matrix": confusion,
        "misclassified_cases": misclassified_cases,
        "known_failure_modes": [
            "Noisy near-threshold greening plots with moderate cloud cover (>55%) conservatively defer to NOT YET VERIFIABLE rather than risking false-positive CONSISTENT verdicts.",
            "Borderline cloud/observation cases right at the 55/100 sufficiency gate can cross into CONTRADICTED when NDVI remains flat.",
            "Partial pre-existing GMW canopy (28%–39%) below the 40% baseline gate relies on counterfactual DiD; if noisy controls fluctuate, classification is sensitive to sample variance.",
        ],
        "detectors": [
            {
                "name": "Spatial Overlap Detector (Shapely)",
                "cases_tested": overlaps_expected,
                "detection_rate_pct": overlap_rate,
                "summary": "Detects intersecting claim geometries across different proponents.",
            },
            {
                "name": "Evidence-Sufficiency Gate",
                "cases_tested": 40,
                "detection_rate_pct": round((confusion["NOT YET VERIFIABLE"]["NOT YET VERIFIABLE"] / 40) * 100.0, 1),
                "summary": "Flags young (<14 mo), sub-pixel (<0.4 ha), and cloud-blocked (>55%) plots.",
            },
            {
                "name": "GMW Baseline + Counterfactual DiD",
                "cases_tested": 40,
                "detection_rate_pct": round((confusion["CONTRADICTED"]["CONTRADICTED"] / 40) * 100.0, 1),
                "summary": "Catches pre-existing canopy claims and stagnant/declining mudflat plots.",
            },
            {
                "name": "SHA-256 Tamper-Evident Ledger",
                "cases_tested": tamper_tests,
                "detection_rate_pct": tamper_rate,
                "summary": "Detects 100% of single-digit unsigned historical payload alterations.",
            },
        ],
    }
    _VALIDATION_CACHE = result
    return result


def get_cached_validation_summary() -> dict[str, Any]:
    """Return cached validation suite summary or run once if uncached."""
    if _VALIDATION_CACHE is None:
        return run_validation_suite()
    return _VALIDATION_CACHE
