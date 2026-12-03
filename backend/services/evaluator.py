"""End-to-end claim evaluation pipeline driven by real polygon geometry and Sentinel-2 observations."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from threading import Lock
from typing import Any

from backend.database import get_connection
from backend.services.audit import compute_audit_priority
from backend.services.counterfactual import run_counterfactual_analysis
from backend.services.disturbance import evaluate_disturbance_recovery
from backend.services.reconciliation import reconcile_sources
from backend.services.satellite_observations import (
    get_real_observations_for_claim,
)
from backend.services.spatial import detect_overlaps, evaluate_gmw_baseline, get_centroid
from backend.services.sufficiency import evaluate_sufficiency
from backend.services.verdict import evaluate_verdict


_CACHE_LOCK = Lock()
_CACHE: dict[str, Any] = {
    "claims": None,
    "by_id": None,
    "gmw_features": None,
}


def warm_cache(db_path: Path | None = None) -> None:
    """Precompute and cache all evaluated claims, overlaps, counterfactuals, and GMW features."""
    with _CACHE_LOCK:
        _rebuild_cache(db_path)


def _rebuild_cache(db_path: Path | None) -> None:
    evaluated = evaluate_all_claims(db_path=db_path)
    with get_connection(db_path) as conn:
        gmw_rows = conn.execute(
            "SELECT gmw_id, baseline_year, area_ha, geometry_geojson FROM gmw_baseline ORDER BY id"
        ).fetchall()

    _CACHE["claims"] = evaluated
    _CACHE["by_id"] = {item["claim_id"]: item for item in evaluated}
    _CACHE["gmw_features"] = [
        {
            "type": "Feature",
            "properties": {
                "gmw_id": row["gmw_id"],
                "baseline_year": row["baseline_year"],
                "area_ha": row["area_ha"],
            },
            "geometry": json.loads(row["geometry_geojson"]),
        }
        for row in gmw_rows
    ]


def get_cached_claims(db_path: Path | None = None) -> list[dict[str, Any]]:
    """Return precomputed claim evaluations from memory (<1ms)."""
    if _CACHE["claims"] is None:
        warm_cache(db_path=db_path)
    return _CACHE["claims"]


def get_cached_claim_detail(
    claim_id: str,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    """Return the evaluated claim without waiting for remote imagery."""
    if _CACHE["by_id"] is None:
        warm_cache(db_path=db_path)
    return _CACHE["by_id"].get(claim_id)


def get_cached_gmw_features(db_path: Path | None = None) -> list[dict[str, Any]]:
    """Return pre-parsed GMW GeoJSON features from memory."""
    if _CACHE["gmw_features"] is None:
        warm_cache(db_path=db_path)
    return _CACHE["gmw_features"]


def _real_entry_to_ts_rows(real_obs_entry: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Convert cached real Sentinel-2 claim & control observations to counterfactual input format."""
    if not real_obs_entry:
        return []
    rows: list[dict[str, Any]] = []
    for obs in real_obs_entry.get("observations", []):
        rows.append(
            {
                "plot_type": "claim",
                "date": obs["date"],
                "acquisition_date": obs["acquisition_date"],
                "scene_id": obs["scene_id"],
                "ndvi": float(obs["ndvi"]),
                "mndwi": float(obs["mndwi"]),
                "valid_pixel_ratio": float(obs["valid_pixel_ratio"]),
                "aoi_pixels": obs.get("aoi_pixels"),
                "clear_pixels": obs.get("clear_pixels"),
            }
        )
    for cid, pts in (real_obs_entry.get("control_observations") or {}).items():
        for cpt in pts:
            rows.append(
                {
                    "plot_type": "control_pool",
                    "control_id": cid,
                    "date": cpt["date"],
                    "acquisition_date": cpt["acquisition_date"],
                    "ndvi": float(cpt["ndvi"]),
                    "mndwi": float(cpt["mndwi"]),
                    "valid_pixel_ratio": float(cpt.get("valid_pixel_ratio", 0.9)),
                }
            )
    return rows


def evaluate_all_claims(db_path: Path | None = None) -> list[dict[str, Any]]:
    """Load claims and GMW baseline from SQLite and evaluate every claim from real geometry & S2 bands."""
    with get_connection(db_path) as conn:
        claim_rows = [dict(r) for r in conn.execute("SELECT * FROM claims ORDER BY id").fetchall()]
        gmw_rows = [dict(r) for r in conn.execute("SELECT * FROM gmw_baseline ORDER BY id").fetchall()]
        src_all = [dict(r) for r in conn.execute("SELECT * FROM source_records ORDER BY claim_id, id").fetchall()]
        wf_all = [dict(r) for r in conn.execute("SELECT * FROM claim_workflow_state").fetchall()]
        ev_req_all = [dict(r) for r in conn.execute("SELECT * FROM evidence_requests ORDER BY id DESC").fetchall()]
        dec_all = [dict(r) for r in conn.execute("SELECT * FROM verification_decisions ORDER BY id DESC").fetchall()]
        insp_all = [dict(r) for r in conn.execute("SELECT * FROM inspection_schedules ORDER BY id DESC").fetchall()]
        up_all = [dict(r) for r in conn.execute("SELECT * FROM evidence_uploads ORDER BY id DESC").fetchall()]

    sources_by_claim: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in src_all:
        sources_by_claim[int(row["claim_id"])].append(row)

    wf_by_code: dict[str, dict[str, Any]] = {str(row["claim_code"]): row for row in wf_all}

    ev_req_by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in ev_req_all:
        ev_req_by_code[str(row["claim_code"])].append(row)

    dec_by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in dec_all:
        dec_by_code[str(row["claim_code"])].append(row)

    insp_by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in insp_all:
        insp_by_code[str(row["claim_code"])].append(row)

    uploads_by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in up_all:
        uploads_by_code[str(row["claim_code"])].append(
            {
                "id": int(row["id"]),
                "claim_code": row["claim_code"],
                "original_filename": row["original_filename"],
                "content_type": row["content_type"],
                "file_size_bytes": int(row["file_size_bytes"]),
                "sha256_hash": row["sha256_hash"],
                "caption": row["caption"],
                "uploaded_by_username": row["uploaded_by_username"],
                "uploaded_by_display_name": row["uploaded_by_display_name"],
                "uploaded_by_org": row["uploaded_by_org"],
                "uploaded_at": row["uploaded_at"],
                "file_url": f"/api/claims/{row['claim_code']}/evidence-uploads/{row['id']}/file",
            }
        )

    overlap_map = detect_overlaps(claim_rows)
    evaluated: list[dict[str, Any]] = []

    for claim in claim_rows:
        code = claim["claim_code"]
        overlap_info = overlap_map[code]
        gmw_eval = evaluate_gmw_baseline(claim, gmw_rows=gmw_rows)

        # Strictly use real Sentinel-2 observations matching this claim's polygon; never fabricate fake points
        real_obs_entry = get_real_observations_for_claim(claim, fetch_if_missing=False)
        real_obs_list = (real_obs_entry or {}).get("observations", [])
        ts_rows = _real_entry_to_ts_rows(real_obs_entry)

        sufficiency = evaluate_sufficiency(claim, real_obs_entry=real_obs_entry)
        counterfactual = run_counterfactual_analysis(claim, ts_rows)
        verdict_info = evaluate_verdict(claim, overlap_info, gmw_eval, sufficiency, counterfactual)
        reconciliation = reconcile_sources(claim, sources_by_claim[int(claim["id"])])
        disturbance = (
            evaluate_disturbance_recovery(claim, counterfactual["time_series"])
            if counterfactual["time_series"]
            else None
        )
        priority_score, audit_reason = compute_audit_priority(
            claim,
            verdict_info["verdict"],
            sufficiency,
            overlap_info,
            gmw_eval,
            counterfactual,
            ambiguous_evidence=verdict_info["ambiguous_evidence"],
        )

        planting_year = int(claim["claimed_planting_date"][:4])
        geometry = json.loads(claim["geometry_geojson"])
        centroid = get_centroid(geometry)

        decisions_for_claim = dec_by_code.get(code, [])
        official_decision = next(
            (d for d in decisions_for_claim if d.get("entry_kind") == "DECISION"),
            None,
        )

        obs_count = len(real_obs_list)
        if obs_count > 0:
            latest_real = real_obs_list[-1]
            data_origin = "real_sentinel2_observations"
            stac_metadata: dict[str, Any] | None = {
                "data_origin": "real_sentinel2_observations",
                "stac_collection": latest_real.get("stac_collection", "sentinel-2-l2a"),
                "scene_id": latest_real["scene_id"],
                "acquisition_date": latest_real["acquisition_date"],
                "scene_cloud_cover_pct": latest_real["scene_cloud_cover_pct"],
                "aoi_clear_pixels": latest_real.get("clear_pixels"),
                "aoi_total_pixels": latest_real.get("aoi_pixels"),
                "gmw_citation": "Global Mangrove Watch v3.0 (2020)",
            }
        else:
            data_origin = "insufficient_satellite_observations"
            stac_metadata = None

        ts_dates = [pt["date"] for pt in counterfactual["time_series"]]
        mean_valid_pixel_ratio = sufficiency["mean_valid_pixel_ratio"] if obs_count > 0 else None
        latest_pt = counterfactual["time_series"][-1] if counterfactual["time_series"] else None
        earliest_pt = counterfactual["time_series"][0] if counterfactual["time_series"] else None

        satellite_provenance = {
            "data_origin": data_origin,
            "is_synthetic_time_series": False,
            "has_real_stac_scene_metadata": obs_count > 0,
            "actual_satellite_observations": (
                {
                    "available": True,
                    "source": "sentinel-2-l2a (Element84 EarthSearch COGs)",
                    "scene_id": stac_metadata["scene_id"],
                    "acquisition_date": stac_metadata["acquisition_date"],
                    "cloud_cover_pct": stac_metadata["scene_cloud_cover_pct"],
                    "scenes_count": obs_count,
                    "utm_epsg": (real_obs_entry or {}).get("utm_epsg"),
                    "aoi_pixels": (real_obs_entry or {}).get("aoi_pixels"),
                }
                if stac_metadata
                else {
                    "available": False,
                    "source": None,
                    "scene_id": None,
                    "acquisition_date": None,
                    "cloud_cover_pct": None,
                    "scenes_count": 0,
                }
            ),
            "synthetic_demonstration_observations": {
                "present": False,
                "epoch_count": 0,
                "window_start": None,
                "window_end": None,
                "mean_valid_pixel_ratio": None,
            },
            "historical_gmw_baseline": {
                "source": "Global Mangrove Watch v3.0 (2020 Cached Baseline)",
                "baseline_year": 2020,
                "pre_restoration_cover_pct": gmw_eval["gmw_baseline_overlap_pct"],
            },
            "derived_vegetation_indices": {
                "indices": ["NDVI", "MNDWI"] if ts_dates else [],
                "earliest_ndvi": earliest_pt["claim_ndvi"] if earliest_pt else None,
                "latest_ndvi": latest_pt["claim_ndvi"] if latest_pt else None,
                "earliest_mndwi": earliest_pt["claim_mndwi"] if earliest_pt else None,
                "latest_mndwi": latest_pt["claim_mndwi"] if latest_pt else None,
            },
            "observation_count": obs_count,
            "cloud_cover_pct": sufficiency["mean_cloud_cover_pct"] if obs_count > 0 else None,
            "observation_window_start": ts_dates[0] if ts_dates else None,
            "observation_window_end": ts_dates[-1] if ts_dates else None,
            "gmw_baseline_source": "Global Mangrove Watch v3.0 (2020 Cached Baseline)",
            "derived_indices": ["NDVI", "MNDWI"] if ts_dates else [],
            "provenance_note": (
                f"Computed directly from {obs_count} real Sentinel-2 L2A scenes (latest {stac_metadata['scene_id']}, "
                f"{stac_metadata['acquisition_date'][:10]}) clipped to this plot's GeoJSON polygon (mean clear pixels: "
                f"{(mean_valid_pixel_ratio or 0.0) * 100:.1f}%)."
                if stac_metadata
                else "No cloud-free Sentinel-2 L2A observations were available for this polygon. TideProof does not fabricate synthetic observations."
            ),
        }

        evaluated.append(
            {
                "claim_id": code,
                "project_name": claim["site_name"],
                "proponent": claim["organization_name"],
                "community_name": claim["community_name"],
                "region": claim["region"],
                "claimed_area_ha": round(float(claim["area_hectares"]), 2),
                "planting_year": planting_year,
                "claimed_planting_date": claim["claimed_planting_date"],
                "community_notes": claim.get("community_notes", ""),
                "species": claim.get("species"),
                "planting_method": claim.get("planting_method"),
                "submitted_by_username": claim.get("submitted_by_username"),
                "is_user_submitted": bool(claim.get("is_user_submitted") or 0),
                "claim_provenance_type": (
                    "user_submitted_claim"
                    if bool(claim.get("is_user_submitted") or 0)
                    else "synthetic_demo_record"
                ),
                "authenticity_note": (
                    "User-registered plot polygon evaluated against real Sentinel-2 imagery; requires field inspection for biological survival."
                    if bool(claim.get("is_user_submitted") or 0)
                    else "Seeded Pichavaram demonstration test polygon (seed_data.py); evaluated honestly against real Sentinel-2 observations without assuming genuine planting history."
                ),
                "created_at": claim.get("created_at"),
                "verdict": verdict_info["verdict"],
                "automated_recommendation": verdict_info["verdict"],
                "official_human_decision": official_decision,
                "evidence_sufficiency_score": sufficiency["evidence_sufficiency_score"],
                "evidence_sufficiency_score_100": sufficiency["score_0_100"],
                "overlap_ids": overlap_info["overlap_ids"],
                "total_overlap_ha": overlap_info["total_overlap_ha"],
                "overlap_details": overlap_info["overlap_details"],
                "priority_score": priority_score,
                "primary_audit_reason": audit_reason,
                "centroid": centroid,
                "geometry": geometry,
                "time_series": counterfactual["time_series"],
                "statistical_comparison": {
                    "has_post_planting_observations": counterfactual["has_post_planting_observations"],
                    "did_valid": counterfactual["did_valid"],
                    "did_assumption_issues": counterfactual["did_assumption_issues"],
                    "pre_obs_count": counterfactual["pre_obs_count"],
                    "post_obs_count": counterfactual["post_obs_count"],
                    "matched_control_count": counterfactual["matched_control_count"],
                    "pre_planting_ndvi_delta": counterfactual["pre_planting_ndvi_delta"],
                    "post_planting_ndvi_delta": counterfactual["post_planting_ndvi_delta"],
                    "ndvi_slope_per_year": counterfactual["ndvi_slope_per_year"],
                    "control_slope_per_year": counterfactual["control_slope_per_year"],
                    "did_effect_size": counterfactual["did_effect_size"],
                    "delta_claim": counterfactual["delta_claim"],
                    "delta_controls_mean": counterfactual["delta_controls_mean"],
                    "delta_controls_std": counterfactual["delta_controls_std"],
                    "z_score": counterfactual["z_score"],
                    "percentile_rank": counterfactual["percentile_rank"],
                    "p_value": counterfactual["p_value"],
                    "gmw_baseline_overlap_pct": gmw_eval["gmw_baseline_overlap_pct"],
                },
                "sufficiency_breakdown": {
                    **sufficiency["breakdown"],
                    "score_0_100": sufficiency["score_0_100"],
                    "explanations": sufficiency["explanations"],
                },
                "verdict_explanation": verdict_info["verdict_explanation"],
                "indicative_carbon": verdict_info["indicative_carbon"],
                "source_reconciliation": reconciliation,
                "disturbance_recovery": disturbance,
                "data_origin": data_origin,
                "stac_metadata": stac_metadata,
                "satellite_provenance": satellite_provenance,
                "evidence_requests": ev_req_by_code.get(code, []),
                "verification_decisions": decisions_for_claim,
                "inspection_schedules": insp_by_code.get(code, []),
                "evidence_uploads": uploads_by_code.get(code, []),
                "workflow_state": wf_by_code.get(
                    code,
                    {
                        "claim_code": code,
                        "community_photo_count": 0,
                        "community_survival_notes": None,
                        "community_submitted_by": None,
                        "community_submitted_at": None,
                        "reconciliation_signed_off": 0,
                        "reconciliation_signed_off_by": None,
                        "reconciliation_signed_off_at": None,
                        "reconciliation_signoff_note": None,
                        "last_inspection_by": None,
                        "last_inspection_at": None,
                        "last_inspection_notes": None,
                        "last_inspection_survival_pct": None,
                    },
                ),
            }
        )

    return evaluated
