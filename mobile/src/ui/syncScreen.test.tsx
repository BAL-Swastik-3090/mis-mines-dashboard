/**
 * The Sending screen's server box, on a release and on a test build.
 *
 * Pre-VAPT review, 10 Dec 2026: "Server moved? (IT only)" let whoever held an
 * unlocked tablet type an address and have the tablet send its device key
 * there. A release says only which server it sends to; the box is for test
 * builds, whose laptop server moves.
 *
 * Kept here rather than beside the screen in app/: expo-router makes every
 * file in app/ a route, test files included, so a test there ships inside
 * the APK as a screen anybody can open by link.
 */

import { render, screen, waitFor } from '@testing-library/react-native';

let mockTestBuild = false;

jest.mock('@/core/sync/enrolment', () => ({
  serverCanBeChanged: () => mockTestBuild,
  serverChangedOnDevice: async () => false,
  setBaseUrlOverride: async () => undefined,
  storedBaseUrl: async () => 'https://office.example',
  storedCode: async () => 'DEV-004',
  storedLabel: async () => 'Cab tablet',
}));

const mockStore = { getAllAsync: async () => [] };
jest.mock('@/ui/useCapture', () => ({
  useCapture: (pick: (s: any) => unknown) => pick({ store: mockStore }),
}));
jest.mock('@/ui/useSync', () => ({
  useSync: (pick: (s: any) => unknown) => pick({
    run: async () => null, refresh: async () => undefined,
    running: false, lastReport: null, status: null,
  }),
}));
jest.mock('expo-router', () => ({
  useRouter: () => ({ push: jest.fn() }),
  // Runs once, as a screen coming into focus does.
  useFocusEffect: (cb: () => void) => require('react').useEffect(cb, []),
}));

import Sync from '../../app/sync';

beforeEach(() => { mockTestBuild = false; });

describe('where this tablet sends', () => {
  it('on a release: says the office server, and offers no way to change it', async () => {
    render(<Sync />);
    await waitFor(() => screen.getByText('The office server'));
    expect(screen.queryByTestId('change-server')).toBeNull();
    expect(screen.queryByText('Server moved? (IT only)')).toBeNull();
    // And never the address itself (the 10 Dec change).
    expect(screen.queryByText(/office\.example/)).toBeNull();
  });

  it('on a test build: IT can still move it to wherever the laptop is', async () => {
    mockTestBuild = true;
    render(<Sync />);
    await waitFor(() => screen.getByText('The office server'));
    expect(screen.getByTestId('change-server')).toBeTruthy();
  });
});
