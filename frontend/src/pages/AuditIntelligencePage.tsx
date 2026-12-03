import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowRight,
  CalendarPlus,
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  SlidersHorizontal,
} from "lucide-react";
import {
  fetchClaimDetail,
  fetchInspectionsList,
  logFieldInspection,
  prioritizeAudits,
  scheduleInspection,
  updateInspectionSchedule,
} from "../api/client";
import type {
  AuditPrioritizeResponse,
  ClaimDetail,
  InspectionScheduleItem,
  UserRole,
  Verdict,
} from "../types/tideproof";
import { VerdictPill } from "../components/VerdictPill";

interface AuditIntelligencePageProps {
  onOpenVerification: (claimId: string) => void;
  userRole: UserRole;
  onLedgerUpdated: () => void;
}

type QueueFilter = "ALL_PRIORITY" | "DISPUTED" | "NOT YET VERIFIABLE" | "CONTRADICTED";

const QUEUE_FILTERS: Array<{ value: QueueFilter; label: string }> = [
  { value: "ALL_PRIORITY", label: "All Priority Queue" },
  { value: "DISPUTED", label: "Disputed" },
  { value: "NOT YET VERIFIABLE", label: "Not Yet Verifiable" },

  { value: "CONTRADICTED", label: "Contradicted" },
];

export function AuditIntelligencePage({
  onOpenVerification,
  userRole,
  onLedgerUpdated,
}: AuditIntelligencePageProps) {
  const isAuditor = userRole === "field_auditor" || userRole === "admin";
  const [inspectTargetId, setInspectTargetId] = useState<string | null>(null);
  const [inspectSurvival, setInspectSurvival] = useState<number>(74);
  const [inspectNotes, setInspectNotes] = useState<string>("");
  const [inspectBusy, setInspectBusy] = useState<boolean>(false);

  // Scheduling state
  const [scheduleTargetId, setScheduleTargetId] = useState<string | null>(null);
  const [scheduleDate, setScheduleDate] = useState<string>("2026-12-15");
  const [scheduleInspector, setScheduleInspector] = useState<string>("R. Nair");
  const [scheduleNote, setScheduleNote] = useState<string>("");
  const [inspections, setInspections] = useState<InspectionScheduleItem[]>([]);

  const [inspectToast, setInspectToast] = useState<{ message: string; hash: string } | null>(null);
  const [budgetCount, setBudgetCount] = useState<number>(6);
  const [debouncedBudget, setDebouncedBudget] = useState<number>(6);
  const [queueFilter, setQueueFilter] = useState<QueueFilter>("ALL_PRIORITY");
  const [data, setData] = useState<AuditPrioritizeResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [detailCache, setDetailCache] = useState<Record<string, ClaimDetail>>({});

  const loadInspections = useCallback(() => {
    fetchInspectionsList()
      .then((res) => setInspections(res.inspections))
      .catch(() => {
        // Keep queue usable even if inspections list fails
      });
  }, []);

  useEffect(() => {
    loadInspections();
  }, [loadInspections]);

  // 150ms debounce on slider changes
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedBudget(budgetCount);
    }, 150);
    return () => window.clearTimeout(timer);
  }, [budgetCount]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);

    const verdicts: Verdict[] =
      queueFilter === "ALL_PRIORITY"
        ? ["CONTRADICTED", "DISPUTED", "NOT YET VERIFIABLE", "CONSISTENT"]
        : [queueFilter];

    prioritizeAudits(
      {
        budget_count: debouncedBudget,
        filters: { verdicts },
      },
      controller.signal
    )
      .then((res) => {
        setData(res);
        setError(null);
      })
      .catch((err) => {
        if (err instanceof Error && err.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to compute audit queue");
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => controller.abort();
  }, [debouncedBudget, queueFilter]);

  const handleToggleRow = async (claimId: string) => {
    if (expandedId === claimId) {
      setExpandedId(null);
      return;
    }
    setExpandedId(claimId);
    if (!detailCache[claimId]) {
      try {
        const detail = await fetchClaimDetail(claimId);
        setDetailCache((prev) => ({ ...prev, [claimId]: detail }));
      } catch {
        // Keep row expandable even if detail fails
      }
    }
  };

  const disputesPrioritized = useMemo(() => {
    if (!data) return 0;
    return data.ranked_claims.filter((c) => c.verdict === "DISPUTED").length;
  }, [data]);

  const summary = data?.verification_value_summary;
  const maxSlider = Math.max(24, data?.total_eligible_claims ?? 24);

  return (
    <div className="max-w-7xl mx-auto px-6 py-6 space-y-6">
      {/* Audit Budget Simulator */}
      <section className="bg-white border border-[#E2E8F0] rounded-lg p-5 space-y-5">
        <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
          <div>
            <div className="flex items-center gap-2">
              <SlidersHorizontal className="w-4 h-4 text-[#0F766E]" />
              <h1 className="text-base font-semibold text-[#0F172A]">
                Inspection Planner
              </h1>
            </div>
            <p className="text-xs text-[#64748B] mt-0.5">
              Optimize finite field inspection capacity across risk, disputed boundaries, and area at stake.
            </p>
          </div>

          <div className="flex items-center gap-4 min-w-[280px]">
            <label htmlFor="budget-slider" className="text-xs font-medium text-[#475569] whitespace-nowrap">
              Field Inspection Budget:
            </label>
            <input
              id="budget-slider"
              type="range"
              min={1}
              max={maxSlider}
              value={Math.min(budgetCount, maxSlider)}
              onChange={(e) => setBudgetCount(Number(e.target.value))}
              className="w-full accent-[#0F766E] cursor-pointer"
            />
            <span className="px-2.5 py-1 rounded-md bg-[#F0FDFA] border border-[#0F766E]/30 text-xs font-semibold text-[#0F766E] tabular-nums whitespace-nowrap">
              {budgetCount} {budgetCount === 1 ? "site" : "sites"}
            </span>
          </div>
        </div>

        {/* Compact Live KPI Strip */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 pt-4 border-t border-[#E2E8F0]">
          <div className="p-3.5 rounded-md bg-[#F8FAFC] border border-[#E2E8F0]">
            <p className="text-[11px] font-medium text-[#64748B] uppercase tracking-wider">
              Selected Inspections
            </p>
            <p className="text-xl font-semibold text-[#0F172A] tabular-nums mt-1">
              {data?.ranked_claims.length ?? 0}
              <span className="text-xs font-normal text-[#64748B]">
                {" "}
                / {data?.total_eligible_claims ?? 0} eligible
              </span>
            </p>
          </div>
          <div className="p-3.5 rounded-md bg-[#F8FAFC] border border-[#E2E8F0]">
            <p className="text-[11px] font-medium text-[#64748B] uppercase tracking-wider">
              Area Covered
            </p>
            <p className="text-xl font-semibold text-[#0F172A] tabular-nums mt-1">
              {(summary?.selected_area_ha ?? 0).toFixed(1)}{" "}
              <span className="text-xs font-normal text-[#64748B]">ha</span>
            </p>
          </div>
          <div className="p-3.5 rounded-md bg-[#F8FAFC] border border-[#E2E8F0]">
            <p className="text-[11px] font-medium text-[#64748B] uppercase tracking-wider">
              Disputes Prioritized
            </p>
            <p className="text-xl font-semibold text-[#0F172A] tabular-nums mt-1">
              {disputesPrioritized}
              <span className="text-xs font-normal text-[#64748B]">
                {" "}
                ({summary?.high_risk_claims_captured ?? 0} high-risk)
              </span>
            </p>
          </div>
          <div className="p-3.5 rounded-md bg-[#F8FAFC] border border-[#E2E8F0]">
            <p className="text-[11px] font-medium text-[#64748B] uppercase tracking-wider">
              Verification Value Captured
            </p>
            <p className="text-xl font-semibold text-[#0F766E] tabular-nums mt-1">
              {(summary?.area_coverage_pct ?? 0).toFixed(1)}%
            </p>
          </div>
        </div>

        {summary?.summary_note && (
          <p className="text-xs text-[#475569] leading-relaxed">
            {summary.summary_note}
          </p>
        )}
      </section>

      {/* Filter Pills */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2">
          {QUEUE_FILTERS.map((f) => {
            const isActive = queueFilter === f.value;
            return (
              <button
                key={f.value}
                type="button"
                onClick={() => setQueueFilter(f.value)}
                className={`px-3 py-1.5 rounded-full text-xs font-medium border transition-colors cursor-pointer ${
                  isActive
                    ? "bg-[#F0FDFA] border-[#0F766E] text-[#0F766E]"
                    : "bg-white border-[#E2E8F0] text-[#475569] hover:bg-[#F1F5F9]"
                }`}
              >
                {f.label}
              </button>
            );
          })}
        </div>
        {loading && <span className="text-xs text-[#64748B]">Updating queue...</span>}
      </div>

      {error && (
        <div className="p-4 rounded-lg bg-[#FFF1F2] border border-[#FECDD3] text-xs text-[#9F1239]">
          {error}
        </div>
      )}

      {inspectToast && (
        <div className="p-3.5 rounded-lg bg-[#ECFDF5] border border-[#A7F3D0] text-xs text-[#065F46] space-y-0.5">
          <p className="font-semibold">{inspectToast.message}</p>
          <p className="font-mono-code text-[11px] break-all">
            SHA-256 Block Hash: {inspectToast.hash}
          </p>
        </div>
      )}

      {/* Schedule Field Inspection Form */}
      {scheduleTargetId && isAuditor && (
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            if (!scheduleNote.trim()) return;
            try {
              setInspectBusy(true);
              const res = await scheduleInspection(scheduleTargetId, {
                scheduled_date: scheduleDate,
                assigned_inspector: scheduleInspector,
                priority_note: scheduleNote.trim(),
              });
              setDetailCache((prev) => ({ ...prev, [scheduleTargetId]: res.claim_detail }));
              setInspectToast({
                message: `Field inspection scheduled for ${scheduleTargetId} on Block #${res.ledger_block.block_index}`,
                hash: res.ledger_block.block_hash,
              });
              setScheduleTargetId(null);
              setScheduleNote("");
              loadInspections();
              onLedgerUpdated();
            } catch (err) {
              setError(err instanceof Error ? err.message : "Failed to schedule inspection");
            } finally {
              setInspectBusy(false);
            }
          }}
          className="bg-white border border-[#0F766E] rounded-lg p-4 space-y-3"
        >
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[#0F172A]">
              Schedule Field Inspection —{" "}
              <span className="font-mono-code text-[#0F766E]">{scheduleTargetId}</span>
            </h2>
            <button
              type="button"
              onClick={() => setScheduleTargetId(null)}
              className="text-xs text-[#64748B] hover:text-[#0F172A] cursor-pointer"
            >
              Cancel
            </button>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label className="block text-[11px] font-medium text-[#475569] mb-1">
                Scheduled Date
              </label>
              <input
                type="date"
                value={scheduleDate}
                onChange={(e) => setScheduleDate(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded border border-[#CBD5E1] text-xs tabular-nums"
                required
              />
            </div>
            <div>
              <label className="block text-[11px] font-medium text-[#475569] mb-1">
                Assigned Inspector
              </label>
              <input
                type="text"
                value={scheduleInspector}
                onChange={(e) => setScheduleInspector(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded border border-[#CBD5E1] text-xs"
                required
              />
            </div>
            <div>
              <label className="block text-[11px] font-medium text-[#475569] mb-1">
                Inspection Scope / Priority Note
              </label>
              <input
                type="text"
                value={scheduleNote}
                onChange={(e) => setScheduleNote(e.target.value)}
                placeholder="e.g. Verify canal-bank boundary stakes and sapling density"
                className="w-full px-2.5 py-1.5 rounded border border-[#CBD5E1] text-xs"
                required
              />
            </div>
          </div>
          <button
            type="submit"
            disabled={inspectBusy}
            className="px-3.5 py-1.5 rounded-md bg-[#0F766E] hover:bg-[#115E59] text-white text-xs font-medium cursor-pointer disabled:opacity-50"
          >
            {inspectBusy ? "Scheduling..." : "Schedule Inspection & Sign Block"}
          </button>
        </form>
      )}

      {/* Log Completed Field Inspection Form */}
      {inspectTargetId && isAuditor && (
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            if (!inspectNotes.trim()) return;
            try {
              setInspectBusy(true);
              const res = await logFieldInspection(inspectTargetId, {
                inspection_notes: inspectNotes.trim(),
                observed_survival_pct: inspectSurvival,
              });
              setDetailCache((prev) => ({ ...prev, [inspectTargetId]: res.claim_detail }));
              setInspectToast({
                message: `Field inspection logged for ${inspectTargetId} on Block #${res.ledger_block.block_index}`,
                hash: res.ledger_block.block_hash,
              });
              setInspectTargetId(null);
              setInspectNotes("");
              loadInspections();
              onLedgerUpdated();
            } finally {
              setInspectBusy(false);
            }
          }}
          className="bg-white border border-[#0F766E] rounded-lg p-4 space-y-3"
        >
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[#0F172A]">
              Log Field Inspection —{" "}
              <span className="font-mono-code text-[#0F766E]">{inspectTargetId}</span>
            </h2>
            <button
              type="button"
              onClick={() => setInspectTargetId(null)}
              className="text-xs text-[#64748B] hover:text-[#0F172A] cursor-pointer"
            >
              Cancel
            </button>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label className="block text-[11px] font-medium text-[#475569] mb-1">
                Observed Survival (%)
              </label>
              <input
                type="number"
                min={0}
                max={100}
                value={inspectSurvival}
                onChange={(e) => setInspectSurvival(Number(e.target.value))}
                className="w-full px-2.5 py-1.5 rounded border border-[#CBD5E1] text-xs tabular-nums"
                required
              />
            </div>
            <div className="sm:col-span-2">
              <label className="block text-[11px] font-medium text-[#475569] mb-1">
                Ground Inspection Notes
              </label>
              <input
                type="text"
                value={inspectNotes}
                onChange={(e) => setInspectNotes(e.target.value)}
                placeholder="e.g. Verified Rhizophora plots along west creek; boundary markers intact."
                className="w-full px-2.5 py-1.5 rounded border border-[#CBD5E1] text-xs"
                required
              />
            </div>
          </div>
          <button
            type="submit"
            disabled={inspectBusy}
            className="px-3.5 py-1.5 rounded-md bg-[#0F766E] hover:bg-[#115E59] text-white text-xs font-medium cursor-pointer disabled:opacity-50"
          >
            {inspectBusy ? "Signing to Ledger..." : "Save Inspection & Sign SHA-256 Block"}
          </button>
        </form>
      )}

      {/* Ranked Audit Queue Table */}
      <section className="bg-white border border-[#E2E8F0] rounded-lg overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="bg-[#F8FAFC] border-b border-[#E2E8F0] text-[11px] font-medium text-[#64748B] uppercase tracking-wider">
                <th className="py-3 px-4 w-14">Rank</th>
                <th className="py-3 px-4">Claim &amp; Site</th>
                <th className="py-3 px-4">Verdict</th>
                <th className="py-3 px-4 text-right">Area (ha)</th>
                <th className="py-3 px-4 text-right">Sufficiency</th>
                <th className="py-3 px-4 text-right">Priority</th>
                <th className="py-3 px-4">Why Inspect First</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#E2E8F0] text-sm">
              {(data?.ranked_claims ?? []).map((item) => {
                const isExpanded = expandedId === item.claim_id;
                const detail = detailCache[item.claim_id];
                const suffPct = Math.round(item.evidence_sufficiency_score * 100);

                return (
                  <Fragment key={item.claim_id}>
                    <tr
                      onClick={() => handleToggleRow(item.claim_id)}
                      className="hover:bg-[#F8FAFC] transition-colors cursor-pointer"
                    >
                      <td className="py-3.5 px-4 font-semibold text-[#0F172A] tabular-nums">
                        <span className="inline-flex items-center gap-1.5">
                          {isExpanded ? (
                            <ChevronDown className="w-3.5 h-3.5 text-[#64748B]" />
                          ) : (
                            <ChevronRight className="w-3.5 h-3.5 text-[#64748B]" />
                          )}
                          #{item.rank}
                        </span>
                      </td>
                      <td className="py-3.5 px-4">
                        <div className="font-medium text-[#0F172A]">{item.project_name}</div>
                        <div className="text-xs text-[#64748B] font-mono-code mt-0.5">
                          {item.claim_id} · {item.region}
                        </div>
                      </td>
                      <td className="py-3.5 px-4 whitespace-nowrap">
                        <VerdictPill verdict={item.verdict} />
                      </td>
                      <td className="py-3.5 px-4 text-right tabular-nums text-[#0F172A]">
                        {item.claimed_area_ha.toFixed(2)}
                      </td>
                      <td className="py-3.5 px-4 text-right tabular-nums text-[#475569]">
                        {suffPct}%
                      </td>
                      <td className="py-3.5 px-4 text-right tabular-nums font-semibold text-[#0F172A]">
                        {item.priority_score.toFixed(1)}
                      </td>
                      <td className="py-3.5 px-4 text-xs text-[#475569] max-w-md">
                        {item.primary_audit_reason}
                      </td>
                    </tr>

                    {isExpanded && (
                      <tr className="bg-[#F8FAFC]">
                        <td colSpan={7} className="px-6 py-4 border-t border-[#E2E8F0]">
                          <div className="flex flex-col md:flex-row md:items-start md:justify-between gap-4">
                            <div className="space-y-2 max-w-3xl">
                              <p className="text-xs font-semibold text-[#0F172A] uppercase tracking-wider">
                                Community Restoration Evidence Summary
                              </p>
                              {detail ? (
                                <>
                                  <p className="text-xs text-[#475569] leading-relaxed">
                                    <span className="font-medium text-[#0F172A]">
                                      {detail.community_name ?? detail.proponent}
                                    </span>{" "}
                                    ({detail.proponent}) — {detail.verdict_explanation.summary}
                                  </p>
                                  <p className="text-xs text-[#64748B] tabular-nums">
                                    DiD NDVI Effect:{" "}
                                    {detail.statistical_comparison.did_effect_size >= 0 ? "+" : ""}
                                    {detail.statistical_comparison.did_effect_size.toFixed(2)} · GMW
                                    Pre-Restoration Cover:{" "}
                                    {detail.statistical_comparison.gmw_baseline_overlap_pct.toFixed(1)}%
                                  </p>
                                </>
                              ) : (
                                <p className="text-xs text-[#64748B]">
                                  Loading community evidence summary...
                                </p>
                              )}
                            </div>

                            <div className="flex flex-wrap items-center gap-2 shrink-0 self-start">
                              {isAuditor && (
                                <>
                                  <button
                                    type="button"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setScheduleTargetId(item.claim_id);
                                      setInspectTargetId(null);
                                    }}
                                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-md border border-[#CBD5E1] bg-white text-[#0F172A] hover:bg-[#F1F5F9] text-xs font-medium transition-colors cursor-pointer"
                                  >
                                    <CalendarPlus className="w-3.5 h-3.5 text-[#0F766E]" />
                                    <span>Schedule Inspection</span>
                                  </button>
                                  <button
                                    type="button"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setInspectTargetId(item.claim_id);
                                      setScheduleTargetId(null);
                                    }}
                                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-md border border-[#0F766E] text-[#0F766E] hover:bg-[#F0FDFA] text-xs font-medium transition-colors cursor-pointer"
                                  >
                                    <ClipboardCheck className="w-3.5 h-3.5" />
                                    <span>Log Field Inspection</span>
                                  </button>
                                </>
                              )}
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  onOpenVerification(item.claim_id);
                                }}
                                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-md bg-[#0F766E] hover:bg-[#115E59] text-white text-xs font-medium transition-colors cursor-pointer"
                              >
                                <span>Inspect in Claim Verification</span>
                                <ArrowRight className="w-3.5 h-3.5" />
                              </button>
                            </div>
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      {/* Scheduled & Completed Field Inspection Records */}
      <section className="bg-white border border-[#E2E8F0] rounded-lg overflow-hidden">
        <div className="px-5 py-4 border-b border-[#E2E8F0] flex items-center justify-between">
          <div>
            <h2 className="text-sm font-semibold text-[#0F172A]">
              Field Inspection Schedule &amp; Records ({inspections.length})
            </h2>
            <p className="text-xs text-[#64748B] mt-0.5">
              Track scheduled field visits, inspector assignments, and recorded survival outcomes.
            </p>
          </div>
        </div>
        {inspections.length === 0 ? (
          <div className="p-5 text-xs text-[#64748B]">
            No field inspections scheduled yet. Expand any claim above to schedule a site inspection.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="bg-[#F8FAFC] border-b border-[#E2E8F0] text-[#64748B]">
                  <th className="py-2.5 px-4 font-medium">Claim</th>
                  <th className="py-2.5 px-4 font-medium">Date</th>
                  <th className="py-2.5 px-4 font-medium">Inspector</th>
                  <th className="py-2.5 px-4 font-medium">Status</th>
                  <th className="py-2.5 px-4 font-medium">Notes / Survival</th>
                  {isAuditor && <th className="py-2.5 px-4 font-medium text-right">Update</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2E8F0]">
                {inspections.map((insp) => (
                  <tr key={insp.id}>
                    <td className="py-3 px-4">
                      <span className="font-mono-code font-semibold text-[#0F766E]">
                        {insp.claim_code}
                      </span>
                      {insp.project_name && (
                        <div className="text-[11px] text-[#475569]">{insp.project_name}</div>
                      )}
                    </td>
                    <td className="py-3 px-4 tabular-nums">{insp.scheduled_date}</td>
                    <td className="py-3 px-4">{insp.assigned_inspector}</td>
                    <td className="py-3 px-4">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-medium border ${
                          insp.status === "COMPLETED"
                            ? "bg-[#ECFDF5] border-[#A7F3D0] text-[#065F46]"
                            : insp.status === "IN_PROGRESS"
                            ? "bg-[#F0FDFA] border-[#99F6E4] text-[#0F766E]"
                            : insp.status === "CANCELLED"
                            ? "bg-[#FFF1F2] border-[#FECDD3] text-[#9F1239]"
                            : "bg-[#FFFBEB] border-[#FDE68A] text-[#92400E]"
                        }`}
                      >
                        {insp.status}
                      </span>
                    </td>
                    <td className="py-3 px-4 max-w-xs text-[#475569]">
                      <div>{insp.inspection_notes || insp.priority_note}</div>
                      {insp.observed_survival_pct !== null && (
                        <div className="text-[11px] font-semibold text-[#0F766E] tabular-nums mt-0.5">
                          Observed Survival: {insp.observed_survival_pct}%
                        </div>
                      )}
                    </td>
                    {isAuditor && (
                      <td className="py-3 px-4 text-right space-x-1.5 whitespace-nowrap">
                        {insp.status === "SCHEDULED" && (
                          <button
                            type="button"
                            onClick={async () => {
                              await updateInspectionSchedule(insp.claim_code, insp.id, {
                                status: "IN_PROGRESS",
                              });
                              loadInspections();
                              onLedgerUpdated();
                            }}
                            className="px-2 py-1 rounded border border-[#CBD5E1] hover:bg-[#F1F5F9] text-[11px] cursor-pointer"
                          >
                            Start
                          </button>
                        )}
                        {(insp.status === "SCHEDULED" || insp.status === "IN_PROGRESS") && (
                          <button
                            type="button"
                            onClick={async () => {
                              await updateInspectionSchedule(insp.claim_code, insp.id, {
                                status: "COMPLETED",
                                observed_survival_pct: 76,
                                inspection_notes: `Completed scheduled visit: ${insp.priority_note}`,
                              });
                              loadInspections();
                              onLedgerUpdated();
                            }}
                            className="px-2 py-1 rounded bg-[#0F766E] text-white text-[11px] cursor-pointer"
                          >
                            Complete
                          </button>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
