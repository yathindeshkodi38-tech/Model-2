export type Verdict =
  | "CONSISTENT"
  | "CONTRADICTED"

  | "NOT YET VERIFIABLE"
  | "DISPUTED";

export interface GeoJsonPolygon {
  type: "Polygon" | "MultiPolygon";
  coordinates: number[][][] | number[][][][];
}

export type UserRole = "community_lead" | "field_auditor" | "carbon_buyer" | "admin";
export type LoginPortal = "community" | "verifier_admin";

export type OfficialDecisionType =
  | "APPROVED_CONSISTENT"
  | "REJECTED_CONTRADICTED"
  | "NEEDS_ADDITIONAL_EVIDENCE"
  | "ESCALATED_DISPUTED";

export interface VerificationDecisionEntry {
  id: number;
  claim_code: string;
  author_username: string;
  author_display_name: string;
  author_role: UserRole;
  entry_kind: "NOTE" | "DECISION";
  official_decision: OfficialDecisionType | null;
  note: string;
  created_at: string;
}

export interface EvidenceRequestItem {
  id: number;
  claim_code: string;
  project_name?: string;
  requested_by_username: string;
  requested_by_display_name: string;
  requested_by_role: string;
  request_note: string;
  status: "OPEN" | "SUBMITTED" | "RESOLVED";
  created_at: string;
  resolved_at: string | null;
  resolved_by: string | null;
}

export interface InspectionScheduleItem {
  id: number;
  claim_code: string;
  project_name?: string;
  region?: string;
  scheduled_date: string;
  assigned_inspector: string;
  priority_note: string;
  status: "SCHEDULED" | "IN_PROGRESS" | "COMPLETED" | "CANCELLED";
  created_by: string;
  created_at: string;
  completed_at: string | null;
  observed_survival_pct: number | null;
  inspection_notes: string | null;
}

export interface EvidenceUploadItem {
  id: number;
  claim_code: string;
  project_name?: string;
  original_filename: string;
  content_type: string;
  file_size_bytes: number;
  sha256_hash: string;
  caption: string;
  uploaded_by_username: string;
  uploaded_by_display_name: string;
  uploaded_by_org: string;
  uploaded_at: string;
  file_url: string;
}

export interface SatelliteProvenance {
  data_origin: string;
  is_synthetic_time_series: boolean;
  has_real_stac_scene_metadata: boolean;
  actual_satellite_observations?: {
    available: boolean;
    source: string | null;
    scene_id: string | null;
    acquisition_date: string | null;
    cloud_cover_pct: number | null;
    scenes_count?: number;
    utm_epsg?: number;
    aoi_pixels?: number;
  };
  synthetic_demonstration_observations?: {
    present: boolean;
    epoch_count: number;
    window_start: string | null;
    window_end: string | null;
    mean_valid_pixel_ratio: number | null;
  };
  historical_gmw_baseline?: {
    source: string;
    baseline_year: number;
    pre_restoration_cover_pct: number;
  };
  derived_vegetation_indices?: {
    indices: string[];
    earliest_ndvi: number | null;
    latest_ndvi: number | null;
    earliest_mndwi: number | null;
    latest_mndwi: number | null;
  };
  observation_count: number;
  cloud_cover_pct: number;
  observation_window_start: string | null;
  observation_window_end: string | null;
  gmw_baseline_source: string;
  derived_indices: string[];
  provenance_note: string;
}

export interface OverlapDetail {
  conflicting_claim_id: string;
  conflicting_organization: string;
  overlap_area_ha: number;
  overlap_pct_of_claim?: number;
}

export interface ClaimSummary {
  claim_id: string;
  project_name: string;
  proponent: string;
  community_name?: string;
  region: string;
  claimed_area_ha: number;
  planting_year: number;
  claimed_planting_date?: string;
  verdict: Verdict;
  automated_recommendation?: Verdict;
  official_human_decision?: VerificationDecisionEntry | null;
  evidence_sufficiency_score: number;
  overlap_ids: string[];
  total_overlap_ha?: number;
  overlap_details?: OverlapDetail[];
  priority_score: number;
  centroid: [number, number];
  geometry: GeoJsonPolygon;
  is_user_submitted?: boolean;
  submitted_by_username?: string | null;
}

export interface ClaimsListResponse {
  total: number;
  claims: ClaimSummary[];
}

export interface TimeSeriesPoint {
  date: string;
  date_ym?: string;
  scene_id?: string | null;
  claim_ndvi: number;
  control_ndvi_mean: number | null;
  control_ndvi_iqr: [number, number] | null;
  claim_mndwi: number;
  control_mndwi_mean: number | null;
  valid_pixel_ratio: number;
  aoi_pixels?: number | null;
  clear_pixels?: number | null;
}

export interface StatisticalComparison {
  matched_control_count: number;
  pre_planting_ndvi_delta: number;
  post_planting_ndvi_delta: number;
  ndvi_slope_per_year: number;
  control_slope_per_year: number;
  did_effect_size: number;
  delta_claim?: number;
  delta_controls_mean?: number;
  delta_controls_std?: number;
  z_score?: number;
  percentile_rank?: number;
  p_value: number;
  gmw_baseline_overlap_pct: number;
}

export interface SufficiencyBreakdown {
  temporal_coverage: number;
  cloud_free_observation_ratio: number;
  control_twin_match_quality: number;
  spatial_boundary_clarity: number;
  score_0_100?: number;
  explanations?: string[];
}

export interface VerdictExplanation {
  summary: string;
  key_signals: string[];
  caveats: string[];
  evidence_supports?: string[];
  evidence_cannot_establish?: string[];
}

export interface IndicativeCarbon {
  status?: "indicative" | "withheld";
  withheld_reason?: string | null;
  estimate_tco2e_low: number | null;
  estimate_tco2e_mid: number | null;
  estimate_tco2e_high: number | null;
  unit: string;
  assumptions: string[];
  uncertainty_note: string;
}

export interface StormEvent {
  event_id: string;
  label: string;
  quarter: string;
  post_quarter: string;
  recovery_quarter: string;
  context: string;
}

export interface DisturbanceRecovery {
  events: StormEvent[];
  evaluated_event: string;
  pre_storm_ndvi: number;
  post_storm_ndvi: number;
  immediate_drop: number;
  recovery_slope_per_year: number;
  survival_pct_low: number;
  survival_pct_high: number;
  data_origin: string;
}

export interface StacMetadata {
  data_origin: string;
  stac_collection: string;
  scene_id: string;
  acquisition_date: string;
  scene_cloud_cover_pct: number;
  gmw_citation: string;
}

export interface SourceRecord {
  source_name: string;
  area_hectares: number;
  sapling_count: number;
  claimed_planting_date: string;
  notes: string;
}

export interface SourceReconciliation {
  sources: SourceRecord[];
  discrepancies: {
    area: boolean;
    sapling_count: boolean;
    planting_date: boolean;
  };
  has_any_discrepancy: boolean;
  recommended: {
    area_hectares: number;
    sapling_count: number;
    claimed_planting_date: string;
  };
  rationale: string[];
}

export interface ClaimWorkflowState {
  claim_code: string;
  community_photo_count: number;
  community_survival_notes: string | null;
  community_submitted_by: string | null;
  community_submitted_at: string | null;
  reconciliation_signed_off: number;
  reconciliation_signed_off_by: string | null;
  reconciliation_signed_off_at: string | null;
  reconciliation_signoff_note: string | null;
  last_inspection_by: string | null;
  last_inspection_at: string | null;
  last_inspection_notes: string | null;
  last_inspection_survival_pct: number | null;
}

export interface AuthUser {
  id: number;
  username: string;
  email?: string | null;
  display_name: string;
  organization: string;
  authorized_organizations?: string[];
  role: UserRole;
  is_active?: boolean;
  created_at?: string | null;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
  user: AuthUser;
}

export interface ForgotPasswordResponse {
  status: string;
  message: string;
  expires_in_minutes: number;
  local_recovery_token?: string;
}

export interface WriteActionResponse {
  status: string;
  claim_id: string;
  ledger_block: {
    block_index: number;
    claim_id: string;
    timestamp: string;
    editor_role: string;
    action: string;
    block_hash: string;
    previous_hash: string;
  };
  claim_detail: ClaimDetail;
}

export interface ClaimDetail extends ClaimSummary {
  satellite_fetch_status?: "queued" | "fetching" | "retrying" | "ready" | "no_imagery" | "invalid_plot";
  community_name?: string;
  claimed_planting_date?: string;
  community_notes?: string;
  species?: string | null;
  planting_method?: string | null;
  created_at?: string | null;
  evidence_sufficiency_score_100?: number;
  primary_audit_reason?: string;
  time_series: TimeSeriesPoint[];
  statistical_comparison: StatisticalComparison;
  sufficiency_breakdown: SufficiencyBreakdown;
  verdict_explanation: VerdictExplanation;
  indicative_carbon: IndicativeCarbon;
  source_reconciliation?: SourceReconciliation;
  disturbance_recovery?: DisturbanceRecovery | null;
  data_origin?: string;
  stac_metadata?: StacMetadata | null;
  satellite_provenance?: SatelliteProvenance;
  evidence_requests?: EvidenceRequestItem[];
  verification_decisions?: VerificationDecisionEntry[];
  inspection_schedules?: InspectionScheduleItem[];
  evidence_uploads?: EvidenceUploadItem[];
  workflow_state?: ClaimWorkflowState;
}

export interface CommunityDashboardResponse {
  claims: ClaimDetail[];
  evidence_requests: EvidenceRequestItem[];
  uploads: EvidenceUploadItem[];
  submissions_history: Array<{
    block_index: number;
    claim_id: string;
    timestamp: string;
    editor_role: string;
    action: string;
    block_hash: string;
  }>;
}

export interface AppConfigItem {
  key: string;
  value: string;
  description: string;
  updated_by: string | null;
  updated_at: string;
}

export interface AdminAuditRecordsResponse {
  ledger_valid: boolean;
  total_blocks: number;
  recent_blocks: LedgerBlock[];
  verification_decisions: VerificationDecisionEntry[];
  evidence_requests: EvidenceRequestItem[];
  inspection_schedules: InspectionScheduleItem[];
}

export interface LedgerBlock {
  block_index: number;
  claim_id: string;
  timestamp: string;
  editor_role: string;
  action: string;
  payload: Record<string, unknown>;
  previous_hash: string;
  block_hash: string;
  expected_hash: string;
  is_valid: boolean;
  is_tampered_origin: boolean;
}

export interface LedgerResponse {
  valid: boolean;
  chain_valid?: boolean;
  anchor_status?: "matched" | "mismatch" | "unanchored";
  anchored_hash?: string | null;
  total_blocks: number;
  broken_block_indices: number[];
  tampered_block_indices: number[];
  latest_block_hash: string;
  blocks: LedgerBlock[];
}

export interface ValidationDetector {
  name: string;
  cases_tested: number;
  detection_rate_pct: number;
  summary: string;
}

export interface MisclassifiedCase {
  test_id: string;
  expected: Verdict;
  predicted: Verdict;
  reason: string;
}

export interface ValidationResponse {
  total_cases: number;
  tamper_tests: number;
  metrics: {
    precision: number;
    precision_ci_95?: [number, number];
    recall: number;
    recall_ci_95?: [number, number];
    f1?: number;
    f1_ci_95?: [number, number];
    false_positive_rate: number;
    overall_accuracy_pct: number;
    tamper_detection_rate_pct: number;
    overlap_detection_rate_pct: number;
  };
  verdict_labels: Verdict[];
  confusion_matrix: Record<Verdict, Record<Verdict, number>>;
  misclassified_cases?: MisclassifiedCase[];
  known_failure_modes?: string[];
  detectors: ValidationDetector[];
}

export interface GmwFeature {
  type: "Feature";
  properties: {
    gmw_id: string;
    baseline_year: number;
    area_ha: number;
  };
  geometry: GeoJsonPolygon;
}

export interface GmwFeatureCollection {
  type: "FeatureCollection";
  metadata: {
    source: string;
    baseline_year: number;
    crs: string;
  };
  features: GmwFeature[];
}

export interface AuditFilters {
  verdicts?: Verdict[];
  regions?: string[];
  min_area_ha?: number;
  include_overlaps_only?: boolean;
}

export interface AuditPrioritizeRequest {
  budget_count: number;
  filters?: AuditFilters;
}

export interface RankedAuditClaim {
  rank: number;
  claim_id: string;
  project_name: string;
  region: string;
  verdict: Verdict;
  priority_score: number;
  evidence_sufficiency_score: number;
  claimed_area_ha: number;
  overlap_ids: string[];
  primary_audit_reason: string;
}

export interface VerificationValueSummary {
  total_eligible_area_ha: number;
  selected_area_ha: number;
  area_coverage_pct: number;
  high_risk_claims_captured: number;
  estimated_at_risk_tco2e_mid: number;
  summary_note: string;
}

export interface AuditPrioritizeResponse {
  budget_count: number;
  total_eligible_claims: number;
  ranked_claims: RankedAuditClaim[];
  verification_value_summary: VerificationValueSummary;
}
