import { AlertTriangle, ArrowRight, MapPin, X } from "lucide-react";
import type { ClaimSummary } from "../types/tideproof";
import { VerdictPill } from "./VerdictPill";

interface ClaimInspectorDrawerProps {
  claim: ClaimSummary | null;
  onClose: () => void;
  onOpenVerification: (claimId: string) => void;
}

export function ClaimInspectorDrawer({
  claim,
  onClose,
  onOpenVerification,
}: ClaimInspectorDrawerProps) {
  if (!claim) return null;

  const sufficiencyPct = Math.round(claim.evidence_sufficiency_score * 100);
  const isSufficient = sufficiencyPct >= 55;

  return (
    <aside
      aria-label="Claim Inspector"
      className="absolute top-4 right-4 bottom-4 w-96 max-w-[calc(100vw-2rem)] bg-white border border-[#E2E8F0] rounded-lg flex flex-col z-20 overflow-hidden"
    >
      {/* Header */}
      <div className="px-5 py-4 border-b border-[#E2E8F0] flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2 mb-1.5">
            <span className="font-mono-code text-xs text-[#64748B] tabular-nums">
              {claim.claim_id}
            </span>
            <VerdictPill verdict={claim.verdict} />
          </div>
          <h2 className="text-base font-semibold text-[#0F172A] leading-snug truncate">
            {claim.project_name}
          </h2>
          <p className="text-xs text-[#475569] mt-0.5 truncate">{claim.proponent}</p>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="p-1.5 rounded-md text-[#64748B] hover:text-[#0F172A] hover:bg-[#F1F5F9] transition-colors"
          aria-label="Close inspector"
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      {/* Body */}
      <div className="p-5 space-y-5 overflow-y-auto flex-1">
        {/* Overlap Warning */}
        {claim.overlap_ids.length > 0 && (
          <div className="p-3.5 rounded-md bg-[#F5F3FF] border border-[#DDD6FE] flex items-start gap-2.5">
            <AlertTriangle className="w-4 h-4 text-[#5B21B6] shrink-0 mt-0.5" />
            <div className="text-xs text-[#5B21B6] leading-relaxed">
              <p className="font-semibold">Spatial Boundary Overlap Detected</p>
              <p className="mt-0.5">
                Intersects with{" "}
                <span className="font-mono-code font-medium">
                  {claim.overlap_ids.join(", ")}
                </span>
                {typeof claim.total_overlap_ha === "number" && claim.total_overlap_ha > 0
                  ? ` (${claim.total_overlap_ha.toFixed(2)} ha geometric overlap)`
                  : ""}
                . Boundary adjudication required before credit issuance.
              </p>
            </div>
          </div>
        )}

        {/* Key Metrics Grid */}
        <div className="grid grid-cols-2 gap-3">
          <div className="p-3 rounded-md bg-[#F8FAFC] border border-[#E2E8F0]">
            <p className="text-[11px] font-medium text-[#64748B] uppercase tracking-wider">
              Claimed Area
            </p>
            <p className="text-lg font-semibold text-[#0F172A] tabular-nums mt-0.5">
              {claim.claimed_area_ha.toFixed(2)}{" "}
              <span className="text-xs font-normal text-[#64748B]">ha</span>
            </p>
          </div>
          <div className="p-3 rounded-md bg-[#F8FAFC] border border-[#E2E8F0]">
            <p className="text-[11px] font-medium text-[#64748B] uppercase tracking-wider">
              Planting Year
            </p>
            <p className="text-lg font-semibold text-[#0F172A] tabular-nums mt-0.5">
              {claim.planting_year}
            </p>
          </div>
          <div className="p-3 rounded-md bg-[#F8FAFC] border border-[#E2E8F0]">
            <p className="text-[11px] font-medium text-[#64748B] uppercase tracking-wider">
              Audit Priority
            </p>
            <p className="text-lg font-semibold text-[#0F172A] tabular-nums mt-0.5">
              {claim.priority_score.toFixed(1)}
              <span className="text-xs font-normal text-[#64748B]"> / 100</span>
            </p>
          </div>
          <div className="p-3 rounded-md bg-[#F8FAFC] border border-[#E2E8F0]">
            <p className="text-[11px] font-medium text-[#64748B] uppercase tracking-wider">
              Region
            </p>
            <p className="text-sm font-medium text-[#0F172A] mt-1 truncate">
              {claim.region}
            </p>
          </div>
        </div>

        {/* Evidence Sufficiency Score Bar */}
        <div className="p-3.5 rounded-md bg-[#F8FAFC] border border-[#E2E8F0]">
          <div className="flex items-center justify-between text-xs mb-2">
            <span className="font-medium text-[#475569]">Evidence Sufficiency</span>
            <span className="font-semibold text-[#0F172A] tabular-nums">
              {sufficiencyPct}%
            </span>
          </div>
          <div className="h-2 w-full rounded-full bg-[#E2E8F0] overflow-hidden">
            <div
              className={`h-full rounded-full transition-all ${
                isSufficient ? "bg-[#0F766E]" : "bg-[#D97706]"
              }`}
              style={{ width: `${sufficiencyPct}%` }}
            />
          </div>
          <p className="text-[11px] text-[#64748B] mt-2 leading-relaxed">
            {isSufficient
              ? "Meets minimum spatial, temporal, and clear-sky thresholds for counterfactual testing."
              : "Below 55% sufficiency gate — satellite evidence is currently insufficient."}
          </p>
        </div>

        {/* Coordinates */}
        <div className="flex items-center gap-2 text-xs text-[#475569]">
          <MapPin className="w-3.5 h-3.5 text-[#64748B] shrink-0" />
          <span>Centroid:</span>
          <span className="font-mono-code tabular-nums text-[#0F172A]">
            {claim.centroid[0].toFixed(4)}°E, {claim.centroid[1].toFixed(4)}°N
          </span>
        </div>
      </div>

      {/* Footer CTA */}
      <div className="px-5 py-3.5 border-t border-[#E2E8F0] bg-[#F8FAFC]">
        <button
          type="button"
          onClick={() => onOpenVerification(claim.claim_id)}
          className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-md bg-[#0F766E] hover:bg-[#115E59] text-white text-sm font-medium transition-colors cursor-pointer"
        >
          <span>Open Full Verification</span>
          <ArrowRight className="w-4 h-4" />
        </button>
      </div>
    </aside>
  );
}
