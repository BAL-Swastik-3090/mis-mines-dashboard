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

export interface CauseRow {
  cause: string; hours: number; gap: number; weather: boolean;
  owner: string; desc: string; value: number | null;
}

export interface FinShift {
  shift: ShiftCode; trips_lost: number; hours_below: number; hours: number;
  value: number | null; value_per_hour: number | null;
  top_hours: { d: string; h: number; kam: string; cause: string; gap: number }[];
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
  causes: CauseRow[];
  controllable_gap: number; rain_gap: number; wet_gap: number;
  financial: {
    shifts: FinShift[]; trips_lost: number; hours_below: number;
    value: number | null; value_per_day: number | null; ore_share_value: number | null;
  };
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
  costing: {
    rate: number | null; rate_status: string | null; rate_source: string | null;
    rate_period: string | null; rate_stale: boolean | null; rate_error: string | null;
    tipper_class: { id: number; code: string; label: string; payload_t: number | null } | null;
    tipper_classes: { id: number; label: string; payload_t: number }[];
    value_per_trip: number | null; ore_share: number | null;
  };
  method: {
    min_rated_hours: number; above: number; below: number; low_fraction: number;
    best_min_hours: number; week_days: number; trend_eps: number;
    causes: { key: string; owner: string; desc: string; weather: string | null }[];
  };
  views: Record<Mode, View>;
}
