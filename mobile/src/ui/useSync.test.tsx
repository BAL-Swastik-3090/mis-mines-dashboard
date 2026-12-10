/**
 * A sync that finds the office does not know this tablet's key sends the app
 * back to the join screen (pre-VAPT review, 10 Dec 2026). Before, a tablet
 * built for a laptop stayed on the home screen failing every sync.
 */

let mockRefused: number | null = null;
let mockRecheck: 'rejoin' | 'kept' = 'rejoin';
const mockRecheckCalls = jest.fn();

jest.mock('@/core/sync/engine', () => ({
  syncNow: async () => ({
    sessionsSent: 0, sessionsRefused: 0, photosSent: 0, photosRefused: 0,
    locationsSent: 0, photosAwaitingSession: 0, machinesCached: null,
    clockDriftSeconds: null, stillQueued: 1, mastersRefreshed: false, problems: [],
    retryAfterSeconds: 15, changes: [], tabletRefused: mockRefused,
  }),
  status: async () => ({}),
}));
jest.mock('@/core/sync/enrolment', () => ({
  recheckRefusedKey: async () => { mockRecheckCalls(); return mockRecheck; },
}));
jest.mock('./announce', () => ({ announce: async () => undefined }));

import { useSync } from './useSync';

beforeEach(() => {
  mockRecheckCalls.mockClear();
  useSync.setState({ store: {} as any, transport: {} as any, running: false, mustJoin: false });
});

it('goes back to joining when the office has never issued this key', async () => {
  mockRefused = 401; mockRecheck = 'rejoin';
  await useSync.getState().run({ force: true });
  expect(mockRecheckCalls).toHaveBeenCalledTimes(1);
  expect(useSync.getState().mustJoin).toBe(true);
});

it('stays put when the office knows this tablet', async () => {
  mockRefused = 401; mockRecheck = 'kept';
  await useSync.getState().run({ force: true });
  expect(useSync.getState().mustJoin).toBe(false);
});

// 403 is a blocked tablet: unblocking gives it back with the same key.
it('does not even ask on a 403, or when nothing was refused', async () => {
  for (const refused of [403, null]) {
    mockRefused = refused;
    await useSync.getState().run({ force: true });
  }
  expect(mockRecheckCalls).not.toHaveBeenCalled();
  expect(useSync.getState().mustJoin).toBe(false);
});
