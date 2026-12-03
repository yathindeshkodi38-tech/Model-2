import { useEffect, useMemo, useRef, useState } from "react";
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  ClipboardCheck,
  FileDown,
  Info,
  Link2,
  MessageSquarePlus,
  RefreshCw,
  Satellite,
  ShieldAlert,
  UserCheck,
} from "lucide-react";
import {
  createEvidenceRequest,
  fetchAuthorizedEvidenceBlobUrl,
  fetchClaimDetail,
  fetchClaims,
  fetchLedger,
  recordVerificationDecision,
  signoffReconciliation,
  submitCommunityEvidence,
  updateEvidenceRequestStatus,
  uploadEvidencePhotos,
} from "../api/client";
import type {
  ClaimDetail,
  ClaimSummary,
  EvidenceUploadItem,
  OfficialDecisionType,
  UserRole,
} from "../types/tideproof";
import { VerdictPill } from "../components/VerdictPill";
import { exportClaimDossierPdf } from "../utils/exportDossierPdf";

interface ClaimVerificationPageProps {
  selectedClaimId: string;
  onSelectClaim: (claimId: string) => void;
  userRole: UserRole;
  onLedgerUpdated: () => void;
}

type IndexMode = "NDVI" | "MNDWI";

function DataOriginTag({ kind }: { kind: "Observed" | "Inferred" | "Synthetic Demo" }) {
  const styles =
    kind === "Observed"
      ? "bg-[#F8FAFC] border-[#CBD5E1] text-[#475569]"
      : kind === "Synthetic Demo"
      ? "bg-[#FFFBEB] border-[#FDE68A] text-[#92400E]"
      : "bg-[#F0FDFA] border-[#99F6E4] text-[#0F766E]";
  return (
    <span className={`inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium border ${styles}`}>
      {kind}
    </span>
  );
}

function AuthorizedEvidencePreview({ item }: { item: EvidenceUploadItem }) {
  const [url, setUrl] = useState<string | null>(null);
  const [err, setErr] = useState(false);

  useEffect(() => {
    let mounted = true;
    let objectUrl: string | null = null;
    fetchAuthorizedEvidenceBlobUrl(item.file_url)
      .then((u) => {
        objectUrl = u;
        if (mounted) setUrl(u);
      })
      .catch(() => {
        if (mounted) setErr(true);
      });
    return () => {
      mounted = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [item.file_url]);

  return (
    <div className="p-2.5 rounded-md bg-[#F8FAFC] border border-[#E2E8F0] space-y-1.5">
      {err ? (
        <div className="h-28 rounded bg-white border border-[#E2E8F0] flex items-center justify-center text-xs text-[#64748B]">
          Image unavailable
        </div>
      ) : !url ? (
        <div className="h-28 rounded bg-white border border-[#E2E8F0] flex items-center justify-center text-xs text-[#64748B]">
          Loading image...
        </div>
      ) : (
        <a href={url} target="_blank" rel="noreferrer" className="block">
          <img
            src={url}
            alt={item.caption || item.original_filename}
            className="h-28 w-full object-cover rounded border border-[#E2E8F0]"
          />
        </a>
      )}
      <p className="text-xs font-medium text-[#0F172A] truncate">{item.original_filename}</p>
      {item.caption && <p className="text-[11px] text-[#475569] line-clamp-2">{item.caption}</p>}
      <p className="text-[10px] text-[#64748B]">
        By {item.uploaded_by_display_name} · {item.uploaded_at}
      </p>
    </div>
  );
}

function nearestQuarterLabel(isoDate: string | undefined, availableDates: string[]): string | undefined {
  if (!isoDate || availableDates.length === 0) return undefined;
  const target = isoDate.slice(0, 10);
  const firstOrAfter = availableDates.find((d) => d.slice(0, 10) >= target);
  return firstOrAfter ?? availableDates[availableDates.length - 1];
}

export function ClaimVerificationPage({
  selectedClaimId,
  onSelectClaim,
  userRole,
  onLedgerUpdated,
}: ClaimVerificationPageProps) {
  const [claimsList, setClaimsList] = useState<ClaimSummary[]>([]);
  const [detail, setDetail] = useState<ClaimDetail | null>(null);
  const [indexMode, setIndexMode] = useState<IndexMode>("NDVI");
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [retryCount, setRetryCount] = useState<number>(0);
  const [exportingPdf, setExportingPdf] = useState<boolean>(false);

  // Community evidence form state
  const [showEvidenceForm, setShowEvidenceForm] = useState<boolean>(false);
  const [photoCount, setPhotoCount] = useState<number>(8);
  const [saplingInput, setSaplingInput] = useState<string>("");
  const [survivalNotes, setSurvivalNotes] = useState<string>("");
  const [evidenceFiles, setEvidenceFiles] = useState<File[]>([]);

  // Verifier notes, decisions, and evidence request state
  const [entryKind, setEntryKind] = useState<"NOTE" | "DECISION">("NOTE");
  const [officialDecision, setOfficialDecision] = useState<OfficialDecisionType>("APPROVED_CONSISTENT");
  const [decisionNote, setDecisionNote] = useState<string>("");
  const [evidenceRequestNote, setEvidenceRequestNote] = useState<string>("");

  const [submittingAction, setSubmittingAction] = useState<boolean>(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionToast, setActionToast] = useState<{ message: string; hash: string } | null>(null);

  const canVerify = userRole === "field_auditor" || userRole === "admin";
  const canSubmitEvidence = userRole === "community_lead" || canVerify;

  const chartSectionRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetchClaims(undefined, controller.signal)
      .then((res) => setClaimsList(res.claims))
      .catch((err) => {
        if (err instanceof Error && err.name === "AbortError") return;
      });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    setDetail(null);
    setLoading(true);
    setError(null);
    setActionError(null);

    const controller = new AbortController();
    fetchClaimDetail(selectedClaimId, controller.signal)
      .then((data) => {
        setDetail(data);
        setError(null);
      })
      .catch((err) => {
        if (err instanceof Error && err.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to load claim verification");
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => controller.abort();
  }, [selectedClaimId, retryCount]);

  const fetchStatus = detail?.satellite_fetch_status;
  useEffect(() => {
    if (fetchStatus !== "queued" && fetchStatus !== "fetching" && fetchStatus !== "retrying") return;
    if (detail?.claim_id !== selectedClaimId) return;

    const controller = new AbortController();
    let timer: number;
    async function refresh() {
      try {
        const updated = await fetchClaimDetail(selectedClaimId, controller.signal);
        if (!controller.signal.aborted) setDetail(updated);
      } catch {
        // Keep the dossier visible during transient polling failures.
      }
      if (!controller.signal.aborted) timer = window.setTimeout(refresh, 5000);
    }
    timer = window.setTimeout(refresh, 5000);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [detail?.claim_id, fetchStatus, selectedClaimId]);

  const chartData = useMemo(() => {
    if (!detail) return [];
    return detail.time_series.map((pt) => ({
      date: pt.date,
      claimValue: indexMode === "NDVI" ? pt.claim_ndvi : pt.claim_mndwi,
      controlMean: indexMode === "NDVI" ? pt.control_ndvi_mean : pt.control_mndwi_mean,
      controlIqrRange: indexMode === "NDVI" ? pt.control_ndvi_iqr : undefined,
    }));
  }, [detail, indexMode]);

  const plantingMarker = useMemo(() => {
    if (!detail) return undefined;
    const dates = detail.time_series.map((p) => p.date);
    return nearestQuarterLabel(
      detail.claimed_planting_date ?? `${detail.planting_year}-01-01`,
      dates
    );
  }, [detail]);

  if (loading && !detail) {
    return (
      <div className="max-w-7xl mx-auto px-6 py-8">
        <div className="bg-white border border-[#E2E8F0] rounded-lg p-8 flex items-center gap-3 text-sm text-[#64748B]">
          <RefreshCw className="w-4 h-4 animate-spin text-[#0F766E]" />
          <span>
            Loading verification dossier for{" "}
            <span className="font-mono-code font-medium text-[#0F172A]">{selectedClaimId}</span>...
          </span>
        </div>
      </div>
    );
  }

  if (error || !detail) {
    return (
      <div className="max-w-7xl mx-auto px-6 py-8">
        <div className="bg-[#FFF1F2] border border-[#FECDD3] rounded-lg p-6 flex items-center justify-between gap-4">
          <div className="text-sm text-[#9F1239]">
            {error ?? `Claim dossier unavailable for ${selectedClaimId}.`}
          </div>
          <button
            type="button"
            onClick={() => setRetryCount((c) => c + 1)}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-white border border-[#FECDD3] text-xs font-medium text-[#9F1239] hover:bg-[#FFE4E6] cursor-pointer shrink-0"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            <span>Retry</span>
          </button>
        </div>
      </div>
    );
  }

  const stats = detail.statistical_comparison;
  const suff = detail.sufficiency_breakdown;
  const suffScore100 = Math.round(
    suff.score_0_100 ?? detail.evidence_sufficiency_score * 100
  );
  const supportsList =
    detail.verdict_explanation.evidence_supports ?? detail.verdict_explanation.key_signals;
  const cannotEstablishList =
    detail.verdict_explanation.evidence_cannot_establish ?? detail.verdict_explanation.caveats;

  const sufficiencyFactors = [
    { label: "Plot Size (vs. 10m pixels)", value: Math.round(suff.spatial_boundary_clarity * 100) },
    { label: "Restoration Age (months)", value: Math.round(suff.temporal_coverage * 100) },
    { label: "Clear-Sky Coverage", value: Math.round(suff.cloud_free_observation_ratio * 100) },
    { label: "Valid Observations", value: Math.round(suff.control_twin_match_quality * 100) },
  ];

  const deltaClaim = stats.delta_claim ?? stats.post_planting_ndvi_delta;
  const deltaControls = stats.delta_controls_mean ?? 0;
  const imageryStatus = fetchStatus && {
    queued: "Satellite imagery queued",
    fetching: "Fetching satellite imagery",
    retrying: "Imagery fetch interrupted. Retrying automatically.",
    ready: "Satellite imagery available",
    no_imagery: "No usable imagery found. TideProof will check again.",
    invalid_plot: "This plot exceeds the satellite processing limits. Check its boundary.",
  }[fetchStatus];
  const imageryPending = fetchStatus === "queued" || fetchStatus === "fetching" || fetchStatus === "retrying";
  const provenance = detail.satellite_provenance;

  return (
    <div className="max-w-7xl mx-auto px-6 py-6 space-y-6">
      {/* Top Selector & Metadata Bar */}
      <section className="bg-white border border-[#E2E8F0] rounded-lg p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-3 min-w-0">
            <label
              htmlFor="claim-selector"
              className="text-xs font-medium text-[#64748B] uppercase tracking-wider shrink-0"
            >
              Select Claim
            </label>
            <select
              id="claim-selector"
              value={selectedClaimId}
              onChange={(e) => onSelectClaim(e.target.value)}
              className="px-3 py-1.5 rounded-md border border-[#CBD5E1] bg-white text-sm font-medium text-[#0F172A] focus:outline-none focus:border-[#0F766E] cursor-pointer max-w-full sm:max-w-md"
            >
              {(claimsList.length > 0 ? claimsList : [detail]).map((c) => (
                <option key={c.claim_id} value={c.claim_id}>
                  {c.claim_id} — {c.project_name}
                </option>
              ))}
            </select>
            <div className="flex flex-wrap items-center gap-1.5 shrink-0">
              <span className="text-[11px] text-[#64748B]">Automated Recommendation:</span>
              {imageryPending && detail.data_origin !== "real_sentinel2_observations"
                ? <span role="status" className="text-xs text-[#92400E]">{imageryStatus}</span>
                : <VerdictPill verdict={detail.verdict} />}
              {detail.stac_metadata ? (
                <span
                  title={`Verified Element84 STAC Scene: ${detail.stac_metadata.scene_id} (${detail.stac_metadata.acquisition_date})`}
                  className="px-2 py-0.5 rounded text-[10px] font-medium bg-[#ECFDF5] border border-[#A7F3D0] text-[#065F46]"
                >
                  {detail.data_origin === "real_sentinel2_observations"
                    ? "Sentinel-2 L2A Observed"
                    : "Real STAC Scene + Demo Series"}
                </span>
              ) : detail.data_origin === "pending_satellite_observations" ||
                detail.data_origin === "insufficient_satellite_observations" ? (
                <span className="px-2 py-0.5 rounded text-[10px] font-medium bg-[#FFFBEB] border border-[#FDE68A] text-[#92400E]">
                  {imageryPending ? "Evidence pending" : "Insufficient Satellite Data"}
                </span>
              ) : (
                <span className="px-2 py-0.5 rounded text-[10px] font-medium bg-[#F8FAFC] border border-[#E2E8F0] text-[#64748B]">
                  Synthetic Demo Series
                </span>
              )}
            </div>
          </div>

          <button
            type="button"
            disabled={exportingPdf}
            onClick={async () => {
              try {
                setExportingPdf(true);
                const ledger = await fetchLedger().catch(() => null);
                await exportClaimDossierPdf(detail, ledger, chartSectionRef.current);
              } finally {
                setExportingPdf(false);
              }
            }}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-md bg-[#0F766E] hover:bg-[#115E59] text-white text-xs font-medium transition-colors cursor-pointer disabled:opacity-50 shrink-0"
          >
            <FileDown className="w-3.5 h-3.5" />
            <span>{exportingPdf ? "Exporting..." : "Export Dossier (PDF)"}</span>
          </button>
        </div>

        <div className="grid grid-cols-2 md:grid-cols-5 gap-4 pt-3 border-t border-[#E2E8F0] text-xs">
          <div className="min-w-0">
            <span className="text-[#64748B] block">Claim ID</span>
            <span className="font-mono-code font-medium text-[#0F172A] mt-0.5 block">
              {detail.claim_id}
            </span>
          </div>
          <div className="min-w-0">
            <span className="text-[#64748B] block">Community / Organization</span>
            <span className="font-medium text-[#0F172A] mt-0.5 block truncate">
              {detail.community_name ? `${detail.community_name} · ` : ""}
              {detail.proponent}
            </span>
          </div>
          <div className="min-w-0">
            <span className="text-[#64748B] flex items-center gap-1.5">
              <span>Area</span>
              <DataOriginTag kind="Observed" />
            </span>
            <span className="font-semibold text-[#0F172A] tabular-nums mt-0.5 block">
              {detail.claimed_area_ha.toFixed(2)} ha
            </span>
          </div>
          <div className="min-w-0">
            <span className="text-[#64748B] block">Claimed Planting Date</span>
            <span className="font-semibold text-[#0F172A] tabular-nums mt-0.5 block">
              {detail.claimed_planting_date ?? detail.planting_year}
            </span>
          </div>
          <div className="min-w-0">
            <span className="text-[#64748B] block">Official Human Decision</span>
            <span className="font-semibold text-[#0F766E] mt-0.5 block truncate">
              {detail.official_human_decision?.official_decision
                ? detail.official_human_decision.official_decision.replace(/_/g, " ")
                : "Pending Human Decision"}
            </span>
          </div>
        </div>

        <p className="text-sm text-[#475569] pt-3 border-t border-[#E2E8F0] leading-relaxed">
          {detail.verdict_explanation.summary}
        </p>
      </section>

      {actionToast && (
        <div className="p-3.5 rounded-md bg-[#ECFDF5] border border-[#A7F3D0] text-xs text-[#065F46] space-y-0.5">
          <p className="font-semibold">{actionToast.message}</p>
          <p className="font-mono-code text-[11px] break-all">
            SHA-256 Block Hash: {actionToast.hash}
          </p>
        </div>
      )}

      {actionError && (
        <div className="p-3.5 rounded-md bg-[#FFF1F2] border border-[#FECDD3] text-xs text-[#9F1239]">
          {actionError}
        </div>
      )}

      {/* Main Grid: 2/3 Main Column + 1/3 Side Column */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Main Column */}
        <div className="lg:col-span-2 space-y-6">
          {/* Interactive NDVI & MNDWI Time-Series Chart */}
          <section ref={chartSectionRef} className="bg-white border border-[#E2E8F0] rounded-lg p-5">
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 mb-4">
              <div>
                <div className="flex items-center gap-2">
                  <h2 className="text-sm font-semibold text-[#0F172A]">
                    Sentinel-2 Spectral Trajectory
                  </h2>
                  <DataOriginTag
                    kind={
                      detail.data_origin === "real_sentinel2_observations" ||
                      detail.data_origin === "pending_satellite_observations" ||
                      detail.data_origin === "insufficient_satellite_observations"
                        ? "Observed"
                        : "Synthetic Demo"
                    }
                  />
                </div>
                <p className="text-xs text-[#64748B] mt-0.5">
                  {stats.matched_control_count > 0
                    ? `Claimed plot vs. ${stats.matched_control_count} nearest matched coastal control twins`
                    : "Sentinel-2 band-derived index observations for claimed polygon"}
                </p>
              </div>
              <div className="inline-flex rounded-md border border-[#E2E8F0] bg-[#F8FAFC] p-0.5 self-start">
                {(["NDVI", "MNDWI"] as IndexMode[]).map((mode) => (
                  <button
                    key={mode}
                    type="button"
                    onClick={() => setIndexMode(mode)}
                    className={`px-3 py-1 rounded text-xs font-medium transition-colors cursor-pointer ${
                      indexMode === mode
                        ? "bg-white text-[#0F766E] border border-[#E2E8F0]"
                        : "text-[#475569] hover:text-[#0F172A]"
                    }`}
                  >
                    {mode}
                  </button>
                ))}
              </div>
            </div>

            {chartData.length === 0 ? (
              <div className="h-56 rounded-md border border-dashed border-[#CBD5E1] bg-[#F8FAFC] flex flex-col items-center justify-center p-6 text-center space-y-2">
                <Satellite className="w-6 h-6 text-[#64748B]" />
                <p className="text-xs font-medium text-[#0F172A]">
                  No Satellite Time-Series Observations Available Yet
                </p>
                <p className="text-xs text-[#64748B] max-w-md">
                  This polygon has 0 clear-sky Sentinel-2 observations available for the evaluated timeline. TideProof does not fabricate synthetic observations to populate charts.
                </p>
              </div>
            ) : (
              <>
                <div className="h-72 w-full">
                  <ResponsiveContainer key={detail.claim_id} width="100%" height="100%">
                    <ComposedChart key={`${detail.claim_id}-${indexMode}`} data={chartData} margin={{ top: 24, right: 16, left: -12, bottom: 0 }}>
                      <CartesianGrid stroke="#E2E8F0" strokeDasharray="3 3" vertical={false} />
                      <XAxis
                        dataKey="date"
                        tick={{ fontSize: 11, fill: "#64748B" }}
                        tickLine={false}
                        axisLine={{ stroke: "#E2E8F0" }}
                        interval="preserveStartEnd"
                      />
                      <YAxis
                        domain={[-0.6, 0.9]}
                        tick={{ fontSize: 11, fill: "#64748B" }}
                        tickLine={false}
                        axisLine={false}
                        tickFormatter={(v: number) => v.toFixed(1)}
                      />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: "#FFFFFF",
                          borderColor: "#E2E8F0",
                          borderRadius: "6px",
                          fontSize: "12px",
                          boxShadow: "none",
                        }}
                      />
                      {plantingMarker && (
                        <ReferenceLine
                          x={plantingMarker}
                          stroke="#0F766E"
                          strokeDasharray="4 4"
                          label={{
                            value: `Planting: ${detail.planting_year}`,
                            position: "top",
                            fill: "#0F766E",
                            fontSize: 11,
                          }}
                        />
                      )}
                      {(detail.disturbance_recovery?.events ?? []).map((ev) => {
                        const dates = detail.time_series.map((p) => p.date);
                        const xDate = nearestQuarterLabel(`${ev.quarter}-01`, dates);
                        if (!xDate) return null;
                        return (
                          <ReferenceLine
                            key={ev.event_id}
                            x={xDate}
                            stroke="#CBD5E1"
                            strokeDasharray="2 3"
                            label={{
                              value: ev.label.split(" (")[0],
                              position: "insideTopRight",
                              fill: "#94A3B8",
                              fontSize: 10,
                            }}
                          />
                        );
                      })}
                      {indexMode === "NDVI" && (
                        <Area
                          type="monotone"
                          dataKey="controlIqrRange"
                          stroke="none"
                          fill="#94A3B8"
                          fillOpacity={0.18}
                          name="Control Twins IQR"
                          isAnimationActive={false}
                        />
                      )}
                      <Line
                        type="monotone"
                        dataKey="controlMean"
                        stroke="#64748B"
                        strokeWidth={1.5}
                        strokeDasharray="5 4"
                        dot={false}
                        connectNulls={false}
                        name="Matched Control Mean"
                        isAnimationActive={false}
                      />
                      <Line
                        type="monotone"
                        dataKey="claimValue"
                        stroke="#0F766E"
                        strokeWidth={2.25}
                        dot={{ r: 2.5, fill: "#0F766E" }}
                        name="Claimed Plot"
                        isAnimationActive={false}
                      />
                    </ComposedChart>
                  </ResponsiveContainer>
                </div>

                <div className="flex flex-wrap items-center gap-5 mt-3 pt-3 border-t border-[#E2E8F0] text-xs text-[#475569]">
                  <span className="inline-flex items-center gap-2">
                    <span className="w-4 h-0.5 bg-[#0F766E]" />
                    <span>Claimed Plot</span>
                  </span>
                  <span className="inline-flex items-center gap-2">
                    <span className="w-4 h-0.5 border-t-2 border-dashed border-[#64748B]" />
                    <span>Matched Control Twins Mean</span>
                  </span>
                  {indexMode === "NDVI" && (
                    <span className="inline-flex items-center gap-2">
                      <span className="w-3 h-2.5 bg-[#94A3B8]/25 border border-[#94A3B8]/40 rounded-xs" />
                      <span>Control Twins IQR</span>
                    </span>
                  )}
                </div>
              </>
            )}
          </section>

          {/* Satellite Data Provenance & Transparency Card */}
          <section className="bg-white border border-[#E2E8F0] rounded-lg p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Satellite className="w-4 h-4 text-[#0F766E]" />
                <h2 className="text-sm font-semibold text-[#0F172A]">
                  Satellite &amp; Baseline Data Transparency
                </h2>
              </div>
              <span className="text-[11px] font-mono-code text-[#64748B]">
                {imageryStatus && <span role="status" className="block">{imageryStatus}</span>}
                Origin: {provenance?.data_origin ?? detail.data_origin ?? "synthetic_demo"}
              </span>
            </div>

            <p className="text-xs text-[#475569] leading-relaxed">
              {provenance?.provenance_note ??
                "Combines cached Global Mangrove Watch (2020) baseline coverage with Sentinel-2 derived NDVI and MNDWI indicators."}
            </p>

            {/* 4-Way Explicit Data Category Breakdown */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
              <div className="p-3 rounded-md bg-[#F8FAFC] border border-[#E2E8F0] space-y-1">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-[#0F172A]">1. Actual Satellite Observations</span>
                  <span
                    className={`px-1.5 py-0.5 rounded text-[10px] font-medium border ${
                      detail.stac_metadata
                        ? "bg-[#ECFDF5] border-[#A7F3D0] text-[#065F46]"
                        : "bg-white border-[#E2E8F0] text-[#64748B]"
                    }`}
                  >
                    {detail.stac_metadata ? "STAC Verified" : "Not Present"}
                  </span>
                </div>
                {detail.stac_metadata ? (
                  <div className="text-[11px] text-[#475569] space-y-0.5">
                    <p className="font-mono-code text-[#0F172A]">{detail.stac_metadata.scene_id}</p>
                    <p className="tabular-nums">
                      Date: {detail.stac_metadata.acquisition_date} · Cloud:{" "}
                      {detail.stac_metadata.scene_cloud_cover_pct.toFixed(1)}%
                    </p>
                  </div>
                ) : (
                  <p className="text-[11px] text-[#64748B]">
                    No live STAC scene attached to this record.
                  </p>
                )}
              </div>

              <div className="p-3 rounded-md bg-[#F8FAFC] border border-[#E2E8F0] space-y-1">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-[#0F172A]">
                    {detail.data_origin === "real_sentinel2_observations"
                      ? "2. Multi-Temporal Optical Series"
                      : "2. Optical Time-Series Coverage"}
                  </span>
                  <span
                    className={`px-1.5 py-0.5 rounded text-[10px] font-medium border ${
                      detail.data_origin === "real_sentinel2_observations"
                        ? "bg-[#ECFDF5] border-[#A7F3D0] text-[#065F46]"
                        : "bg-[#FFFBEB] border-[#FDE68A] text-[#92400E]"
                    }`}
                  >
                    {detail.time_series.length > 0 ? `${detail.time_series.length} Scenes` : "None"}
                  </span>
                </div>
                <p className="text-[11px] text-[#475569] tabular-nums">
                  {provenance?.observation_window_start && provenance?.observation_window_end
                    ? `Sentinel-2 band window (${provenance.observation_window_start} to ${provenance.observation_window_end}) · Scene cloud mean ${(provenance?.cloud_cover_pct ?? 0).toFixed(1)}%`
                    : "Insufficient clear-sky Sentinel-2 imagery; no fake series generated."}
                </p>
              </div>

              <div className="p-3 rounded-md bg-[#F8FAFC] border border-[#E2E8F0] space-y-1">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-[#0F172A]">3. Historical GMW Baseline</span>
                  <DataOriginTag kind="Observed" />
                </div>
                <p className="text-[11px] text-[#475569] tabular-nums">
                  {provenance?.gmw_baseline_source ?? "Global Mangrove Watch (2020)"} · Pre-restoration cover:{" "}
                  {stats.gmw_baseline_overlap_pct.toFixed(1)}%
                </p>
              </div>

              <div className="p-3 rounded-md bg-[#F8FAFC] border border-[#E2E8F0] space-y-1">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-[#0F172A]">4. Derived Vegetation Indices</span>
                  <DataOriginTag kind="Inferred" />
                </div>
                {provenance?.derived_vegetation_indices?.indices.length ? (
                  <p className="text-[11px] text-[#475569] tabular-nums">
                    NDVI: {provenance.derived_vegetation_indices.earliest_ndvi?.toFixed(2)} →{" "}
                    {provenance.derived_vegetation_indices.latest_ndvi?.toFixed(2)} · MNDWI:{" "}
                    {provenance.derived_vegetation_indices.earliest_mndwi?.toFixed(2)} →{" "}
                    {provenance.derived_vegetation_indices.latest_mndwi?.toFixed(2)}
                  </p>
                ) : (
                  <p className="text-[11px] text-[#64748B]">
                    NDVI and MNDWI pending initial satellite pass.
                  </p>
                )}
              </div>
            </div>

            {detail.time_series.length > 0 && (
              <div className="p-3 rounded-md bg-[#F8FAFC] border border-[#E2E8F0] grid grid-cols-3 gap-3 text-xs">
                <div>
                  <span className="text-[#64748B] block">Pre-Planting ΔNDVI</span>
                  <span className="font-semibold text-[#0F172A] tabular-nums">
                    {stats.pre_planting_ndvi_delta >= 0 ? "+" : ""}
                    {stats.pre_planting_ndvi_delta.toFixed(2)}
                  </span>
                </div>
                <div>
                  <span className="text-[#64748B] block">Post-Planting ΔNDVI</span>
                  <span className="font-semibold text-[#0F172A] tabular-nums">
                    {stats.post_planting_ndvi_delta >= 0 ? "+" : ""}
                    {stats.post_planting_ndvi_delta.toFixed(2)}
                  </span>
                </div>
                <div>
                  <span className="text-[#64748B] block">Claim vs Control Slope</span>
                  <span className="font-semibold text-[#0F172A] tabular-nums">
                    {stats.ndvi_slope_per_year.toFixed(3)} vs {stats.control_slope_per_year.toFixed(3)} /yr
                  </span>
                </div>
              </div>
            )}
          </section>

          {/* Counterfactual Comparison Strip */}
          <section className="grid grid-cols-2 sm:grid-cols-4 gap-4">
            <div className="bg-white border border-[#E2E8F0] rounded-lg p-4">
              <div className="flex items-center justify-between gap-1">
                <p className="text-[11px] font-medium text-[#64748B] uppercase tracking-wider">
                  Claim ΔNDVI
                </p>
                <DataOriginTag
                  kind={
                    detail.data_origin === "real_sentinel2_observations" || detail.time_series.length === 0
                      ? "Observed"
                      : "Synthetic Demo"
                  }
                />
              </div>
              <p className="text-xl font-semibold text-[#0F172A] tabular-nums mt-1.5">
                {deltaClaim > 0 ? "+" : ""}
                {deltaClaim.toFixed(2)}
              </p>
            </div>
            <div className="bg-white border border-[#E2E8F0] rounded-lg p-4">
              <div className="flex items-center justify-between gap-1">
                <p className="text-[11px] font-medium text-[#64748B] uppercase tracking-wider">
                  Controls ΔNDVI
                </p>
                <DataOriginTag kind="Inferred" />
              </div>
              <p className="text-xl font-semibold text-[#0F172A] tabular-nums mt-1.5">
                {deltaControls > 0 ? "+" : ""}
                {deltaControls.toFixed(2)}
              </p>
            </div>
            <div className="bg-white border border-[#E2E8F0] rounded-lg p-4">
              <div className="flex items-center justify-between gap-1">
                <p className="text-[11px] font-medium text-[#64748B] uppercase tracking-wider">
                  Z-Score / Rank
                </p>
                <DataOriginTag kind="Inferred" />
              </div>
              <p className="text-xl font-semibold text-[#0F172A] tabular-nums mt-1.5">
                {(stats.z_score ?? 0).toFixed(2)}
                <span className="text-xs font-normal text-[#64748B]">
                  {" "}
                  ({Math.round(stats.percentile_rank ?? 50)}th)
                </span>
              </p>
            </div>
            <div className="bg-white border border-[#E2E8F0] rounded-lg p-4">
              <div className="flex items-center justify-between gap-1">
                <p className="text-[11px] font-medium text-[#64748B] uppercase tracking-wider">
                  Matched Twins
                </p>
                <DataOriginTag kind="Inferred" />
              </div>
              <p className="text-xl font-semibold text-[#0F172A] tabular-nums mt-1.5">
                {stats.matched_control_count}{" "}
                <span className="text-xs font-normal text-[#64748B]">plots</span>
              </p>
            </div>
          </section>

          {/* Two Side-by-Side Evidence Cards */}
          <section className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="bg-white border border-[#E2E8F0] rounded-lg p-5">
              <div className="flex items-center gap-2 mb-3">
                <CheckCircle2 className="w-4 h-4 text-[#0F766E]" />
                <h3 className="text-sm font-semibold text-[#0F172A]">
                  What the evidence supports
                </h3>
              </div>
              <ul className="space-y-2 text-xs text-[#475569] leading-relaxed list-disc pl-4">
                {supportsList.map((item, idx) => (
                  <li key={idx}>{item}</li>
                ))}
              </ul>
            </div>

            <div className="bg-white border border-[#E2E8F0] rounded-lg p-5">
              <div className="flex items-center gap-2 mb-3">
                <Info className="w-4 h-4 text-[#64748B]" />
                <h3 className="text-sm font-semibold text-[#0F172A]">
                  What the evidence cannot establish
                </h3>
              </div>
              <ul className="space-y-2 text-xs text-[#475569] leading-relaxed list-disc pl-4">
                {cannotEstablishList.map((item, idx) => (
                  <li key={idx}>{item}</li>
                ))}
              </ul>
            </div>
          </section>

          {/* Human Verification Decisions & Notes (Explicitly Separate from Automated Recommendation) */}
          <section className="bg-white border border-[#E2E8F0] rounded-lg p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <UserCheck className="w-4 h-4 text-[#0F766E]" />
                <div>
                  <h3 className="text-sm font-semibold text-[#0F172A]">
                    Official Human Verification Decisions &amp; Reviewer Notes
                  </h3>
                  <p className="text-xs text-[#64748B]">
                    Recorded separately from automated diagnostic recommendations and signed to the SHA-256 ledger.
                  </p>
                </div>
              </div>
              <span className="px-2.5 py-0.5 rounded-full text-xs font-medium bg-[#F0FDFA] border border-[#99F6E4] text-[#0F766E]">
                {detail.official_human_decision?.official_decision
                  ? detail.official_human_decision.official_decision.replace(/_/g, " ")
                  : "Awaiting Official Decision"}
              </span>
            </div>

            {(detail.verification_decisions?.length ?? 0) > 0 && (
              <div className="space-y-2">
                {detail.verification_decisions?.map((entry) => (
                  <div
                    key={entry.id}
                    className={`p-3 rounded-md border text-xs space-y-1 ${
                      entry.entry_kind === "DECISION"
                        ? "bg-[#F0FDFA] border-[#99F6E4]"
                        : "bg-[#F8FAFC] border-[#E2E8F0]"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold text-[#0F172A]">
                        {entry.author_display_name} ({entry.author_role}) —{" "}
                        {entry.entry_kind === "DECISION"
                          ? entry.official_decision?.replace(/_/g, " ")
                          : "Verification Note"}
                      </span>
                      <span className="text-[11px] text-[#64748B] tabular-nums">
                        {entry.created_at}
                      </span>
                    </div>
                    <p className="text-[#475569]">{entry.note}</p>
                  </div>
                ))}
              </div>
            )}

            {canVerify && (
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!decisionNote.trim()) return;
                  try {
                    setSubmittingAction(true);
                    setActionError(null);
                    const res = await recordVerificationDecision(detail.claim_id, {
                      entry_kind: entryKind,
                      official_decision: entryKind === "DECISION" ? officialDecision : undefined,
                      note: decisionNote.trim(),
                    });
                    setDetail((current) => current?.claim_id === res.claim_detail.claim_id
                      ? { ...res.claim_detail, satellite_fetch_status: current.satellite_fetch_status }
                      : current);
                    setDecisionNote("");
                    setActionToast({
                      message: `${entryKind === "DECISION" ? "Official verification decision" : "Verification note"} signed to Block #${res.ledger_block.block_index}`,
                      hash: res.ledger_block.block_hash,
                    });
                    onLedgerUpdated();
                  } catch (err) {
                    setActionError(err instanceof Error ? err.message : "Failed to record decision");
                  } finally {
                    setSubmittingAction(false);
                  }
                }}
                className="p-3.5 rounded-md bg-[#F8FAFC] border border-[#E2E8F0] space-y-3"
              >
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-[11px] font-medium text-[#475569] mb-1">
                      Entry Type
                    </label>
                    <select
                      value={entryKind}
                      onChange={(e) => setEntryKind(e.target.value as "NOTE" | "DECISION")}
                      className="w-full px-2.5 py-1.5 rounded border border-[#CBD5E1] bg-white text-xs"
                    >
                      <option value="NOTE">Verification Note (Advisory)</option>
                      <option value="DECISION">Official Human Verification Decision</option>
                    </select>
                  </div>
                  {entryKind === "DECISION" && (
                    <div>
                      <label className="block text-[11px] font-medium text-[#475569] mb-1">
                        Official Decision
                      </label>
                      <select
                        value={officialDecision}
                        onChange={(e) => setOfficialDecision(e.target.value as OfficialDecisionType)}
                        className="w-full px-2.5 py-1.5 rounded border border-[#CBD5E1] bg-white text-xs"
                      >
                        <option value="APPROVED_CONSISTENT">Approved Consistent</option>
                        <option value="REJECTED_CONTRADICTED">Rejected Contradicted</option>
                        <option value="NEEDS_ADDITIONAL_EVIDENCE">Needs Additional Evidence</option>
                        <option value="ESCALATED_DISPUTED">Escalated Disputed</option>
                      </select>
                    </div>
                  )}
                </div>
                <div>
                  <label className="block text-[11px] font-medium text-[#475569] mb-1">
                    Reviewer Rationale / Notes
                  </label>
                  <textarea
                    rows={2}
                    value={decisionNote}
                    onChange={(e) => setDecisionNote(e.target.value)}
                    placeholder="Document field evidence comparison, GMW baseline review, or decision rationale..."
                    required
                    minLength={3}
                    className="w-full px-2.5 py-1.5 rounded border border-[#CBD5E1] bg-white text-xs"
                  />
                </div>
                <button
                  type="submit"
                  disabled={submittingAction}
                  className="px-3.5 py-1.5 rounded-md bg-[#0F766E] hover:bg-[#115E59] text-white text-xs font-medium cursor-pointer disabled:opacity-50"
                >
                  {submittingAction
                    ? "Signing Block..."
                    : entryKind === "DECISION"
                    ? "Record Official Decision & Sign Block"
                    : "Add Verification Note & Sign Block"}
                </button>
              </form>
            )}
          </section>

          {/* Additional Evidence Requests */}
          <section className="bg-white border border-[#E2E8F0] rounded-lg p-5 space-y-3">
            <div className="flex items-center gap-2">
              <MessageSquarePlus className="w-4 h-4 text-[#0F766E]" />
              <h3 className="text-sm font-semibold text-[#0F172A]">
                Additional Evidence Requests
              </h3>
            </div>

            {(detail.evidence_requests?.length ?? 0) === 0 ? (
              <p className="text-xs text-[#64748B]">No additional evidence requests logged for this claim.</p>
            ) : (
              <div className="space-y-2">
                {detail.evidence_requests?.map((req) => (
                  <div
                    key={req.id}
                    className="p-3 rounded-md bg-[#F8FAFC] border border-[#E2E8F0] flex flex-wrap items-center justify-between gap-3 text-xs"
                  >
                    <div className="space-y-0.5">
                      <span
                        className={`inline-block px-2 py-0.5 rounded-full text-[10px] font-medium border ${
                          req.status === "OPEN"
                            ? "bg-[#FFFBEB] border-[#FDE68A] text-[#92400E]"
                            : req.status === "SUBMITTED"
                            ? "bg-[#F0FDFA] border-[#99F6E4] text-[#0F766E]"
                            : "bg-[#ECFDF5] border-[#A7F3D0] text-[#065F46]"
                        }`}
                      >
                        {req.status}
                      </span>
                      <p className="text-[#0F172A] mt-1">{req.request_note}</p>
                      <p className="text-[11px] text-[#64748B]">
                        Requested by {req.requested_by_display_name} · {req.created_at}
                      </p>
                    </div>
                    {canVerify && req.status !== "RESOLVED" && (
                      <button
                        type="button"
                        onClick={async () => {
                          const res = await updateEvidenceRequestStatus(
                            detail.claim_id,
                            req.id,
                            "RESOLVED"
                          );
                          setDetail((current) => current?.claim_id === res.claim_detail.claim_id
                      ? { ...res.claim_detail, satellite_fetch_status: current.satellite_fetch_status }
                      : current);
                        }}
                        className="px-2.5 py-1 rounded border border-[#0F766E] text-[#0F766E] hover:bg-[#F0FDFA] text-[11px] font-medium cursor-pointer"
                      >
                        Mark Resolved
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}

            {canVerify && (
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!evidenceRequestNote.trim()) return;
                  try {
                    setSubmittingAction(true);
                    setActionError(null);
                    const res = await createEvidenceRequest(
                      detail.claim_id,
                      evidenceRequestNote.trim()
                    );
                    setDetail((current) => current?.claim_id === res.claim_detail.claim_id
                      ? { ...res.claim_detail, satellite_fetch_status: current.satellite_fetch_status }
                      : current);
                    setEvidenceRequestNote("");
                    setActionToast({
                      message: `Evidence request issued on Block #${res.ledger_block.block_index}`,
                      hash: res.ledger_block.block_hash,
                    });
                    onLedgerUpdated();
                  } catch (err) {
                    setActionError(err instanceof Error ? err.message : "Failed to request evidence");
                  } finally {
                    setSubmittingAction(false);
                  }
                }}
                className="flex flex-col sm:flex-row gap-2 pt-2 border-t border-[#E2E8F0]"
              >
                <input
                  type="text"
                  value={evidenceRequestNote}
                  onChange={(e) => setEvidenceRequestNote(e.target.value)}
                  placeholder="Request geotagged photos, boundary walk GPS track, or nursery voucher..."
                  required
                  minLength={5}
                  className="flex-1 px-3 py-1.5 rounded-md border border-[#CBD5E1] text-xs"
                />
                <button
                  type="submit"
                  disabled={submittingAction}
                  className="px-3.5 py-1.5 rounded-md border border-[#0F766E] text-[#0F766E] hover:bg-[#F0FDFA] text-xs font-medium cursor-pointer disabled:opacity-50"
                >
                  Request Additional Evidence
                </button>
              </form>
            )}
          </section>

          {/* Post-Disturbance Canopy Recovery & Survival Estimate */}
          {detail.disturbance_recovery && (
            <section className="bg-white border border-[#E2E8F0] rounded-lg p-5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <h3 className="text-sm font-semibold text-[#0F172A]">
                    Cyclone Disturbance &amp; Canopy Survival Estimate
                  </h3>
                  <DataOriginTag kind="Inferred" />
                </div>
                <span className="text-xs font-semibold text-[#0F766E] tabular-nums">
                  {detail.disturbance_recovery.survival_pct_low}%–
                  {detail.disturbance_recovery.survival_pct_high}% post-storm retention
                </span>
              </div>
              <p className="text-xs text-[#64748B]">
                Simulated regional storm impact context ({detail.disturbance_recovery.evaluated_event}):
              </p>
              <div className="grid grid-cols-3 gap-3 text-xs">
                <div className="p-2.5 rounded-md bg-[#F8FAFC] border border-[#E2E8F0]">
                  <span className="text-[#64748B] block">Pre-Storm NDVI</span>
                  <span className="font-semibold text-[#0F172A] tabular-nums mt-0.5 block">
                    {detail.disturbance_recovery.pre_storm_ndvi.toFixed(2)}
                  </span>
                </div>
                <div className="p-2.5 rounded-md bg-[#F8FAFC] border border-[#E2E8F0]">
                  <span className="text-[#64748B] block">Immediate Drop</span>
                  <span className="font-semibold text-[#0F172A] tabular-nums mt-0.5 block">
                    {detail.disturbance_recovery.immediate_drop > 0 ? "+" : ""}
                    {detail.disturbance_recovery.immediate_drop.toFixed(2)}
                  </span>
                </div>
                <div className="p-2.5 rounded-md bg-[#F8FAFC] border border-[#E2E8F0]">
                  <span className="text-[#64748B] block">Recovery Slope</span>
                  <span className="font-semibold text-[#0F172A] tabular-nums mt-0.5 block">
                    {detail.disturbance_recovery.recovery_slope_per_year > 0 ? "+" : ""}
                    {detail.disturbance_recovery.recovery_slope_per_year.toFixed(2)} / yr
                  </span>
                </div>
              </div>
            </section>
          )}

          {/* Community Checklist for NOT YET VERIFIABLE claims */}
          {detail.verdict === "NOT YET VERIFIABLE" && (
            <section className="bg-[#FFFBEB] border border-[#FDE68A] rounded-lg p-5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-[#92400E]">
                  What Would Make This Verifiable? ({detail.community_name ?? detail.proponent})
                </h3>
                {canSubmitEvidence && (
                  <button
                    type="button"
                    onClick={() => setShowEvidenceForm((v) => !v)}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-[#0F766E] hover:bg-[#115E59] text-white text-xs font-medium cursor-pointer"
                  >
                    <Camera className="w-3.5 h-3.5" />
                    <span>Submit Village Evidence</span>
                  </button>
                )}
              </div>
              <ul className="space-y-1.5 text-xs text-[#92400E] list-disc pl-4 leading-relaxed">
                {suff.temporal_coverage < 0.6 && (
                  <li>
                    Wait until plot reaches 14+ months post-planting so young mangrove canopies
                    emerge above tidal background noise.
                  </li>
                )}
                {suff.cloud_free_observation_ratio < 0.6 && (
                  <li>
                    Capture at least 6 cloud-free seasonal Sentinel-2 passes (current cloud cover
                    exceeds the 55% observability threshold).
                  </li>
                )}
                {suff.spatial_boundary_clarity < 0.6 && (
                  <li>
                    Plot is below the 0.4 ha 10m-pixel threshold — supplement with geotagged ground
                    photos or a field boundary walk.
                  </li>
                )}
                {suff.control_twin_match_quality < 0.6 && (
                  <li>
                    Collect additional quarterly observations (&ge;16 valid epochs) to stabilize
                    control-twin trend comparison.
                  </li>
                )}
              </ul>
            </section>
          )}

          {/* Village Field Evidence Log & Uploaded Images */}
          {(canSubmitEvidence ||
            (detail.workflow_state?.community_photo_count ?? 0) > 0 ||
            (detail.evidence_uploads?.length ?? 0) > 0) && (
            <section className="bg-white border border-[#E2E8F0] rounded-lg p-5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-[#0F172A]">
                    Village Field Evidence &amp; Submitted Photographs
                  </h3>
                  <p className="text-xs text-[#64748B] mt-0.5">
                    Geotagged community photos &amp; notebook survival updates signed to SHA-256 ledger.
                  </p>
                </div>
                {canSubmitEvidence && (
                  <button
                    type="button"
                    onClick={() => setShowEvidenceForm((v) => !v)}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-[#0F766E] text-[#0F766E] hover:bg-[#F0FDFA] text-xs font-medium cursor-pointer"
                  >
                    <Camera className="w-3.5 h-3.5" />
                    <span>{showEvidenceForm ? "Close Form" : "Submit Village Evidence"}</span>
                  </button>
                )}
              </div>

              {(detail.evidence_uploads?.length ?? 0) > 0 && (
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  {detail.evidence_uploads?.map((up) => (
                    <AuthorizedEvidencePreview key={up.id} item={up} />
                  ))}
                </div>
              )}

              {(detail.workflow_state?.community_photo_count ?? 0) > 0 && (
                <div className="p-3 rounded-md bg-[#F8FAFC] border border-[#E2E8F0] text-xs space-y-1">
                  <p className="font-medium text-[#0F172A]">
                    Latest Submission: {detail.workflow_state?.community_photo_count} geotagged photos
                    {detail.workflow_state?.community_submitted_by
                      ? ` by ${detail.workflow_state.community_submitted_by}`
                      : ""}
                  </p>
                  {detail.workflow_state?.community_survival_notes && (
                    <p className="text-[#475569]">{detail.workflow_state.community_survival_notes}</p>
                  )}
                </div>
              )}

              {showEvidenceForm && canSubmitEvidence && (
                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (!survivalNotes.trim()) return;
                    try {
                      setSubmittingAction(true);
                      if (evidenceFiles.length > 0) {
                        await uploadEvidencePhotos(detail.claim_id, evidenceFiles, survivalNotes.trim());
                      }
                      const res = await submitCommunityEvidence(detail.claim_id, {
                        photo_count: Math.max(photoCount, evidenceFiles.length || 1),
                        sapling_count: saplingInput ? Number(saplingInput) : undefined,
                        survival_notes: survivalNotes.trim(),
                      });
                      setDetail((current) => current?.claim_id === res.claim_detail.claim_id
                      ? { ...res.claim_detail, satellite_fetch_status: current.satellite_fetch_status }
                      : current);
                      setShowEvidenceForm(false);
                      setSurvivalNotes("");
                      setSaplingInput("");
                      setEvidenceFiles([]);
                      setActionToast({
                        message: `Village evidence recorded on Block #${res.ledger_block.block_index}`,
                        hash: res.ledger_block.block_hash,
                      });
                      onLedgerUpdated();
                    } finally {
                      setSubmittingAction(false);
                    }
                  }}
                  className="p-3.5 rounded-md bg-[#F8FAFC] border border-[#E2E8F0] space-y-3"
                >
                  <div>
                    <label className="block text-[11px] font-medium text-[#475569] mb-1">
                      Attach Plantation Photographs (JPEG, PNG, WebP)
                    </label>
                    <input
                      type="file"
                      accept="image/jpeg,image/png,image/webp"
                      multiple
                      onChange={(e) => {
                        const list = Array.from(e.target.files ?? []);
                        setEvidenceFiles(list);
                        if (list.length > 0) setPhotoCount(list.length);
                      }}
                      className="block w-full text-xs text-[#475569] file:mr-3 file:py-1 file:px-2.5 file:rounded file:border file:border-[#CBD5E1] file:bg-white file:text-xs"
                    />
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="block text-[11px] font-medium text-[#475569] mb-1">
                        Geotagged Photo Count
                      </label>
                      <input
                        type="number"
                        min={1}
                        max={500}
                        value={photoCount}
                        onChange={(e) => setPhotoCount(Number(e.target.value))}
                        className="w-full px-2.5 py-1.5 rounded border border-[#CBD5E1] bg-white text-xs tabular-nums"
                        required
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-medium text-[#475569] mb-1">
                        Updated Notebook Sapling Count (optional)
                      </label>
                      <input
                        type="number"
                        min={0}
                        value={saplingInput}
                        onChange={(e) => setSaplingInput(e.target.value)}
                        placeholder="e.g. 14500"
                        className="w-full px-2.5 py-1.5 rounded border border-[#CBD5E1] bg-white text-xs tabular-nums"
                      />
                    </div>
                  </div>
                  <div>
                    <label className="block text-[11px] font-medium text-[#475569] mb-1">
                      Survival &amp; Field Notes
                    </label>
                    <input
                      type="text"
                      value={survivalNotes}
                      onChange={(e) => setSurvivalNotes(e.target.value)}
                      placeholder="e.g. 8 geotagged canal-bank photos; ~78% sapling survival observed."
                      className="w-full px-2.5 py-1.5 rounded border border-[#CBD5E1] bg-white text-xs"
                      required
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={submittingAction}
                    className="px-3.5 py-1.5 rounded-md bg-[#0F766E] hover:bg-[#115E59] text-white text-xs font-medium cursor-pointer disabled:opacity-50"
                  >
                    {submittingAction ? "Signing to Ledger..." : "Record & Sign SHA-256 Block"}
                  </button>
                </form>
              )}
            </section>
          )}

          {/* Three-Source Intake Reconciliation */}
          {detail.source_reconciliation && detail.source_reconciliation.sources.length > 0 && (
            <section className="bg-white border border-[#E2E8F0] rounded-lg p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-[#0F172A]">
                    Three-Source Intake Reconciliation
                  </h3>
                  <p className="text-xs text-[#64748B] mt-0.5">
                    Cross-checking field logbooks, Forest Dept registry files, and developer spreadsheets.
                  </p>
                </div>
                {detail.source_reconciliation.has_any_discrepancy ? (
                  <span className="px-2.5 py-0.5 rounded-full text-xs font-medium bg-[#FFFBEB] border border-[#FDE68A] text-[#92400E]">
                    Discrepancies Flagged
                  </span>
                ) : (
                  <span className="px-2.5 py-0.5 rounded-full text-xs font-medium bg-[#ECFDF5] border border-[#A7F3D0] text-[#065F46]">
                    Sources Aligned
                  </span>
                )}
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="border-b border-[#E2E8F0] text-[#64748B] bg-[#F8FAFC]">
                      <th className="py-2 px-3 font-medium">Source</th>
                      <th className="py-2 px-3 font-medium text-right">Area (ha)</th>
                      <th className="py-2 px-3 font-medium text-right">Sapling Count</th>
                      <th className="py-2 px-3 font-medium text-right">Claimed Planting Date</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E2E8F0]">
                    {detail.source_reconciliation.sources.map((src) => {
                      const d = detail.source_reconciliation!.discrepancies;
                      return (
                        <tr key={src.source_name}>
                          <td className="py-2.5 px-3 font-medium text-[#0F172A]">
                            {src.source_name}
                          </td>
                          <td
                            className={`py-2.5 px-3 text-right tabular-nums ${
                              d.area ? "bg-[#FFFBEB] text-[#92400E] font-semibold" : "text-[#475569]"
                            }`}
                          >
                            {src.area_hectares.toFixed(2)}
                          </td>
                          <td
                            className={`py-2.5 px-3 text-right tabular-nums ${
                              d.sapling_count ? "bg-[#FFF1F2] text-[#9F1239] font-semibold" : "text-[#475569]"
                            }`}
                          >
                            {src.sapling_count.toLocaleString()}
                          </td>
                          <td
                            className={`py-2.5 px-3 text-right tabular-nums ${
                              d.planting_date ? "bg-[#FFFBEB] text-[#92400E] font-semibold" : "text-[#475569]"
                            }`}
                          >
                            {src.claimed_planting_date}
                          </td>
                        </tr>
                      );
                    })}
                    <tr className="bg-[#F0FDFA] font-semibold text-[#0F766E]">
                      <td className="py-2.5 px-3">Recommended Reconciled</td>
                      <td className="py-2.5 px-3 text-right tabular-nums">
                        {detail.source_reconciliation.recommended.area_hectares.toFixed(2)}
                      </td>
                      <td className="py-2.5 px-3 text-right tabular-nums">
                        {detail.source_reconciliation.recommended.sapling_count.toLocaleString()}
                      </td>
                      <td className="py-2.5 px-3 text-right tabular-nums">
                        {detail.source_reconciliation.recommended.claimed_planting_date}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <div className="p-3 rounded-md bg-[#F8FAFC] border border-[#E2E8F0] space-y-1">
                <p className="text-[11px] font-semibold text-[#0F172A] uppercase tracking-wider">
                  Reconciliation Rationale
                </p>
                <ul className="space-y-1 text-xs text-[#475569] list-disc pl-4 leading-relaxed">
                  {detail.source_reconciliation.rationale.map((r, i) => (
                    <li key={i}>{r}</li>
                  ))}
                </ul>
              </div>

              {/* Auditor Sign-Off Status & Action */}
              <div className="pt-2 border-t border-[#E2E8F0] flex flex-wrap items-center justify-between gap-3">
                {detail.workflow_state?.reconciliation_signed_off ? (
                  <div className="inline-flex items-center gap-2 text-xs text-[#065F46] bg-[#ECFDF5] border border-[#A7F3D0] px-3 py-1.5 rounded-md">
                    <ClipboardCheck className="w-3.5 h-3.5" />
                    <span>
                      Signed Off by {detail.workflow_state.reconciliation_signed_off_by}
                    </span>
                  </div>
                ) : (
                  <span className="text-xs text-[#64748B]">
                    Pending Field Auditor reconciliation sign-off
                  </span>
                )}

                {canVerify ? (
                  <button
                    type="button"
                    disabled={submittingAction}
                    onClick={async () => {
                      try {
                        setSubmittingAction(true);
                        const res = await signoffReconciliation(
                          detail.claim_id,
                          "Reconciled area, sapling count, and planting date verified against Forest Dept registry."
                        );
                        setDetail((current) => current?.claim_id === res.claim_detail.claim_id
                      ? { ...res.claim_detail, satellite_fetch_status: current.satellite_fetch_status }
                      : current);
                        setActionToast({
                          message: `Reconciliation signed off on Block #${res.ledger_block.block_index}`,
                          hash: res.ledger_block.block_hash,
                        });
                        onLedgerUpdated();
                      } finally {
                        setSubmittingAction(false);
                      }
                    }}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-[#0F766E] hover:bg-[#115E59] text-white text-xs font-medium cursor-pointer disabled:opacity-50"
                  >
                    <ClipboardCheck className="w-3.5 h-3.5" />
                    <span>Sign Off Reconciled Values</span>
                  </button>
                ) : (
                  <button
                    type="button"
                    disabled
                    title="Restricted to Verifier / Admin role"
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-[#F1F5F9] border border-[#E2E8F0] text-[#94A3B8] text-xs font-medium cursor-not-allowed"
                  >
                    <ClipboardCheck className="w-3.5 h-3.5" />
                    <span>Sign Off Reconciled Values</span>
                  </button>
                )}
              </div>
            </section>
          )}
        </div>

        {/* Side Column */}
        <div className="space-y-6">
          {/* Evidence-Sufficiency Score (0-100) */}
          <section className="bg-white border border-[#E2E8F0] rounded-lg p-5">
            <div className="flex items-baseline justify-between mb-4">
              <div className="flex items-center gap-2">
                <h2 className="text-sm font-semibold text-[#0F172A]">
                  Evidence-Sufficiency
                </h2>
                <DataOriginTag kind="Inferred" />
              </div>
              <span className="text-2xl font-semibold text-[#0F172A] tabular-nums">
                {suffScore100}
                <span className="text-xs font-normal text-[#64748B]"> / 100</span>
              </span>
            </div>

            <div className="space-y-3">
              {sufficiencyFactors.map((factor) => (
                <div key={factor.label}>
                  <div className="flex items-center justify-between text-xs mb-1">
                    <span className="text-[#475569]">{factor.label}</span>
                    <span className="font-medium text-[#0F172A] tabular-nums">
                      {factor.value}%
                    </span>
                  </div>
                  <div className="h-1.5 w-full rounded-full bg-[#F1F5F9] overflow-hidden">
                    <div
                      className={`h-full rounded-full ${
                        suffScore100 >= 55 ? "bg-[#0F766E]" : "bg-[#D97706]"
                      }`}
                      style={{ width: `${factor.value}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          </section>

          {/* Baseline & Overlap Check */}
          <section className="bg-white border border-[#E2E8F0] rounded-lg p-5 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[#0F172A]">
                Baseline &amp; Overlap Check
              </h2>
              <DataOriginTag kind="Observed" />
            </div>
            <div className="p-3 rounded-md bg-[#F8FAFC] border border-[#E2E8F0] flex items-center justify-between">
              <span className="text-xs text-[#475569]">Pre-Restoration GMW Cover</span>
              <span className="text-sm font-semibold text-[#0F172A] tabular-nums">
                {stats.gmw_baseline_overlap_pct.toFixed(1)}%
              </span>
            </div>

            {detail.overlap_ids.length > 0 ? (
              <div className="p-3 rounded-md bg-[#F5F3FF] border border-[#DDD6FE] space-y-2">
                <div className="flex items-center justify-between gap-1.5 text-xs font-semibold text-[#5B21B6]">
                  <span className="inline-flex items-center gap-1.5">
                    <AlertTriangle className="w-3.5 h-3.5" />
                    <span>Overlapping Claim Detected</span>
                  </span>
                  {typeof detail.total_overlap_ha === "number" && detail.total_overlap_ha > 0 && (
                    <span className="tabular-nums font-mono-code text-[11px]">
                      {detail.total_overlap_ha.toFixed(2)} ha
                    </span>
                  )}
                </div>
                <div className="space-y-1.5">
                  {detail.overlap_ids.map((oid) => {
                    const od = detail.overlap_details?.find((d) => d.conflicting_claim_id === oid);
                    return (
                      <div key={oid} className="flex flex-wrap items-center justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => onSelectClaim(oid)}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-white border border-[#DDD6FE] text-xs font-mono-code font-medium text-[#5B21B6] hover:bg-[#EDE9FE] transition-colors cursor-pointer"
                        >
                          <Link2 className="w-3 h-3" />
                          <span>Inspect {oid}</span>
                        </button>
                        {od && (
                          <span className="text-[11px] text-[#5B21B6] tabular-nums">
                            {od.overlap_area_ha.toFixed(2)} ha
                            {typeof od.overlap_pct_of_claim === "number"
                              ? ` (${od.overlap_pct_of_claim.toFixed(1)}%)`
                              : ""}{" "}
                            · {od.conflicting_organization}
                          </span>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            ) : (
              <p className="text-xs text-[#64748B]">
                No spatial boundary intersections with other registered claims.
              </p>
            )}
          </section>

          {/* Indicative Carbon Range — Low / Central / High */}
          <section className="bg-white border border-[#E2E8F0] rounded-lg p-5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <h2 className="text-sm font-semibold text-[#0F172A]">
                  Indicative Carbon Range
                </h2>
                <DataOriginTag kind="Inferred" />
              </div>
              <span className="px-2 py-0.5 rounded text-[10px] font-medium bg-[#F1F5F9] text-[#475569] border border-[#E2E8F0]">
                Not Certified
              </span>
            </div>

            {detail.indicative_carbon.status === "withheld" ||
            detail.indicative_carbon.estimate_tco2e_low === null ? (
              <div className="p-3 rounded-md bg-[#F8FAFC] border border-[#E2E8F0] space-y-1">
                <p className="text-sm font-semibold text-[#0F172A]">Withheld</p>
                <p className="text-xs text-[#475569] leading-relaxed">
                  {detail.indicative_carbon.withheld_reason ??
                    "Carbon estimate withheld until verification criteria are met."}
                </p>
              </div>
            ) : (
              <>
                <div className="grid grid-cols-3 gap-2">
                  <div className="p-2.5 rounded-md bg-[#F8FAFC] border border-[#E2E8F0]">
                    <p className="text-[10px] font-medium text-[#64748B] uppercase">Low</p>
                    <p className="text-sm font-semibold text-[#0F172A] tabular-nums mt-0.5">
                      {detail.indicative_carbon.estimate_tco2e_low.toLocaleString()}
                    </p>
                  </div>
                  <div className="p-2.5 rounded-md bg-[#F0FDFA] border border-[#99F6E4]">
                    <p className="text-[10px] font-medium text-[#0F766E] uppercase">Central</p>
                    <p className="text-sm font-semibold text-[#0F766E] tabular-nums mt-0.5">
                      {(detail.indicative_carbon.estimate_tco2e_mid ?? 0).toLocaleString()}
                    </p>
                  </div>
                  <div className="p-2.5 rounded-md bg-[#F8FAFC] border border-[#E2E8F0]">
                    <p className="text-[10px] font-medium text-[#64748B] uppercase">High</p>
                    <p className="text-sm font-semibold text-[#0F172A] tabular-nums mt-0.5">
                      {(detail.indicative_carbon.estimate_tco2e_high ?? 0).toLocaleString()}
                    </p>
                  </div>
                </div>
                <p className="text-[11px] text-[#64748B]">
                  Allometric biomass + sediment confidence interval in{" "}
                  <span className="font-medium text-[#0F172A]">
                    {detail.indicative_carbon.unit}
                  </span>
                  .
                </p>
              </>
            )}

            {detail.indicative_carbon.status !== "withheld" && (
              <>
                <ul className="space-y-1.5 text-xs text-[#475569] list-disc pl-4 leading-relaxed">
                  {detail.indicative_carbon.assumptions.map((a, i) => (
                    <li key={i}>{a}</li>
                  ))}
                </ul>
                <p className="text-[11px] text-[#64748B] leading-relaxed border-t border-[#E2E8F0] pt-2.5">
                  {detail.indicative_carbon.uncertainty_note}
                </p>
              </>
            )}
          </section>

          {/* Limitations & Scope */}
          <section className="bg-white border border-[#E2E8F0] rounded-lg p-5 space-y-2.5">
            <div className="flex items-center gap-2">
              <ShieldAlert className="w-4 h-4 text-[#64748B]" />
              <h2 className="text-sm font-semibold text-[#0F172A]">
                Limitations &amp; Scope
              </h2>
            </div>
            <ul className="space-y-1.5 text-xs text-[#475569] list-disc pl-4 leading-relaxed">
              <li>
                <span className="font-medium text-[#0F172A]">Tropical cloud cover:</span> Persistent
                monsoon cloudiness can mask seasonal canopy transitions.
              </li>
              <li>
                <span className="font-medium text-[#0F172A]">10m Sentinel-2 resolution:</span> Young
                saplings (&lt;14 months) and narrow strips (&lt;0.4 ha) are subject to mixed-pixel
                tidal water noise.
              </li>
              <li>
                <span className="font-medium text-[#0F172A]">Allometric carbon uncertainty:</span>{" "}
                Optical indices cannot directly measure below-ground soil organic carbon.
              </li>
              <li>
                <span className="font-medium text-[#0F172A]">Audit intelligence only:</span> TideProof
                prioritizes field verification and is not a legal carbon certification.
              </li>
              <li>
                <span className="font-medium text-[#0F172A]">External hash anchoring:</span> A full
                database rebuild by a privileged attacker is only detectable if the head hash was
                previously published/anchored externally.
              </li>
            </ul>
          </section>
        </div>
      </div>
    </div>
  );
}
