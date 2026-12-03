import type { Verdict } from "../types/tideproof";

export const VERDICT_STYLES: Record<
  Verdict,
  { bg: string; border: string; text: string; mapFill: string; mapStroke: string; label: string }
> = {
  CONSISTENT: {
    bg: "bg-[#ECFDF5]",
    border: "border-[#A7F3D0]",
    text: "text-[#065F46]",
    mapFill: "#10B981",
    mapStroke: "#065F46",
    label: "Consistent",
  },
  CONTRADICTED: {
    bg: "bg-[#FFF1F2]",
    border: "border-[#FECDD3]",
    text: "text-[#9F1239]",
    mapFill: "#F43F5E",
    mapStroke: "#9F1239",
    label: "Contradicted",
  },
  "NOT YET VERIFIABLE": {
    bg: "bg-[#FFFBEB]",
    border: "border-[#FDE68A]",
    text: "text-[#92400E]",
    mapFill: "#F59E0B",
    mapStroke: "#92400E",
    label: "Not Yet Verifiable",
  },
  DISPUTED: {
    bg: "bg-[#F5F3FF]",
    border: "border-[#DDD6FE]",
    text: "text-[#5B21B6]",
    mapFill: "#8B5CF6",
    mapStroke: "#5B21B6",
    label: "Disputed",
  },
};

export function VerdictPill({ verdict }: { verdict: Verdict }) {
  const style = VERDICT_STYLES[verdict];
  return (
    <span
      className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium border ${style.bg} ${style.border} ${style.text}`}
    >
      {verdict}
    </span>
  );
}
