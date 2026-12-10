/** Shapes returned by GET /api/six-sigma — see backend services/six_sigma.py. */

export interface Kpi {
  key: string; label: string; uom: string;
  plan: number | null; actual: number | null;
  attainment: number | null; dpmo: number | null; sigma: number | null; capped: boolean;
}

export interface DailyPoint { date: string; plan: number; actual: number; attainment: number }

/** Method constants the server computed with — shown, never re-typed, by the page. */
export interface SixSigmaConfig {
  plan_pct: number; sigma_shift: number; sigma_cap: number; min_cause_events: number; min_uchart_hours: number;
  d2: number; e2: number; d4: number;
  severity_bands: [number | null, number][]; occurrence_bands: [number, number][]; days_per_month: number;
  detect: Record<string, number>; detect_default: number;
  hist_edges: number[]; long_repair_hrs: number; min_plant_days: number;
  goal_history_months: number; goal_month_coverage: number; goal_gap_close: number; goal_loss_cut: number;
  goal_months_ahead: number; goal_sustain_months: number;
}

/** One complete-or-partial calendar month of ore attainment, for the goal. */
export interface GoalMonth {
  month: string; plan: number; actual: number; days: number; month_days: number; attainment: number; complete: boolean;
}

/** The proposed SMART goal, derived on the server from the portal's own history. */
export interface Goal {
  baseline_pct: number; target_pct: number; target_sigma: number; target_capped: boolean;
  basis: "best_month" | "gap_close"; best_month: GoalMonth | null; gap_close_pct: number;
  loss: { from_lakh: number; to_lakh: number; days: number } | null;
  deadline: string; sustain_months: number; months_considered: number; months_below_plan: number;
  median_month_pct: number | null; history: GoalMonth[];
}

export interface Copq {
  total_lakh: number; ore_loss_lakh: number; cob_loss_lakh: number;
  controllable_lakh: number; controllable_pct: number | null;
  ore_lost_mt: number; ore_loss_hours: number; loss_heads: number;
  /** The LCM's own plan and actual; its actual adds an estimate for days SAP has not posted. */
  lcm_ore_plan: number | null; lcm_ore_actual: number | null; ore_sap: number | null;
  ore_estimated: number | null; ore_est_days: number | null; ore_factor: number | null;
  rate: number; rate_source: string | null;
  shift_log_days: number | null; days: number | null;
  kam: { name: string; owner: string | null; controllable: number; non_controllable: number }[];
  /** The equipment excavation plan the LCM used: the month the period starts in. */
  plan: { status: "entered" | "carried" | "none" | "unavailable" | null; month: string | null;
          spans_months: boolean | null; carried_from: string | null };
  /** False when the LCM could not split the ore loss by loss head at all. */
  attributed: boolean;
}

export interface LossHead {
  label: string; column: string | null; controllable: boolean; lakh: number; ore_mt: number; ore_hours: number;
  /** From minehub.lcm_loss_head_setting, as in force on the last day of the period. */
  owner: string | null; function: string | null; action: string | null;
}

export interface Ctq {
  driver: string; measure: string; target: string | null; actual: number | string | null;
  actual_text: string | null; unit: string; status: "on target" | "off target" | "no target" | "no actual";
  source: string;
}

export interface SopKpi {
  pillar: string; name: string | null; definition: string | null; target: string | null;
  upper: number | null; lower: number | null; actual: string | null; actual_value: number | null;
  as_of: string | null; kam: string | null; status: string;
}

export interface Targets {
  ctq: Ctq[]; sop: SopKpi[];
  mines_kpi: { name: string; department: string; uom: string; frequency: string; target: number }[];
  grade_plan: { grade: string; tonnage: number; cr2o3_plan: number | null; cr2o3_min: number | null; crfe_plan: number | null }[];
  cob_plan: { feed_qty_plan: number; feed_cr2o3_plan: number | null; conc_cr2o3_plan: number | null } | null;
  bd_time_target: number | null;
}

export interface Context {
  roles: { code: string; title: string; owner: string | null; parent: string | null }[];
  sipoc: { suppliers: string[]; inputs: string[]; process: string[]; outputs: string[]; customers: string[] };
  rain: { total_mm: number; days_with_rain: number; days: number;
          corr_with_attainment: { rho: number; p: number; n: number } | null; daily: { date: string; mm: number }[] };
  safety: { n: number; by_status: Record<string, number>; by_priority: Record<string, number> } | null;
}

export interface Tipper {
  name: string; make: string; eng_hr: number | null; bd_hr: number | null; bd_count: number | null;
  avail_pct: number | null; util_pct: number | null; mttr: number | null; mtbf: number | null;
  trips: number | null; active_days: number | null; trips_per_day: number | null; trips_per_eng_hr: number | null;
}

export interface Tippers {
  makes: string[]; machines: Tipper[];
  tests: { metric: string; a: string; b: string; a_mean: number; a_sd: number; a_n: number;
           b_mean: number; b_sd: number; b_n: number; t: number; p: number; mw_p: number; levene_p: number }[];
  regression: { x: string; y: string; slope: number; intercept: number; r2: number; p: number; n: number;
                points: [number, number, string][] } | null;
  correlation: { labels: string[]; m: number[][]; n: number } | null;
  fleet: { mttr: number | null; mtbf: number | null; eng_hr: number | null; bd_hr: number | null; trips: number | null };
}

export interface Simulator {
  plan: number; actual: number; rate: number; target_pct: number;
  heads: { label: string; mt: number }[];
}

export interface OeeBlock {
  fleet: { availability: number; performance: number; quality: number; oee: number; deviation_pct: number; bd_time_pct: number | null };
  machines: { machine: string; hired: boolean; availability: number; performance: number; oee: number }[];
}

export interface Msa {
  name: string; n: number; bias?: number; sd?: number; loa?: [number, number];
  t?: number; p?: number; wilcoxon_p?: number | null; r?: number | null;
  points: [number, number][];
}

export interface Signal { i: number; rule: string }

export interface PlantCr {
  plant: string | null; plant_key: string | null; plants: { key: string; label: string; days: number }[];
  n: number; dates: string[]; x: number[];
  mr?: number[]; yield_t?: number[];
  xbar?: number; mrbar?: number; ucl?: number; lcl?: number; mrucl?: number;
  sigma_within?: number; sigma_overall?: number; weighted_avg?: number; shapiro_p?: number;
  signals_i?: Signal[]; signals_mr?: Signal[];
}

export interface BdWindow {
  from: string | null; to: string | null; extent_from: string | null; extent_to: string | null;
  clamped: boolean; no_overlap: boolean; empty: boolean;
  /** Which source each part of the period came from: the Why-Why register
   *  (with its RCA) or, where the register has no entries yet, SAP IW29. */
  sources?: { source: "register" | "sap"; from: string; to: string; n: number }[];
  /** The register could not be read by this login, so the whole period is from SAP. */
  register_unreadable?: boolean;
}

export interface Breakdowns {
  window: BdWindow;
  n: number;
  hours?: number; cost?: number; from?: string; to?: string; days?: number;
  desc?: {
    n: number; mean: number; median: number; sd: number; min: number; max: number;
    q1: number; q3: number; skew: number; kurtosis: number; geo_mean: number;
    ln_mu: number; ln_sd: number; shapiro_p: number; shapiro_ln_p: number; ad: number; ad_ln: number;
  };
  completeness?: { field: string; pct: number }[];
  families?: { name: string; n: number; hours: number }[];
  causes?: { name: string; n: number; hours: number; cost: number }[];
  shift?: { labels: string[]; observed: number[]; expected?: number; chi?: number; p?: number; df?: number };
  xtab?: { rows: string[]; cols: string[]; table: number[][]; chi?: number; p?: number; dof?: number; min_expected?: number;
           excluded: { name: string; n: number }[] };
  hist?: { bins: number[]; counts: number[]; le5_pct: number; over50_n: number; over50_share: number };
  weibull?: { beta: number; eta: number; mttr: number; points: [number, number][] };
  kw?: { box: Record<string, number[]>; n: Record<string, number>; H?: number; p?: number; excluded: { name: string; n: number }[] };
  fmea?: { mode: string; n: number; hours: number; S: number; O: number; D: number; rpn: number; cause: string;
           sub_cause: string | null; action: string | null; action_n: number }[];
  cchart?: { days: string[]; c: number[]; cbar: number; ucl: number; lcl: number; signals: Signal[] };
  run?: { hours: number[]; median: number; runs: number; expected: number };
  uchart?: {
    rows: { machine: string; n: number; hours: number; u: number; ucl: number; lcl: number; mtbf: number | null }[];
    ubar: number | null; signals: string[];
  };
}

export interface SixSigmaResponse {
  from_date: string; to_date: string;
  /** Method definitions only — every business target is in `targets`. */
  config: SixSigmaConfig;
  mines_plant: { code: string; name: string } | null;
  kpis: Kpi[]; daily: DailyPoint[];
  copq: Copq | null; loss_heads: LossHead[]; simulator: Simulator | null;
  oee: OeeBlock | null; msa: Msa[]; plant_cr: PlantCr | null; breakdowns: Breakdowns | null;
  targets: Targets | null; context: Context | null; tippers: Tippers | null;
  goal: Goal | null;
  errors: string[];
}
