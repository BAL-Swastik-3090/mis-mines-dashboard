/**
 * Which server a tablet talks to, and what it does with a key that belongs to
 * another one (pre-VAPT review, 10 Dec 2026).
 *
 * The cases that matter are the ones on tablets already in the field: a 0.3.0
 * tablet that IT pointed at a laptop, updated to a release that talks only to
 * the office server. It must stop using the laptop's address and key, keep
 * who it is and everything it captured, and end up asking the office to
 * allow it -- not sitting on the home screen failing every sync.
 */

const OFFICE = 'https://office.example';
const LAPTOP = 'http://192.168.16.157:8990';

const mockSecure = new Map<string, string>();
let mockTestBuild = false;

jest.mock('expo-secure-store', () => ({
  getItemAsync: async (k: string) => mockSecure.get(k) ?? null,
  setItemAsync: async (k: string, v: string) => { mockSecure.set(k, v); },
  deleteItemAsync: async (k: string) => { mockSecure.delete(k); },
  WHEN_UNLOCKED_THIS_DEVICE_ONLY: 'WHEN_UNLOCKED_THIS_DEVICE_ONLY',
}));
jest.mock('expo-constants', () => ({
  __esModule: true,
  default: { get expoConfig() { return { version: '0.4.0', extra: { testBuild: mockTestBuild } }; } },
}));
jest.mock('expo-device', () => ({ osVersion: '11', manufacturer: 'Lenovo', modelName: 'Tab' }));
jest.mock('expo-crypto', () => ({
  randomUUID: () => '00000000-0000-4000-8000-000000000001',
  getRandomBytesAsync: async (n: number) => new Uint8Array(n).fill(7),
}));
jest.mock('react-native', () => ({ Platform: { OS: 'android', Version: 30 } }));

type Enrolment = typeof import('./enrolment');
let e: Enrolment;
let calls: { url: string; body: any }[];

/** What the next claim is answered with; null means no network. */
let answer: { status: number; body: any } | null;

beforeEach(() => {
  mockSecure.clear();
  mockTestBuild = false;
  calls = [];
  answer = { status: 200, body: { status: 'UNKNOWN' } };
  (global as any).fetch = jest.fn(async (url: string, init: any) => {
    calls.push({ url, body: JSON.parse(init?.body ?? 'null') });
    if (!answer) throw new TypeError('Network request failed');
    const a = answer;
    return { ok: a.status < 400, status: a.status, json: async () => a.body };
  });
  process.env.EXPO_PUBLIC_HOTO_API = OFFICE;
  // The built-in address is read when the module loads.
  jest.isolateModules(() => { e = require('./enrolment'); });
});

/** A 0.3.0 tablet that IT pointed at a laptop, approved there as DEV-004. */
function laptopTablet() {
  mockSecure.set('hoto.install.id', 'install-1');
  mockSecure.set('hoto.install.secret', 'a'.repeat(64));
  mockSecure.set('hoto.device.base_url', LAPTOP);
  mockSecure.set('hoto.device.token', 'laptop-key');
  mockSecure.set('hoto.device.label', 'Laptop test tablet');
  mockSecure.set('hoto.device.code', 'DEV-004');
}

describe('a release build', () => {
  it('ignores a server address set by hand, even before startup has run', async () => {
    laptopTablet();
    expect(await e.storedBaseUrl()).toBe(OFFICE);
    expect(await e.serverChangedOnDevice()).toBe(false);
  });

  it('lets go of the laptop and its key at startup, and keeps who it is', async () => {
    laptopTablet();
    expect(await e.dropServerOverride()).toBe(true);

    expect(mockSecure.has('hoto.device.base_url')).toBe(false);
    expect(await e.storedToken()).toBeNull();
    // The laptop's name for its row means nothing to the office.
    expect(await e.storedCode()).toBeNull();
    expect(mockSecure.get('hoto.install.id')).toBe('install-1');
    expect(mockSecure.get('hoto.install.secret')).toBe('a'.repeat(64));
    expect(await e.rejoinNeeded()).toBe(true);
    // So the app opens on the join screen, asking the office.
    expect(await e.joinState()).toEqual({ state: 'unregistered' });
  });

  it('does it once: a second start finds nothing to do', async () => {
    laptopTablet();
    await e.dropServerOverride();
    expect(await e.dropServerOverride()).toBe(false);
  });

  it('keeps the key when the address set by hand was the office server itself', async () => {
    laptopTablet();
    mockSecure.set('hoto.device.base_url', OFFICE.toUpperCase() + '/');
    expect(await e.dropServerOverride()).toBe(false);
    expect(mockSecure.has('hoto.device.base_url')).toBe(false);
    expect(await e.storedToken()).toBe('laptop-key');
    expect(await e.rejoinNeeded()).toBe(false);
  });

  it('refuses to store a new address', async () => {
    await expect(e.setBaseUrlOverride('https://anywhere.example')).rejects.toThrow();
    expect(mockSecure.has('hoto.device.base_url')).toBe(false);
  });

  it('asks the office, not the laptop, whether it may join', async () => {
    laptopTablet();
    await e.dropServerOverride();
    await e.checkAccess();
    expect(calls[0]?.url).toBe(`${OFFICE}/api/hoto/device/claim`);
    expect(calls[0]?.body.install_id).toBe('install-1');
  });

  it('forgets why it was asking again once the office has let it in', async () => {
    laptopTablet();
    await e.dropServerOverride();
    answer = { status: 200, body: { status: 'ACTIVE', device_code: 'DEV-012',
                                     label: 'Cab 12', token: 'office-key' } };
    expect(await e.checkAccess()).toMatchObject({ state: 'ready', deviceCode: 'DEV-012' });
    expect(await e.storedToken()).toBe('office-key');
    expect(await e.rejoinNeeded()).toBe(false);
  });
});

describe('a test build', () => {
  beforeEach(() => { mockTestBuild = true; });

  it('still follows the laptop, whose address moves', async () => {
    laptopTablet();
    expect(await e.dropServerOverride()).toBe(false);
    expect(await e.storedBaseUrl()).toBe(LAPTOP);
    expect(await e.serverChangedOnDevice()).toBe(true);
    expect(await e.storedToken()).toBe('laptop-key');
  });

  it('can be pointed somewhere else', async () => {
    await e.setBaseUrlOverride('http://192.168.2.205:8990/');
    expect(await e.storedBaseUrl()).toBe('http://192.168.2.205:8990');
  });
});

// The 0.3.0 APK also had the laptop's address BUILT IN. Such a tablet has no
// address to drop; it finds out on its first sync, when the office answers 401.
describe('after the office answers 401 to the key', () => {
  beforeEach(() => {
    laptopTablet();
    mockSecure.delete('hoto.device.base_url');
  });

  it('lets go when the office has never heard of this installation', async () => {
    answer = { status: 200, body: { status: 'UNKNOWN' } };
    expect(await e.recheckRefusedKey()).toBe('rejoin');
    expect(await e.storedToken()).toBeNull();
    expect(mockSecure.get('hoto.install.id')).toBe('install-1');
    expect(await e.joinState()).toEqual({ state: 'unregistered' });
  });

  it('lets go when the office knows it only as waiting, and shows the office\'s code', async () => {
    answer = { status: 200, body: { status: 'PENDING', device_code: 'DEV-031',
                                     pairing_code: '482913' } };
    expect(await e.recheckRefusedKey()).toBe('rejoin');
    expect(await e.storedToken()).toBeNull();
    expect(await e.joinState()).toMatchObject({ state: 'waiting', deviceCode: 'DEV-031' });
  });

  it('keeps the key when the office knows and approved this installation', async () => {
    answer = { status: 200, body: { status: 'ACTIVE', device_code: 'DEV-004' } };
    expect(await e.recheckRefusedKey()).toBe('kept');
    expect(await e.storedToken()).toBe('laptop-key');
  });

  it('keeps the key when nothing answers', async () => {
    answer = null;
    expect(await e.recheckRefusedKey()).toBe('kept');
    expect(await e.storedToken()).toBe('laptop-key');
  });

  // 16 Nov: another backend answered "Not authenticated." for the real one.
  it('keeps the key when whatever answered is not the HOTO server', async () => {
    answer = { status: 401, body: { detail: 'Not authenticated.' } };
    expect(await e.recheckRefusedKey()).toBe('kept');
    answer = { status: 404, body: { detail: 'Not Found' } };
    expect(await e.recheckRefusedKey()).toBe('kept');
    expect(await e.storedToken()).toBe('laptop-key');
  });

  it('collects a key the office has just issued, since it is handed over once', async () => {
    answer = { status: 200, body: { status: 'ACTIVE', device_code: 'DEV-004',
                                     label: 'Cab 4', token: 'new-key' } };
    expect(await e.recheckRefusedKey()).toBe('kept');
    expect(await e.storedToken()).toBe('new-key');
  });
});
