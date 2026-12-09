/**
 * The register of sections that stay ALIVE in the HTML export.
 *
 * The export is otherwise a photograph — see utils/downloadDashboard.ts — and
 * for most of the report that is the right answer: a table of yesterday's
 * tonnage does not become more useful for being clickable. But a chart whose
 * whole purpose is the comparison you make by clicking (this furnace against
 * that one, Cr against S) photographs as a single arbitrary view of itself,
 * and the reader of the file is left with controls that look live and do
 * nothing. That is worse than no controls at all, because it reads as broken
 * rather than as a picture.
 *
 * So a component may register itself here as a live region. At export time
 * downloadDashboard picks the register up, writes each region's DATA and its
 * BEHAVIOUR into the file, and the saved copy works on the reader's machine
 * with no network and no server.
 *
 * A region registers on mount and clears on unmount, so the register never
 * describes a section that is no longer on screen — exporting a stale payload
 * would put a chart in the file with data from a window the report does not
 * cover.
 */

/** What a region hands the export. `runtime` names the player to drive it. */
export interface LiveRegion {
  /** Matches `data-export-live="<id>"` on the region's root element. */
  id: string;
  /** Which runtime in downloadDashboard knows how to drive this region. */
  runtime: "plant-output-trend";
  /** Everything the runtime needs: data, initial state, class strings. */
  payload: unknown;
}

const regions = new Map<string, LiveRegion>();

export function registerLiveRegion(r: LiveRegion): void {
  regions.set(r.id, r);
}

export function clearLiveRegion(id: string): void {
  regions.delete(id);
}

export function listLiveRegions(): LiveRegion[] {
  return Array.from(regions.values());
}
