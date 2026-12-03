"""Claims endpoints: list, submit, inspect dossiers, photo evidence uploads, and RBAC-protected actions."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from shapely.geometry import Polygon, mapping, shape

from backend.database import get_connection
from backend.services.auth import (
    claim_belongs_to_user,
    get_current_user,
    get_optional_user,
    require_roles,
)
from backend.services.satellite_jobs import get_fetch_status, queue_claim
from backend.services.evaluator import (
    get_cached_claim_detail,
    get_cached_claims,
    warm_cache,
)
from backend.services.ledger import append_ledger_block
from backend.services.spatial import METERS_PER_DEG_LAT, METERS_PER_DEG_LON, evaluate_gmw_baseline
from backend.services.uploads import resolve_stored_upload_path, save_validated_image

router = APIRouter(prefix="/api/claims", tags=["claims"])

_SUMMARY_FIELDS = (
    "claim_id",
    "project_name",
    "proponent",
    "community_name",
    "region",
    "claimed_area_ha",
    "planting_year",
    "claimed_planting_date",
    "verdict",
    "automated_recommendation",
    "official_human_decision",
    "evidence_sufficiency_score",
    "overlap_ids",
    "total_overlap_ha",
    "overlap_details",
    "priority_score",
    "centroid",
    "geometry",
    "is_user_submitted",
    "submitted_by_username",
)


class CommunityEvidenceRequest(BaseModel):
    photo_count: int = Field(..., ge=1, le=500)
    sapling_count: int | None = Field(default=None, ge=0)
    survival_notes: str = Field(..., min_length=3, max_length=600)


class ReconcileSignoffRequest(BaseModel):
    audit_note: str = Field(
        default="Reconciled values verified against field & registry files.",
        min_length=3,
        max_length=600,
    )


class FieldInspectionRequest(BaseModel):
    inspection_notes: str = Field(..., min_length=3, max_length=600)
    observed_survival_pct: float = Field(..., ge=0.0, le=100.0)


class CreateClaimRequest(BaseModel):
    site_name: str = Field(..., min_length=3, max_length=120)
    community_name: str = Field(..., min_length=2, max_length=120)
    organization_name: str | None = Field(default=None, max_length=120)
    region: str = Field(default="Pichavaram Estuary", min_length=2, max_length=120)
    claimed_planting_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    area_hectares: float = Field(..., gt=0.01, le=5000.0)
    sapling_count: int = Field(default=1000, ge=0, le=5_000_000)
    species: str = Field(default="Rhizophora mucronata / Avicennia marina", max_length=120)
    planting_method: str = Field(default="Canal-bank & intertidal outplanting", max_length=120)
    community_notes: str = Field(..., min_length=5, max_length=1000)
    center_lon: float | None = Field(default=None, ge=-180.0, le=180.0)
    center_lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    geometry: dict[str, Any] | None = None


class VerificationDecisionRequest(BaseModel):
    entry_kind: Literal["NOTE", "DECISION"] = "NOTE"
    official_decision: Literal[
        "APPROVED_CONSISTENT",
        "REJECTED_CONTRADICTED",
        "NEEDS_ADDITIONAL_EVIDENCE",
        "ESCALATED_DISPUTED",
    ] | None = None
    note: str = Field(..., min_length=3, max_length=1000)


class EvidenceRequestCreate(BaseModel):
    request_note: str = Field(..., min_length=5, max_length=800)


class EvidenceRequestStatusUpdate(BaseModel):
    status: Literal["OPEN", "SUBMITTED", "RESOLVED"]


class InspectionScheduleCreate(BaseModel):
    scheduled_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    assigned_inspector: str = Field(..., min_length=2, max_length=120)
    priority_note: str = Field(..., min_length=3, max_length=600)


class InspectionScheduleUpdate(BaseModel):
    status: Literal["SCHEDULED", "IN_PROGRESS", "COMPLETED", "CANCELLED"]
    observed_survival_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    inspection_notes: str | None = Field(default=None, max_length=800)


def _polygon_from_center_and_area(lon: float, lat: float, area_ha: float) -> dict[str, Any]:
    area_m2 = max(area_ha, 0.05) * 10_000.0
    half_side_m = math.sqrt(area_m2) / 2.0
    dx = half_side_m / METERS_PER_DEG_LON
    dy = half_side_m / METERS_PER_DEG_LAT
    poly = Polygon(
        [
            (round(lon - dx, 6), round(lat - dy, 6)),
            (round(lon + dx, 6), round(lat - dy, 6)),
            (round(lon + dx, 6), round(lat + dy, 6)),
            (round(lon - dx, 6), round(lat + dy, 6)),
            (round(lon - dx, 6), round(lat - dy, 6)),
        ]
    )
    return mapping(poly)


def _sanitize_detail_for_unauth(detail: dict[str, Any]) -> dict[str, Any]:
    """Strip private uploaded photo file links when accessed without authentication in dev mode."""
    copy = dict(detail)
    copy["evidence_uploads"] = []
    return copy


@router.get("")
def list_claims(
    verdict: str | None = Query(default=None),
    min_priority: float | None = Query(default=None, ge=0.0, le=100.0),
    has_overlap: bool | None = Query(default=None),
    user: dict[str, Any] | None = Depends(get_optional_user),
) -> dict[str, Any]:
    """Return restoration claims scoped by role (community users see only their own/org claims)."""
    evaluated = get_cached_claims()

    filtered = []
    for item in evaluated:
        if user is None:
            if item.get("is_user_submitted"):
                continue
        elif user["role"] == "community_lead":
            if not claim_belongs_to_user(item, user):
                continue

        if verdict is not None and item["verdict"] != verdict:
            continue
        if min_priority is not None and item["priority_score"] < min_priority:
            continue
        if has_overlap is True and not item["overlap_ids"]:
            continue
        if has_overlap is False and item["overlap_ids"]:
            continue
        filtered.append({k: item.get(k) for k in _SUMMARY_FIELDS})

    return {
        "total": len(filtered),
        "claims": filtered,
    }


@router.get("/community/dashboard")
def get_community_dashboard(
    user: dict[str, Any] = Depends(require_roles(["community_lead", "field_auditor", "admin"])),
) -> dict[str, Any]:
    """Return scoped claims, evidence requests, and submission history for the community portal."""
    evaluated = get_cached_claims()
    if user["role"] == "community_lead":
        scoped_claims = [c for c in evaluated if claim_belongs_to_user(c, user)]
    else:
        scoped_claims = evaluated

    claim_codes = {c["claim_id"] for c in scoped_claims}
    evidence_requests: list[dict[str, Any]] = []
    uploads: list[dict[str, Any]] = []
    for c in scoped_claims:
        for req in c.get("evidence_requests", []):
            evidence_requests.append({**req, "project_name": c["project_name"]})
        for up in c.get("evidence_uploads", []):
            uploads.append({**up, "project_name": c["project_name"]})

    with get_connection() as conn:
        ledger_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT block_index, claim_id, timestamp, editor_role, action, block_hash FROM audit_ledger ORDER BY block_index DESC LIMIT 200"
            ).fetchall()
        ]
    submissions_history = [
        row for row in ledger_rows
        if row["claim_id"] in claim_codes
        and row["action"]
        in (
            "CLAIM_SUBMITTED",
            "COMMUNITY_EVIDENCE_SUBMITTED",
            "COMMUNITY_PHOTO_UPLOADED",
            "OFFICIAL_VERIFICATION_DECISION",
            "ADDITIONAL_EVIDENCE_REQUESTED",
        )
    ]

    return {
        "claims": scoped_claims,
        "evidence_requests": sorted(evidence_requests, key=lambda r: r["id"], reverse=True),
        "uploads": sorted(uploads, key=lambda r: r["id"], reverse=True),
        "submissions_history": submissions_history,
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_claim(
    payload: CreateClaimRequest,
    user: dict[str, Any] = Depends(require_roles(["community_lead", "field_auditor", "admin"])),
) -> dict[str, Any]:
    """Submit a new mangrove plantation claim (Community Lead, Field Auditor, or Admin)."""
    try:
        datetime.strptime(payload.claimed_planting_date, "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="claimed_planting_date must be a valid YYYY-MM-DD date") from exc

    if payload.geometry is not None:
        geom_dict = payload.geometry
    elif payload.center_lon is not None and payload.center_lat is not None:
        geom_dict = _polygon_from_center_and_area(payload.center_lon, payload.center_lat, payload.area_hectares)
    else:
        raise HTTPException(
            status_code=422,
            detail="Provide either a GeoJSON polygon geometry or center_lon and center_lat coordinates.",
        )

    try:
        poly = shape(geom_dict)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_empty or poly.geom_type not in ("Polygon", "MultiPolygon"):
            raise ValueError("Geometry must be a non-empty Polygon or MultiPolygon")
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid plantation geometry: {exc}") from exc

    geom_json_str = json.dumps(mapping(poly))
    org_name = (
        user["organization"]
        if user["role"] == "community_lead"
        else (payload.organization_name or user["organization"]).strip()
    )
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    year_str = datetime.now(timezone.utc).strftime("%Y")

    with get_connection() as conn:
        gmw_rows = [dict(r) for r in conn.execute("SELECT * FROM gmw_baseline").fetchall()]
        gmw_eval = evaluate_gmw_baseline(
            {"geometry_geojson": geom_json_str, "claimed_planting_date": payload.claimed_planting_date},
            gmw_rows=gmw_rows,
        )
        gmw_cover_pct = float(gmw_eval["gmw_baseline_overlap_pct"])

        max_id_row = conn.execute("SELECT COALESCE(MAX(id), 0) AS max_id FROM claims").fetchone()
        next_num = int(max_id_row["max_id"]) + 1
        claim_code = f"CLM-{year_str}-{next_num:03d}"
        while conn.execute("SELECT 1 FROM claims WHERE claim_code = ?", (claim_code,)).fetchone():
            next_num += 1
            claim_code = f"CLM-{year_str}-{next_num:03d}"

        cur = conn.execute(
            """
            INSERT INTO claims (
                claim_code, organization_name, community_name, site_name, region,
                claimed_planting_date, area_hectares, geometry_geojson,
                gmw_pre_restoration_cover_pct, cloud_cover_pct, observation_count,
                community_notes, submitted_by_user_id, submitted_by_username,
                is_user_submitted, created_at, species, planting_method
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, 0, ?, ?, ?, 1, ?, ?, ?)
            """,
            (
                claim_code,
                org_name,
                payload.community_name.strip(),
                payload.site_name.strip(),
                payload.region.strip(),
                payload.claimed_planting_date,
                round(float(payload.area_hectares), 2),
                geom_json_str,
                gmw_cover_pct,
                payload.community_notes.strip(),
                user["id"],
                user["username"],
                now_iso,
                payload.species.strip(),
                payload.planting_method.strip(),
            ),
        )
        new_claim_pk = cur.lastrowid

        conn.execute(
            """
            INSERT INTO source_records (
                claim_id, source_name, area_hectares, sapling_count, claimed_planting_date, notes
            )
            VALUES (?, 'Village Notebook', ?, ?, ?, ?)
            """,
            (
                new_claim_pk,
                round(float(payload.area_hectares), 2),
                int(payload.sapling_count),
                payload.claimed_planting_date,
                f"Initial community portal submission by {user['display_name']}: {payload.community_notes.strip()}",
            ),
        )
        queue_claim(conn, claim_code)
        conn.commit()

    actor_label = f"{user['display_name']} ({user['role']})"
    block = append_ledger_block(
        claim_id=claim_code,
        editor_role=actor_label,
        action="CLAIM_SUBMITTED",
        payload={
            "claim_id": claim_code,
            "site_name": payload.site_name.strip(),
            "organization": org_name,
            "area_hectares": round(float(payload.area_hectares), 2),
            "claimed_planting_date": payload.claimed_planting_date,
            "sapling_count": payload.sapling_count,
            "submitted_by": user["username"],
        },
    )
    warm_cache()
    return {
        "status": "ok",
        "claim_id": claim_code,
        "ledger_block": block,
        "claim_detail": get_cached_claim_detail(claim_code),
    }


@router.get("/{claim_id}")
def get_claim_detail(
    claim_id: str,
    user: dict[str, Any] | None = Depends(get_optional_user),
) -> dict[str, Any]:
    """Return the full evidentiary dossier for a single claim with role-based scoping."""
    detail = get_cached_claim_detail(claim_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Claim '{claim_id}' not found")

    if user is None:
        if detail.get("is_user_submitted"):
            raise HTTPException(status_code=401, detail="Authentication required to view community-submitted claims")
        return _sanitize_detail_for_unauth(detail)

    if user["role"] == "community_lead" and not claim_belongs_to_user(detail, user):
        raise HTTPException(
            status_code=403,
            detail="You are only authorized to access claims belonging to your account or organization.",
        )
    if user["role"] == "carbon_buyer":
        return _sanitize_detail_for_unauth(detail)
    status = get_fetch_status(claim_id, detail.get("data_origin") == "real_sentinel2_observations")
    return {**detail, "satellite_fetch_status": status}


@router.post("/{claim_id}/community-evidence")
def submit_community_evidence(
    claim_id: str,
    payload: CommunityEvidenceRequest,
    user: dict[str, Any] = Depends(require_roles(["community_lead", "field_auditor", "admin"])),
) -> dict[str, Any]:
    """Persist community field evidence & append a signed block to audit_ledger."""
    existing = get_cached_claim_detail(claim_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Claim '{claim_id}' not found")

    if user["role"] == "community_lead" and not claim_belongs_to_user(existing, user):
        raise HTTPException(
            status_code=403,
            detail="You can only submit evidence for claims owned by your account or organization.",
        )

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    actor_label = f"{user['display_name']} ({user['role']})"

    with get_connection() as conn:
        claim_row = conn.execute(
            "SELECT id FROM claims WHERE claim_code = ?",
            (claim_id,),
        ).fetchone()
        if claim_row is None:
            raise HTTPException(status_code=404, detail=f"Claim '{claim_id}' not found")

        if payload.sapling_count is not None:
            conn.execute(
                """
                UPDATE source_records
                SET sapling_count = ?, notes = ?
                WHERE claim_id = ? AND source_name = 'Village Notebook'
                """,
                (
                    payload.sapling_count,
                    f"Updated by {user['display_name']}: {payload.survival_notes}",
                    claim_row["id"],
                ),
            )

        conn.execute(
            """
            INSERT INTO claim_workflow_state (
                claim_code, community_photo_count, community_survival_notes,
                community_submitted_by, community_submitted_at
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(claim_code) DO UPDATE SET
                community_photo_count = excluded.community_photo_count,
                community_survival_notes = excluded.community_survival_notes,
                community_submitted_by = excluded.community_submitted_by,
                community_submitted_at = excluded.community_submitted_at
            """,
            (
                claim_id,
                payload.photo_count,
                payload.survival_notes,
                actor_label,
                now_iso,
            ),
        )
        conn.execute(
            """
            UPDATE evidence_requests
            SET status = 'SUBMITTED'
            WHERE claim_code = ? AND status = 'OPEN'
            """,
            (claim_id,),
        )
        conn.commit()

    block = append_ledger_block(
        claim_id=claim_id,
        editor_role=actor_label,
        action="COMMUNITY_EVIDENCE_SUBMITTED",
        payload={
            "claim_id": claim_id,
            "photo_count": payload.photo_count,
            "sapling_count": payload.sapling_count,
            "survival_notes": payload.survival_notes,
            "submitted_by": user["display_name"],
            "role": user["role"],
        },
    )
    warm_cache()
    return {
        "status": "ok",
        "claim_id": claim_id,
        "ledger_block": block,
        "claim_detail": get_cached_claim_detail(claim_id),
    }


@router.post("/{claim_id}/reconcile-signoff")
def signoff_reconciliation(
    claim_id: str,
    payload: ReconcileSignoffRequest,
    user: dict[str, Any] = Depends(require_roles(["field_auditor", "admin"])),
) -> dict[str, Any]:
    """Approve Three-Source Reconciliation (Field Auditor / Admin only) & sign SHA-256 block."""
    existing = get_cached_claim_detail(claim_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Claim '{claim_id}' not found")

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    actor_label = f"{user['display_name']} ({user['role']})"
    rec = existing.get("source_reconciliation", {}).get("recommended", {})

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO claim_workflow_state (
                claim_code, reconciliation_signed_off, reconciliation_signed_off_by,
                reconciliation_signed_off_at, reconciliation_signoff_note
            )
            VALUES (?, 1, ?, ?, ?)
            ON CONFLICT(claim_code) DO UPDATE SET
                reconciliation_signed_off = 1,
                reconciliation_signed_off_by = excluded.reconciliation_signed_off_by,
                reconciliation_signed_off_at = excluded.reconciliation_signed_off_at,
                reconciliation_signoff_note = excluded.reconciliation_signoff_note
            """,
            (claim_id, actor_label, now_iso, payload.audit_note),
        )
        conn.commit()

    block = append_ledger_block(
        claim_id=claim_id,
        editor_role=actor_label,
        action="RECONCILIATION_APPROVED",
        payload={
            "claim_id": claim_id,
            "approved_area_ha": rec.get("area_hectares", existing["claimed_area_ha"]),
            "approved_saplings": rec.get("sapling_count", 0),
            "approved_planting_date": rec.get("claimed_planting_date", existing.get("claimed_planting_date")),
            "audit_note": payload.audit_note,
            "signed_off_by": user["display_name"],
        },
    )
    warm_cache()
    return {
        "status": "ok",
        "claim_id": claim_id,
        "ledger_block": block,
        "claim_detail": get_cached_claim_detail(claim_id),
    }


@router.post("/{claim_id}/field-inspection")
def log_field_inspection(
    claim_id: str,
    payload: FieldInspectionRequest,
    user: dict[str, Any] = Depends(require_roles(["field_auditor", "admin"])),
) -> dict[str, Any]:
    """Log a completed field inspection (Field Auditor / Admin only) & sign SHA-256 block."""
    existing = get_cached_claim_detail(claim_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Claim '{claim_id}' not found")

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    actor_label = f"{user['display_name']} ({user['role']})"

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO claim_workflow_state (
                claim_code, last_inspection_by, last_inspection_at,
                last_inspection_notes, last_inspection_survival_pct
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(claim_code) DO UPDATE SET
                last_inspection_by = excluded.last_inspection_by,
                last_inspection_at = excluded.last_inspection_at,
                last_inspection_notes = excluded.last_inspection_notes,
                last_inspection_survival_pct = excluded.last_inspection_survival_pct
            """,
            (
                claim_id,
                actor_label,
                now_iso,
                payload.inspection_notes,
                payload.observed_survival_pct,
            ),
        )
        conn.commit()

    block = append_ledger_block(
        claim_id=claim_id,
        editor_role=actor_label,
        action="FIELD_INSPECTION_LOGGED",
        payload={
            "claim_id": claim_id,
            "observed_survival_pct": payload.observed_survival_pct,
            "inspection_notes": payload.inspection_notes,
            "inspector": user["display_name"],
        },
    )
    warm_cache()
    return {
        "status": "ok",
        "claim_id": claim_id,
        "ledger_block": block,
        "claim_detail": get_cached_claim_detail(claim_id),
    }


@router.post("/{claim_id}/decisions")
def record_verification_decision_or_note(
    claim_id: str,
    payload: VerificationDecisionRequest,
    user: dict[str, Any] = Depends(require_roles(["field_auditor", "admin"])),
) -> dict[str, Any]:
    """Record a verifier note or official human verification decision (separate from automated recommendation)."""
    existing = get_cached_claim_detail(claim_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Claim '{claim_id}' not found")

    if payload.entry_kind == "DECISION" and not payload.official_decision:
        raise HTTPException(status_code=422, detail="official_decision is required when entry_kind is DECISION")

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    actor_label = f"{user['display_name']} ({user['role']})"

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO verification_decisions (
                claim_code, author_username, author_display_name, author_role,
                entry_kind, official_decision, note, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                claim_id,
                user["username"],
                user["display_name"],
                user["role"],
                payload.entry_kind,
                payload.official_decision if payload.entry_kind == "DECISION" else None,
                payload.note.strip(),
                now_iso,
            ),
        )
        conn.commit()

    action_name = "OFFICIAL_VERIFICATION_DECISION" if payload.entry_kind == "DECISION" else "VERIFIER_NOTE_ADDED"
    block = append_ledger_block(
        claim_id=claim_id,
        editor_role=actor_label,
        action=action_name,
        payload={
            "claim_id": claim_id,
            "entry_kind": payload.entry_kind,
            "official_decision": payload.official_decision,
            "automated_recommendation": existing["verdict"],
            "note": payload.note.strip(),
            "reviewer": user["username"],
        },
    )
    warm_cache()
    return {
        "status": "ok",
        "claim_id": claim_id,
        "ledger_block": block,
        "claim_detail": get_cached_claim_detail(claim_id),
    }


@router.post("/{claim_id}/evidence-requests")
def create_evidence_request(
    claim_id: str,
    payload: EvidenceRequestCreate,
    user: dict[str, Any] = Depends(require_roles(["field_auditor", "admin"])),
) -> dict[str, Any]:
    """Request additional supporting evidence from the community organization."""
    existing = get_cached_claim_detail(claim_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Claim '{claim_id}' not found")

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    actor_label = f"{user['display_name']} ({user['role']})"

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO evidence_requests (
                claim_code, requested_by_username, requested_by_display_name,
                requested_by_role, request_note, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, 'OPEN', ?)
            """,
            (
                claim_id,
                user["username"],
                user["display_name"],
                user["role"],
                payload.request_note.strip(),
                now_iso,
            ),
        )
        conn.commit()

    block = append_ledger_block(
        claim_id=claim_id,
        editor_role=actor_label,
        action="ADDITIONAL_EVIDENCE_REQUESTED",
        payload={
            "claim_id": claim_id,
            "request_note": payload.request_note.strip(),
            "requested_by": user["username"],
        },
    )
    warm_cache()
    return {
        "status": "ok",
        "claim_id": claim_id,
        "ledger_block": block,
        "claim_detail": get_cached_claim_detail(claim_id),
    }


@router.patch("/{claim_id}/evidence-requests/{request_id}")
def update_evidence_request_status(
    claim_id: str,
    request_id: int,
    payload: EvidenceRequestStatusUpdate,
    user: dict[str, Any] = Depends(require_roles(["community_lead", "field_auditor", "admin"])),
) -> dict[str, Any]:
    """Update status of an additional evidence request."""
    existing = get_cached_claim_detail(claim_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Claim '{claim_id}' not found")

    if user["role"] == "community_lead":
        if not claim_belongs_to_user(existing, user):
            raise HTTPException(status_code=403, detail="Access denied for this claim")
        if payload.status != "SUBMITTED":
            raise HTTPException(status_code=403, detail="Only verifiers may resolve evidence requests")

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM evidence_requests WHERE id = ? AND claim_code = ?",
            (request_id, claim_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Evidence request not found")
        resolved_at = now_iso if payload.status == "RESOLVED" else row["resolved_at"]
        resolved_by = user["username"] if payload.status == "RESOLVED" else row["resolved_by"]
        conn.execute(
            """
            UPDATE evidence_requests
            SET status = ?, resolved_at = ?, resolved_by = ?
            WHERE id = ?
            """,
            (payload.status, resolved_at, resolved_by, request_id),
        )
        conn.commit()

    warm_cache()
    return {"status": "ok", "claim_id": claim_id, "claim_detail": get_cached_claim_detail(claim_id)}


@router.post("/{claim_id}/inspections")
def schedule_field_inspection(
    claim_id: str,
    payload: InspectionScheduleCreate,
    user: dict[str, Any] = Depends(require_roles(["field_auditor", "admin"])),
) -> dict[str, Any]:
    """Schedule a field inspection for a claim."""
    existing = get_cached_claim_detail(claim_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Claim '{claim_id}' not found")
    try:
        datetime.strptime(payload.scheduled_date, "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="scheduled_date must be YYYY-MM-DD") from exc

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    actor_label = f"{user['display_name']} ({user['role']})"

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO inspection_schedules (
                claim_code, scheduled_date, assigned_inspector, priority_note,
                status, created_by, created_at
            )
            VALUES (?, ?, ?, ?, 'SCHEDULED', ?, ?)
            """,
            (
                claim_id,
                payload.scheduled_date,
                payload.assigned_inspector.strip(),
                payload.priority_note.strip(),
                user["username"],
                now_iso,
            ),
        )
        conn.commit()

    block = append_ledger_block(
        claim_id=claim_id,
        editor_role=actor_label,
        action="FIELD_INSPECTION_SCHEDULED",
        payload={
            "claim_id": claim_id,
            "scheduled_date": payload.scheduled_date,
            "assigned_inspector": payload.assigned_inspector.strip(),
            "priority_note": payload.priority_note.strip(),
        },
    )
    warm_cache()
    return {
        "status": "ok",
        "claim_id": claim_id,
        "ledger_block": block,
        "claim_detail": get_cached_claim_detail(claim_id),
    }


@router.patch("/{claim_id}/inspections/{inspection_id}")
def update_inspection_schedule(
    claim_id: str,
    inspection_id: int,
    payload: InspectionScheduleUpdate,
    user: dict[str, Any] = Depends(require_roles(["field_auditor", "admin"])),
) -> dict[str, Any]:
    """Update scheduled inspection status and optionally record completion results."""
    existing = get_cached_claim_detail(claim_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Claim '{claim_id}' not found")

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    actor_label = f"{user['display_name']} ({user['role']})"

    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM inspection_schedules WHERE id = ? AND claim_code = ?",
            (inspection_id, claim_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Inspection schedule not found")

        completed_at = now_iso if payload.status == "COMPLETED" else row["completed_at"]
        notes = payload.inspection_notes.strip() if payload.inspection_notes else row["inspection_notes"]
        survival = (
            payload.observed_survival_pct
            if payload.observed_survival_pct is not None
            else row["observed_survival_pct"]
        )
        conn.execute(
            """
            UPDATE inspection_schedules
            SET status = ?, completed_at = ?, observed_survival_pct = ?, inspection_notes = ?
            WHERE id = ?
            """,
            (payload.status, completed_at, survival, notes, inspection_id),
        )

        if payload.status == "COMPLETED" and notes:
            conn.execute(
                """
                INSERT INTO claim_workflow_state (
                    claim_code, last_inspection_by, last_inspection_at,
                    last_inspection_notes, last_inspection_survival_pct
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(claim_code) DO UPDATE SET
                    last_inspection_by = excluded.last_inspection_by,
                    last_inspection_at = excluded.last_inspection_at,
                    last_inspection_notes = excluded.last_inspection_notes,
                    last_inspection_survival_pct = excluded.last_inspection_survival_pct
                """,
                (claim_id, actor_label, now_iso, notes, survival),
            )
        conn.commit()

    block = append_ledger_block(
        claim_id=claim_id,
        editor_role=actor_label,
        action="FIELD_INSPECTION_UPDATED",
        payload={
            "claim_id": claim_id,
            "inspection_id": inspection_id,
            "status": payload.status,
            "observed_survival_pct": survival,
            "inspection_notes": notes,
        },
    )
    warm_cache()
    return {
        "status": "ok",
        "claim_id": claim_id,
        "ledger_block": block,
        "claim_detail": get_cached_claim_detail(claim_id),
    }


@router.post("/{claim_id}/evidence-uploads")
async def upload_evidence_photos(
    claim_id: str,
    files: list[UploadFile] = File(...),
    caption: str = Form(default=""),
    user: dict[str, Any] = Depends(require_roles(["community_lead", "field_auditor", "admin"])),
) -> dict[str, Any]:
    """Upload validated plantation photographs safely, associate with claim, and sign ledger block."""
    existing = get_cached_claim_detail(claim_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Claim '{claim_id}' not found")

    if user["role"] == "community_lead" and not claim_belongs_to_user(existing, user):
        raise HTTPException(
            status_code=403,
            detail="You can only upload evidence photos for claims owned by your account or organization.",
        )

    if not files or len(files) > 10:
        raise HTTPException(status_code=400, detail="Upload between 1 and 10 image files per request.")

    with get_connection() as conn:
        cfg_row = conn.execute(
            "SELECT value FROM app_config WHERE key = 'max_upload_mb'"
        ).fetchone()
    try:
        max_mb = max(1, min(50, int(float(cfg_row["value"])))) if cfg_row else 10
    except (TypeError, ValueError):
        max_mb = 10
    max_bytes = max_mb * 1024 * 1024

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    actor_label = f"{user['display_name']} ({user['role']})"
    saved_records: list[dict[str, object]] = []

    for up in files:
        raw_bytes = await up.read()
        meta = save_validated_image(
            claim_code=claim_id,
            raw_bytes=raw_bytes,
            original_filename=up.filename,
            declared_content_type=up.content_type,
            max_bytes=max_bytes,
        )
        saved_records.append(meta)

    clean_caption = caption.strip()[:400]
    with get_connection() as conn:
        for meta in saved_records:
            conn.execute(
                """
                INSERT INTO evidence_uploads (
                    claim_code, uploaded_by_user_id, uploaded_by_username,
                    uploaded_by_display_name, uploaded_by_org,
                    original_filename, stored_filename, content_type,
                    file_size_bytes, sha256_hash, caption, uploaded_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    claim_id,
                    user["id"],
                    user["username"],
                    user["display_name"],
                    user["organization"],
                    meta["original_filename"],
                    meta["stored_filename"],
                    meta["content_type"],
                    meta["file_size_bytes"],
                    meta["sha256_hash"],
                    clean_caption,
                    now_iso,
                ),
            )

        total_photos = conn.execute(
            "SELECT COUNT(*) FROM evidence_uploads WHERE claim_code = ?",
            (claim_id,),
        ).fetchone()[0]
        conn.execute(
            """
            INSERT INTO claim_workflow_state (
                claim_code, community_photo_count, community_survival_notes,
                community_submitted_by, community_submitted_at
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(claim_code) DO UPDATE SET
                community_photo_count = MAX(claim_workflow_state.community_photo_count, excluded.community_photo_count),
                community_submitted_by = excluded.community_submitted_by,
                community_submitted_at = excluded.community_submitted_at
            """,
            (
                claim_id,
                int(total_photos),
                clean_caption or "Plantation photographs uploaded.",
                actor_label,
                now_iso,
            ),
        )
        conn.execute(
            """
            UPDATE evidence_requests
            SET status = 'SUBMITTED'
            WHERE claim_code = ? AND status = 'OPEN'
            """,
            (claim_id,),
        )
        conn.commit()

    block = append_ledger_block(
        claim_id=claim_id,
        editor_role=actor_label,
        action="COMMUNITY_PHOTO_UPLOADED",
        payload={
            "claim_id": claim_id,
            "file_count": len(saved_records),
            "files": [
                {
                    "original_filename": m["original_filename"],
                    "sha256_hash": m["sha256_hash"],
                    "file_size_bytes": m["file_size_bytes"],
                }
                for m in saved_records
            ],
            "caption": clean_caption,
            "uploaded_by": user["username"],
        },
    )
    warm_cache()
    return {
        "status": "ok",
        "claim_id": claim_id,
        "ledger_block": block,
        "claim_detail": get_cached_claim_detail(claim_id),
    }


@router.get("/{claim_id}/evidence-uploads/{upload_id}/file")
def download_evidence_photo(
    claim_id: str,
    upload_id: int,
    user: dict[str, Any] = Depends(get_current_user),
) -> FileResponse:
    """Serve an uploaded evidence image only to authorized claim owners, verifiers, or admins."""
    existing = get_cached_claim_detail(claim_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Claim '{claim_id}' not found")

    if user["role"] == "carbon_buyer":
        raise HTTPException(
            status_code=403,
            detail="Private community field photographs are restricted to claim owners and accredited verifiers.",
        )
    if user["role"] == "community_lead" and not claim_belongs_to_user(existing, user):
        raise HTTPException(
            status_code=403,
            detail="You are not authorized to access evidence for this claim.",
        )

    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM evidence_uploads WHERE id = ? AND claim_code = ?",
            (upload_id, claim_id),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Evidence photograph record not found")

    file_path = resolve_stored_upload_path(row["stored_filename"])
    return FileResponse(
        path=file_path,
        media_type=row["content_type"],
        headers={
            "Content-Disposition": f'inline; filename="{row["original_filename"]}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=300",
        },
    )
