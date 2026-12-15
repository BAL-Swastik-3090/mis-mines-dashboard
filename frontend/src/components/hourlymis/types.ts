/** The /api/hourly-mis response — see backend services/hourly_mis.py. */
export type ShiftCode = "A" | "B" | "C";
export type Mode = "R" | "RW";

export interface HourRow {
  d: string; h: number; s: ShiftCode; kam: string; t: number;
  m: Record<string, number>; cause: string; remark: string | null;
}

export interface DayTotal {
  d: string; total: number; by_category: Record<string, number>; mid: number;
  rain_hours: number; wet_hours: number;
  shift_trips: Record<ShiftCode, number>; kams: Record<ShiftCode, string | null>;
}

export interface KamRow {
  kam: string; shifts: number; shift_mix: Record<ShiftCode, number>;
  hours_on_duty: number; weather_hours: number; rain_hours: number; evaluated_hours: number;
  trips: number; ore_trips: number; trips_per_hour: number;
  index: number; consistency: number; idle_share: number; reason_logged: number;
  score: number; rating: "good" | "ok" | "poor"; rated_shifts: number;
  outcomes: { above: number; at: number; below: number; washed: number };
  small_sample: boolean;
  weeks: ({ index: number; shifts: number; move: "up" | "down" | "flat" | null } | null)[];
}

export interface ShiftRow {
  shift: ShiftCode; trips: number; hours: number; rain_hours: number; weather_hours: number;
  rate: number; idle_hours: number; best_kam: string | null; best_rate: number | null;
}

/** How the controllable / non-controllable split of the LCM value is read. */
export type Basis = "cards" | "matrix";
export type LossKind = "controllable" | "non_controllable" | "weather";

/** Rupee figures are ₹ lakh throughout, as the LCM prints them. */
export interface CauseRow {
  cause: string; kind: LossKind; hours: number; gap: number; trips: number;
  owner: string; desc: string; value: Partial<Record<Basis, number>>;
}

export interface FinShift {
  shift: ShiftCode; trips_lost: number; hours_below: number; hours: number;
  value: number | null; share: number | null;
  split: Partial<Record<Basis, { c: number; n: number }>>;
  top_hours: { d: string; h: number; kam: string; cause: string; gap: number; value: number | null }[];
}

export interface Loss {
  status: string; error: string | null;
  lcm: {
    total: number | null; ore_loss_mt: number | null; rate: number | null;
    rate_source: string | null; rate_period: string | null; rate_stale: boolean | null;
    weather: number | null; weather_head: string | null; cob: number | null;
    bases: Partial<Record<Basis, { label: string; c: number; n: number }>>;
    heads: { label: string; type: string; column: string; value: number }[];
  };
  trips_short: number; hours_below: number; weather_gap: number; other_gap: number;
  per_day: number | null;
  shifts: FinShift[];
  causes: CauseRow[];
}

export interface View {
  benchmark: Record<ShiftCode, number>;
  kpi: {
    total_trips: number; days: number; per_day: number | null; by_category: Record<string, number>;
    mine_rate: number; rain_hours: number; wet_hours: number; hours: number;
    rain_trips_lost: number; wet_avg_rate: number | null; idle_hours: number;
  };
  kams: KamRow[];
  weeks: { from: string; to: string }[];
  shifts: ShiftRow[];
  night_gap_pct: number | null;
  hour_profile: { h: number; avg: number | null; n: number }[];
  insights: { tone: "good" | "warn" | "crit" | "info"; text: string }[];
}

export interface HourlyMisResponse {
  from_date: string; to_date: string;
  data_range: { first: string | null; last: string | null };
  has_data: boolean;
  days: string[];
  categories: { id: number; code: string; label: string; materials: string[]; trips: number }[];
  hours: { h: number; slot: string; label: string; shift: ShiftCode }[];
  shift_windows: Record<ShiftCode, string>;
  hour_rows: HourRow[];
  day_totals: DayTotal[];
  /** Trips lost and the LCM's loss, the same in both weather views. */
  loss: Loss;
  method: {
    min_rated_hours: number; above: number; below: number; low_fraction: number;
    best_min_hours: number; week_days: number; trend_eps: number;
    causes: { key: string; owner: string; desc: string; weather: string | null; kind: LossKind }[];
  };
  views: Record<Mode, View>;
}
