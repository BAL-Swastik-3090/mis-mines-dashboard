import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import api from "@/lib/api";

/**
 * The mine's single location list.
 *
 * One query, because the three things this screen shows are one question:
 * what places exist, what they are called, and what has not been placed yet.
 * Splitting them would let the master and the unplaced list disagree on
 * screen for as long as the second request took.
 */

/** A place, as the master holds it. */
export interface MasterLocation {
  location_id: number;
  code: string;
  name: string;
  location_type: string;
  parent_id: number | null;
  parent_name: string | null;
  /** ORE / OB / ORE_OB for the places that are worked; null for the rest. */
  face_kind: string | null;
  rl_metres: string | null;
  status: string;
  note: string | null;
  created_by: string | null;
  updated_at: string | null;
  aliases: number;
  linked_sources: number;
  face_plan_rows: number;
  hourly_rows: number;
}

/** A wording that resolves to a place. */
export interface LocationAlias {
  alias_norm: string;
  alias_text: string;
  location_id: number;
  location_name: string;
  origin: "CONFIRMED" | "SEEDED";
  first_seen_in: string | null;
  entry_id: string;
  updated_at: string | null;
}

/**
 * A row of an older master that nobody has placed on this one yet.
 *
 * `how` says how the suggestion was reached — and "bare" is the weak one,
 * matched only after the yield words are dropped, so "North ob" lands on
 * "North". `taken_by` is what the suggested place ALREADY answers for:
 * non-empty means accepting would merge this row onto ground something else
 * holds, which is the single easiest way to get this wrong.
 */
export interface UnplacedSource {
  source_table: "mine_face" | "mines_rom_location" | "dsr_location";
  source_id: number;
  name: string;
  norm: string;
  face_kind: string | null;
  status: string;
  rows: number;
  plan_rows?: number;
  daywise_rows?: number;
  rom_rows?: number;
  stack_rows?: number;
  note?: string | null;
  suggest: number | null;
  how: "alias" | "name" | "bare" | "typo" | null;
  suggest_name: string | null;
  suggest_code: string | null;
  suggest_type: string | null;
  taken_by: string[];
  /**
   * True when everything in `taken_by` is the SAME wording as this row —
   * one place named identically in two forms, not two places being merged.
   * The shift-wise list is almost entirely this case.
   */
  taken_by_same_name: boolean;
}

/** A source row somebody has placed, and can un-place. */
export interface PlacedSource {
  source_table: "mine_face" | "mines_rom_location" | "dsr_location";
  source_id: number;
  location_id: number;
  status: string;
  note: string | null;
  entry_id: string;
  updated_at: string | null;
  name: string;
  location_name: string;
  location_code: string;
  location_type: string;
}

export interface LocationMaster {
  locations: MasterLocation[];
  count: number;
  aliases: LocationAlias[];
  unplaced: UnplacedSource[];
  unplaced_count: number;
  placed: PlacedSource[];
  types: string[];
  face_kinds: string[];
  may_edit: boolean;
}

/** What placing or un-placing a source row reports back. */
export interface PlaceResult {
  location_id?: number;
  name?: string;
  removed?: number;
  /** Rows repointed, per table, by the placement just made. */
  rows_repointed?: Record<string, number>;
}

export function useLocationMaster() {
  const qc = useQueryClient();
  const key = ["location-master"];

  const data = useQuery<LocationMaster>({
    queryKey: key,
    queryFn: async () =>
      (await api.get("/location-master/list", {
        params: { include_inactive: true },
      })).data,
  });

  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: key });
    // The faces list is a view of the same ground and is read by the plan
    // screen's dropdown.
    void qc.invalidateQueries({ queryKey: ["plan-entry", "faces"] });
  };

  /** Add a place, or correct one. */
  const saveLocation = useMutation({
    mutationFn: async (body: Record<string, unknown>) =>
      (await api.put("/location-master/location", body)).data,
    onSuccess: invalidate,
  });

  /**
   * Place a source row: onto an existing location, or onto a new one.
   *
   * `rows_repointed` counts the rows already filed against that face which
   * now name the place (migration 154). It is per table and it is not small:
   * face 8 alone carries 1,350.
   */
  const placeSource = useMutation<PlaceResult, unknown, Record<string, unknown>>({
    mutationFn: async (body) =>
      (await api.put("/location-master/link", body)).data,
    onSuccess: invalidate,
  });

  const unplaceSource = useMutation<PlaceResult, unknown,
                                    { source_table: string; source_id: number }>({
    mutationFn: async (v) =>
      (await api.delete("/location-master/link", { params: v })).data,
    onSuccess: invalidate,
  });

  const saveAlias = useMutation({
    mutationFn: async (body: Record<string, unknown>) =>
      (await api.put("/location-master/alias", body)).data,
    onSuccess: invalidate,
  });

  const dropAlias = useMutation({
    mutationFn: async (alias_norm: string) =>
      (await api.delete("/location-master/alias", { params: { alias_norm } })).data,
    onSuccess: invalidate,
  });

  return { data, saveLocation, placeSource, unplaceSource, saveAlias, dropAlias };
}
