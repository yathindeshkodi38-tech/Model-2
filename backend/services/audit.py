"""Intelligent field audit prioritizer combining verdict risk, area, and verification value."""

from __future__ import annotations

from typing import Any


VERDICT_RISK_WEIGHT = {
    "CONTRADICTED": 56.0,
    "DISPUTED": 52.0,
    "NOT YET VERIFIABLE": 34.0,
    "CONSISTENT": 10.0,
}


def compute_audit_priority(
    claim: dict[str, Any],
    verdict: str,
    sufficiency: dict[str, Any],
    overlap_info: dict[str, Any],
    gmw_eval: dict[str, Any],
    counterfactual: dict[str, Any],
    *,
    ambiguous_evidence: bool = False,
) -> tuple[float, str]:
    """Compute 0-100 audit_priority_score and a 1-line rationale."""
    area_ha = float(claim["area_hectares"])
    base_risk = VERDICT_RISK_WEIGHT.get(verdict, 25.0)
    area_component = min(26.0, area_ha * 0.7)

    if verdict == "DISPUTED":
        voi = 14.0 + min(6.0, overlap_info["total_overlap_ha"] * 0.5)
        reason = (
            f"Spatial overlap ({overlap_info['total_overlap_ha']:.2f} ha) with "
            f"{', '.join(overlap_info['overlap_ids'])} requires boundary adjudication."
        )
    elif verdict == "CONTRADICTED":
        if gmw_eval["has_high_preexisting_cover"]:
            voi = 16.0
            reason = (
                f"{area_ha:.1f} ha plot with {gmw_eval['gmw_baseline_overlap_pct']:.1f}% pre-existing "
                f"GMW canopy prior to planting."
            )
        else:
            voi = 12.0
            reason = (
                f"{area_ha:.1f} ha plot shows flat/negative NDVI divergence "
                f"(DiD = {counterfactual['did_effect_size']:+.2f}) vs. matched controls."
            )
    elif verdict == "NOT YET VERIFIABLE" and ambiguous_evidence:
        base_risk = 26.0
        voi = 8.0
        reason = (
            f"Ambiguous vegetation signal (ΔNDVI={counterfactual['delta_claim']:+.2f}, "
            f"DiD={counterfactual['did_effect_size']:+.2f}); field transect verification recommended."
        )
    elif verdict == "NOT YET VERIFIABLE":
        voi = 10.0 + (1.0 - sufficiency["evidence_sufficiency_score"]) * 8.0
        reason = (
            f"Low evidence sufficiency ({sufficiency['score_0_100']:.0f}/100); "
            f"field check needed to resolve observability gaps."
        )
    else:  # CONSISTENT
        voi = 4.0
        reason = (
            f"Low-risk spot-check: +{counterfactual['did_effect_size']:.2f} DiD NDVI gain "
            f"over {counterfactual['matched_control_count']} matched control twins."
        )

    score = round(min(100.0, max(0.0, base_risk + area_component + voi)), 1)
    return score, reason


def prioritize_audits(
    evaluated_claims: list[dict[str, Any]],
    budget_count: int,
    filters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Rank eligible claims by audit_priority_score under a finite inspection budget."""
    flt = filters or {}
    verdict_filter = set(flt.get("verdicts") or [])
    region_filter = set(flt.get("regions") or [])
    min_area = flt.get("min_area_ha")
    overlaps_only = bool(flt.get("include_overlaps_only", False))

    eligible: list[dict[str, Any]] = []
    for item in evaluated_claims:
        if verdict_filter and item["verdict"] not in verdict_filter:
            continue
        if region_filter and item["region"] not in region_filter:
            continue
        if min_area is not None and item["claimed_area_ha"] < float(min_area):
            continue
        if overlaps_only and not item["overlap_ids"]:
            continue
        eligible.append(item)

    eligible.sort(
        key=lambda x: (x["priority_score"], x["claimed_area_ha"]),
        reverse=True,
    )
    selected = eligible[:budget_count]

    total_area = round(sum(c["claimed_area_ha"] for c in eligible), 2)
    selected_area = round(sum(c["claimed_area_ha"] for c in selected), 2)
    coverage_pct = round((selected_area / total_area) * 100.0, 1) if total_area > 0 else 0.0

    high_risk_verdicts = {"CONTRADICTED", "DISPUTED"}
    total_high_risk = sum(1 for c in eligible if c["verdict"] in high_risk_verdicts)
    captured_high_risk = sum(1 for c in selected if c["verdict"] in high_risk_verdicts)
    at_risk_tco2e = int(
        round(sum(c["claimed_area_ha"] * 125.0 for c in selected if c["verdict"] in high_risk_verdicts))
    )

    ranked_claims = [
        {
            "rank": idx + 1,
            "claim_id": c["claim_id"],
            "project_name": c["project_name"],
            "region": c["region"],
            "verdict": c["verdict"],
            "priority_score": c["priority_score"],
            "evidence_sufficiency_score": c["evidence_sufficiency_score"],
            "claimed_area_ha": c["claimed_area_ha"],
            "overlap_ids": c["overlap_ids"],
            "primary_audit_reason": c["primary_audit_reason"],
        }
        for idx, c in enumerate(selected)
    ]

    summary_note = (
        f"Inspecting top {len(selected)} claim(s) covers {coverage_pct:.1f}% of eligible area "
        f"and captures {captured_high_risk} of {total_high_risk} contradicted/disputed high-risk plots."
    )

    return {
        "budget_count": budget_count,
        "total_eligible_claims": len(eligible),
        "ranked_claims": ranked_claims,
        "verification_value_summary": {
            "total_eligible_area_ha": total_area,
            "selected_area_ha": selected_area,
            "area_coverage_pct": coverage_pct,
            "high_risk_claims_captured": captured_high_risk,
            "estimated_at_risk_tco2e_mid": at_risk_tco2e,
            "summary_note": summary_note,
        },
    }
