/**
 * Setting a device up, as the person holding a new phone meets it: their name
 * and whose the device is, then the pairing code the office will ask for.
 */

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';

const mockRequestAccess = jest.fn(async () => ({
  ok: true as const, deviceCode: 'DEV-009', message: 'Waiting to be allowed.', pairingCode: '482913',
}));
// A check that cannot reach the office: still waiting, and no code in it.
const mockCheckAccess = jest.fn(async () => ({
  state: 'waiting' as const, deviceCode: 'DEV-009', message: 'No network', problem: 'No network',
}));

// A release unless a test says otherwise, as on the tablets.
let mockTestBuild = false;
let mockRejoin = false;

jest.mock('@/core/sync/enrolment', () => ({
  requestAccess: (...a: unknown[]) => (mockRequestAccess as any)(...a),
  checkAccess: () => (mockCheckAccess as any)(),
  joinState: async () => ({ state: 'unregistered' }),
  describeDevice: () => 'Test Phone · Android 14',
  storedBaseUrl: async () => 'http://127.0.0.1:8990',
  setBaseUrlOverride: async () => undefined,
  trackingSettings: async () => ({ track: false, intervalS: 300 }),
  serverCanBeChanged: () => mockTestBuild,
  rejoinNeeded: async () => mockRejoin,
}));
jest.mock('@/core/location/tracker', () => ({ applyTrackingSettings: async () => undefined }));
jest.mock('expo-router', () => ({ useRouter: () => ({ replace: jest.fn() }) }));

import Join from '../../app/enrol';

beforeEach(() => {
  mockRequestAccess.mockClear(); mockCheckAccess.mockClear();
  mockTestBuild = false; mockRejoin = false;
});

describe('setting up a new device', () => {
  it('asks whose the device is before it asks for access', async () => {
    render(<Join />);
    await waitFor(() => screen.getByTestId('who'));
    fireEvent.changeText(screen.getByTestId('who'), 'Prakash Parida');
    fireEvent.press(screen.getByTestId('ask'));
    expect(mockRequestAccess).not.toHaveBeenCalled();
    expect(screen.getByText('Say whose device this is')).toBeTruthy();
  });

  it('a name is enough: the employee number is optional', async () => {
    render(<Join />);
    await waitFor(() => screen.getByTestId('who'));
    fireEvent.changeText(screen.getByTestId('who'), 'Prakash Parida');
    fireEvent.press(screen.getByTestId('own-phone'));
    await act(async () => { fireEvent.press(screen.getByTestId('ask')); });
    expect(mockRequestAccess).toHaveBeenCalledWith('Prakash Parida', '', { emp: '', ownDevice: true });
  });

  it('shows the pairing code the office will ask for, and keeps it with no signal', async () => {
    render(<Join />);
    await waitFor(() => screen.getByTestId('who'));
    fireEvent.changeText(screen.getByTestId('who'), 'Prakash Parida');
    fireEvent.press(screen.getByTestId('company-tablet'));
    await act(async () => { fireEvent.press(screen.getByTestId('ask')); });

    expect(screen.getByTestId('pairing-code')).toBeTruthy();
    expect(screen.getByText('482 913')).toBeTruthy();
    // The waiting screen checks straight away; that check could not reach the
    // office and carried no code. The code must still be there to read out.
    await waitFor(() => expect(mockCheckAccess).toHaveBeenCalled());
    expect(screen.getByText('482 913')).toBeTruthy();
  });
});

// Pre-VAPT review, 10 Dec 2026: the server box let whoever held an unlocked
// device send its key to any address. It exists on test builds only.
describe('the server box', () => {
  it('is not on a release at all', async () => {
    render(<Join />);
    await waitFor(() => screen.getByTestId('who'));
    expect(screen.queryByTestId('advanced')).toBeNull();
    expect(screen.queryByText('Server settings (IT only)')).toBeNull();
  });

  it('is still there on a test build, for a laptop whose address moves', async () => {
    mockTestBuild = true;
    render(<Join />);
    await waitFor(() => screen.getByTestId('who'));
    fireEvent.press(screen.getByTestId('advanced'));
    expect(screen.getByTestId('server')).toBeTruthy();
  });
});

describe('a device that was pointed at a laptop', () => {
  it('says why it is asking again, and that nothing on it was lost', async () => {
    mockRejoin = true;
    render(<Join />);
    await waitFor(() => screen.getByTestId('rejoining'));
    expect(screen.getByText(/Handovers already on it are kept/)).toBeTruthy();
  });

  it('says nothing of the sort on a device being set up for the first time', async () => {
    render(<Join />);
    await waitFor(() => screen.getByTestId('who'));
    expect(screen.queryByTestId('rejoining')).toBeNull();
  });
});
