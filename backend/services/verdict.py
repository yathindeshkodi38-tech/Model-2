"""Evidence-based four-verdict decision engine with scientific explanations and carbon bounds."""

from __future__ import annotations

from typing import Any

DID_POSITIVE_THRESHOLD = 0.08
DID_NEGATIVE_THRESHOLD = -0.05
Z_SCORE_POSITIVE_THRESHOLD = 1.5
Z_SCORE_NEGATIVE_THRESHOLD = -1.5


def _compute_indicative_carbon(
    area_ha: float,
    age_months: float,
    verdict: str,
    withholding_reason: str,
) -> dict[str, Any]:
    """Estimate wide-uncertainty indicative tCO2e range only for CONSISTENT claims."""
    years = max(1.0, min(age_months / 12.0, 7.0))
    low_factor = 18.0 * years
    mid_factor = 31.0 * years
    high_factor = 48.0 * years

    if verdict == "CONSISTENT":
        low = int(round(area_ha * low_factor))
        mid = int(round(area_ha * mid_factor))
        high = int(round(area_ha * high_factor))
        return {
            "status": "indicative",
            "withheld_reason": None,
            "estimate_tco2e_low": low,
            "estimate_tco2e_mid": mid,
            "estimate_tco2e_high": high,
            "unit": "tCO2e",
            "assumptions": [
                f"Uses published tropical estuarine mangrove sequestration range (18–48 tCO2e/ha/yr) over {years:.1f} years.",
                f"Assumes >=70% canopy survival across the {area_ha:.2f} ha claimed polygon.",
            ],
            "uncertainty_note": "Indicative range only; not a substitute for field allometry or sediment carbon cores.",
        }

    return {
        "status": "withheld",
        "withheld_reason": withholding_reason,
        "estimate_tco2e_low": None,
        "estimate_tco2e_mid": None,
        "estimate_tco2e_high": None,
        "unit": "tCO2e",
        "assumptions": [],
        "uncertainty_note": "Carbon estimate is withheld until verification criteria and boundary clarity are met.",
    }


def evaluate_verdict(
    claim: dict[str, Any],
    overlap_info: dict[str, Any],
    gmw_eval: dict[str, Any],
    sufficiency: dict[str, Any],
    counterfactual: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate claim strictly across 5 evidence-based outcomes:

    1. DISPUTED: Spatial polygon intersection with another registered claim.
    2. NOT YET VERIFIABLE: Evidence sufficiency < 55, < 14 months age, or < 2 post-planting scenes.
    3. CONTRADICTED: Direct, reliable contradiction (pre-existing GMW >= 40%, open water, persistent barren mudflat >= 24mo, already dense canopy >= 0.55 pre-NDVI, or valid statistically significant negative DiD).
    4. CONSISTENT: Low baseline + valid DiD assumptions + DiD gain >= +0.08, z >= 1.5, and post NDVI >= 0.25.
    Ambiguous signals and failed DiD assumptions also return NOT YET VERIFIABLE.
    """
    overlap_ids = overlap_info["overlap_ids"]
    gmw_pct = gmw_eval["gmw_baseline_overlap_pct"]
    did = counterfactual["did_effect_size"]
    z_score = counterfactual["z_score"]
    p_val = counterfactual["p_value"]
    n_ctrl = counterfactual["matched_control_count"]
    did_valid = bool(counterfactual.get("did_valid", False))
    did_issues = list(counterfactual.get("did_assumption_issues") or [])
    pre_obs = int(counterfactual.get("pre_obs_count", 0))
    post_obs = int(counterfactual.get("post_obs_count", 0))
    pre_ndvi = counterfactual.get("pre_claim_ndvi")
    post_ndvi = counterfactual.get("post_claim_ndvi")
    post_mndwi = counterfactual.get("post_claim_mndwi")
    delta_claim = float(counterfactual.get("delta_claim", 0.0))
    age_months = float(sufficiency.get("age_months", 0.0))

    evidence_cannot_establish = [
        "Optical Sentinel-2 indices cannot distinguish assisted manual planting from natural mangrove recruitment.",
        "10m multispectral imagery cannot directly measure below-ground sediment organic carbon stocks.",
        "Species composition and sapling survival density require on-site transect verification.",
    ]

    ambiguous_evidence = False

    # 1. Spatial overlap detected -> DISPUTED
    if overlap_ids:
        verdict = "DISPUTED"
        summary = (
            f"Claimed boundary geometrically intersects {len(overlap_ids)} competing claim(s) "
            f"({', '.join(overlap_ids)}) across {overlap_info['total_overlap_ha']:.2f} ha."
        )
        evidence_supports = [
            f"Shapely spatial intersection detected {overlap_info['total_overlap_ha']:.2f} ha of shared area with {', '.join(overlap_ids)}.",
            f"Observed Sentinel-2 NDVI shift is {delta_claim:+.2f} across {post_obs} post-planting scene(s).",
        ]

    # 2. Insufficient evidence / young stand / missing post-planting obs -> NOT YET VERIFIABLE
    elif not sufficiency["is_sufficient"] or not counterfactual.get("has_post_planting_observations", True) or post_obs < 2:
        verdict = "NOT YET VERIFIABLE"
        if not sufficiency["is_sufficient"]:
            summary = (
                f"Evidence-sufficiency score ({sufficiency['score_0_100']:.1f}/100) is below the 55.0 "
                f"verification threshold; optical record is currently insufficient."
            )
        else:
            summary = (
                f"Only {post_obs} clear-sky post-planting Sentinel-2 observation(s) available after "
                f"{claim['claimed_planting_date']}; insufficient post-planting data."
            )
        evidence_supports = [*sufficiency["explanations"]]

    # 3. Direct, reliable contradiction -> CONTRADICTED
    elif gmw_eval["has_high_preexisting_cover"]:
        verdict = "CONTRADICTED"
        summary = (
            f"Claim is contradicted by {gmw_pct:.1f}% pre-existing Global Mangrove Watch 2020 canopy "
            f"prior to the claimed {claim['claimed_planting_date']} planting date."
        )
        evidence_supports = [
            gmw_eval["assessment"],
            f"Sentinel-2 pre-planting NDVI averaged {pre_ndvi:.2f} across {pre_obs} scene(s) (post: {post_ndvi:.2f})."
            if pre_ndvi is not None and post_ndvi is not None
            else f"Observed post-planting NDVI averaged {post_ndvi:.2f}.",
        ]
    elif post_ndvi is not None and post_mndwi is not None and post_ndvi < 0.0 and post_mndwi > 0.25 and post_obs >= 3:
        verdict = "CONTRADICTED"
        summary = (
            f"Claimed plantation polygon corresponds to persistent open water rather than emergent mangroves "
            f"(post-planting NDVI = {post_ndvi:.2f}, MNDWI = +{post_mndwi:.2f} across {post_obs} scenes)."
        )
        evidence_supports = [
            f"Negative NDVI ({post_ndvi:.2f}) paired with strong positive water index MNDWI (+{post_mndwi:.2f}) indicates subtidal/estuarine water.",
            "No emergent intertidal vegetative canopy detected inside registered boundary.",
        ]
    elif pre_ndvi is not None and pre_obs >= 3 and pre_ndvi >= 0.55 and delta_claim < 0.08:
        verdict = "CONTRADICTED"
        summary = (
            f"Plot already exhibited dense closed vegetation prior to {claim['claimed_planting_date']} "
            f"(pre-planting Sentinel-2 NDVI = {pre_ndvi:.2f}, ΔNDVI = {delta_claim:+.2f}), contradicting new barren-flat restoration."
        )
        evidence_supports = [
            f"Pre-planting Sentinel-2 NDVI ({pre_ndvi:.2f} across {pre_obs} scenes) already exceeds closed canopy thresholds prior to claimed planting.",
            f"Post-planting NDVI ({post_ndvi:.2f}) shows little additional canopy establishment (Δ = {delta_claim:+.2f}).",
        ]
    elif age_months >= 24.0 and post_obs >= 4 and post_ndvi is not None and post_ndvi < 0.18 and delta_claim < 0.04:
        verdict = "CONTRADICTED"
        summary = (
            f"After {age_months:.1f} months post-planting, plot remains bare/unvegetated "
            f"(post-planting NDVI = {post_ndvi:.2f}, ΔNDVI = {delta_claim:+.2f} across {post_obs} scenes)."
        )
        evidence_supports = [
            f"Sustained barren/mudflat reflectance (mean NDVI {post_ndvi:.2f} < 0.18) across {post_obs} acquisitions over {age_months:.1f} months.",
            f"Observed vegetation change ({delta_claim:+.2f}) shows no detectable mangrove canopy establishment.",
        ]
    elif did_valid and did <= DID_NEGATIVE_THRESHOLD and z_score <= Z_SCORE_NEGATIVE_THRESHOLD:
        verdict = "CONTRADICTED"
        summary = (
            f"Valid counterfactual comparison shows statistically significant canopy decline relative to "
            f"controls (DiD = {did:+.2f}, z = {z_score:.2f}, p = {p_val:.4f})."
        )
        evidence_supports = [
            gmw_eval["assessment"],
            f"Claim NDVI change ({delta_claim:+.2f}) underperformed matched controls ({counterfactual['delta_controls_mean']:+.2f}) with parallel pre-trends verified.",
        ]

    # 4. Valid DiD + statistically strong positive gain -> CONSISTENT
    elif (
        did_valid
        and (pre_ndvi is None or pre_ndvi < 0.50)
        and did >= DID_POSITIVE_THRESHOLD
        and z_score >= Z_SCORE_POSITIVE_THRESHOLD
        and (post_ndvi is not None and post_ndvi >= 0.25)
    ):
        verdict = "CONSISTENT"
        summary = (
            f"Observed trajectory is consistent with restoration: +{did:.2f} valid DiD NDVI gain over "
            f"{n_ctrl} matched control patches (z = {z_score:.2f}, p = {p_val:.4f}) on a low-cover ({gmw_pct:.1f}%) baseline."
        )
        evidence_supports = [
            gmw_eval["assessment"],
            f"All DiD comparability checks passed (pre-NDVI Δ = {counterfactual['pre_planting_ndvi_delta']:+.2f}, {pre_obs} pre / {post_obs} post scenes).",
            f"Post-planting NDVI rose from {pre_ndvi:.2f} to {post_ndvi:.2f} (Δ = {delta_claim:+.2f} vs. {counterfactual['delta_controls_mean']:+.2f} in controls).",
        ]

    else:
        verdict = "NOT YET VERIFIABLE"
        ambiguous_evidence = True
        if not did_valid:
            summary = (
                f"Evidence sufficiency is {sufficiency['score_0_100']:.1f}/100, but counterfactual DiD assumptions "
                f"are not satisfied; Sentinel-2 observations neither prove restoration nor falsify the claim."
            )
            evidence_supports = [
                gmw_eval["assessment"],
                *did_issues,
                f"Raw plot NDVI shifted {delta_claim:+.2f} (pre={pre_ndvi:.2f}, post={post_ndvi:.2f}) across {pre_obs} pre / {post_obs} post scenes."
                if pre_ndvi is not None and post_ndvi is not None
                else f"Observed {post_obs} post-planting acquisitions.",
            ]
        else:
            summary = (
                f"Plot NDVI changed by {delta_claim:+.2f}. "
                f"Gain after accounting for comparison plots was {did:+.2f} ({DID_POSITIVE_THRESHOLD:+.2f} required), "
                f"with a z-score of {z_score:.2f} ({Z_SCORE_POSITIVE_THRESHOLD:.2f} required)."
            )
            evidence_supports = [
                gmw_eval["assessment"],
                f"Observed post-planting NDVI ({post_ndvi:.2f} vs pre {pre_ndvi:.2f}) changed by {delta_claim:+.2f} against control Δ of {counterfactual['delta_controls_mean']:+.2f}.",
                "The vegetation signal is ambiguous (requires higher DiD >= +0.08 & z >= 1.5 for CONSISTENT, or direct contradiction / decline for CONTRADICTED).",
            ]

    carbon = _compute_indicative_carbon(
        area_ha=float(claim["area_hectares"]),
        age_months=age_months,
        verdict=verdict,
        withholding_reason=" ".join(did_issues) if ambiguous_evidence and not did_valid and did_issues else summary,
    )

    return {
        "verdict": verdict,
        "ambiguous_evidence": ambiguous_evidence,
        "verdict_explanation": {
            "summary": summary,
            "key_signals": evidence_supports,
            "caveats": evidence_cannot_establish,
            "evidence_supports": evidence_supports,
            "evidence_cannot_establish": evidence_cannot_establish,
        },
        "indicative_carbon": carbon,
    }
