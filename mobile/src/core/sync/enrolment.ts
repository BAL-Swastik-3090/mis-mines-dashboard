/**
 * How this device gets permission to exist, and what it keeps afterwards.
 *
 * ── NOBODY TYPES ANYTHING SECRET ─────────────────────────────────────────────
 * The previous version of this file asked whoever set the tablet up to type a
 * server address and a 43-character token. That is not a product. It needs an
 * administrator standing next to every device that ever joins, and the token
 * reaches them by whatever means is to hand, which is WhatsApp.
 *
 * Now the device asks and the office decides:
 *
 *   1. on first run the app makes itself an `install_id` and a `claim_secret`
 *      and keeps both for the life of the install;
 *   2. it registers -- saying what hardware it is and who is asking -- and is
 *      told to wait;
 *   3. somebody in the office sees those facts and approves it;
 *   4. the app, which has been checking, collects its own credential.
 *
 * The person holding the device types their name and, if they want, where it
 * will be used. Nothing else.
 *
 * ── THE TWO SECRETS, AND WHY THEY ARE DIFFERENT THINGS ───────────────────────
 * `claim_secret` proves "I am the installation that asked", and is all that a
 * device waiting for approval holds. It can collect a credential and do
 * nothing else. `token` is the credential, and arrives only after a person
 * approved it. Keeping them apart is what makes step 4 safe: knowing a device
 * code is not enough to collect somebody else's approval.
 *
 * ── THE SERVER ADDRESS IS BUILT IN ───────────────────────────────────────────
 * It comes from the build (`EXPO_PUBLIC_HOTO_API`), because every device in a
 * mine talks to the same server and typing a URL on a phone keyboard in a pit
 * is a transcription error waiting to happen. An override exists for the one
 * case that needs it -- a development server on somebody's laptop, whose
 * address moves -- and is deliberately out of the main path.
 *
 * ── AND ONLY A TEST BUILD CAN CHANGE IT (pre-VAPT review, 10 Dec 2026) ───────
 * In 0.3.0 the override was on every build, so anybody holding an unlocked
 * tablet could type an address and the app would send its permanent device
 * key there on the next sync. A release now has no override at all: it
 * ignores one already stored, removes it at startup, and lets go of the key
 * that came with it (see dropServerOverride). The box stays on test builds,
 * where the laptop's address really does move.
 */

import * as SecureStore from 'expo-secure-store';
import * as Device from 'expo-device';
import * as Crypto from 'expo-crypto';
import Constants from 'expo-constants';
import { Platform } from 'react-native';

const TOKEN_ENTRY = 'hoto.device.token';
const BASE_ENTRY = 'hoto.device.base_url';
const LABEL_ENTRY = 'hoto.device.label';
const CODE_ENTRY = 'hoto.device.code';
const INSTALL_ENTRY = 'hoto.install.id';
const SECRET_ENTRY = 'hoto.install.secret';
const TRACK_ENTRY = 'hoto.device.track';
const INTERVAL_ENTRY = 'hoto.device.interval';
/** Set when this device let go of a key from another server; see leaveServer. */
const REJOIN_ENTRY = 'hoto.device.rejoin';

/** The address this build was made for. */
const BUILT_IN_BASE = (process.env.EXPO_PUBLIC_HOTO_API ?? '').replace(/\/+$/, '');

export interface Enrolment {
  baseUrl: string;
  deviceCode: string;
  label: string;
  profile: 'PERSONAL' | 'COMPANY';
  mayInheritIdentity: boolean;
}

/** Where a device stands in the process of being allowed in. */
export type JoinState =
  | { state: 'unregistered' }
  // The pairing code the office types to allow it (16 Nov): shown on this
  // device only, never on the dashboard.
  | { state: 'waiting'; deviceCode: string; message: string; pairingCode?: string }
  | { state: 'refused'; deviceCode: string; message: string }
  | { state: 'ready'; deviceCode: string; label: string };

const get = async (k: string): Promise<string | null> => {
  try { return await SecureStore.getItemAsync(k); } catch { return null; }
};
const put = async (k: string, v: string): Promise<void> => {
  await SecureStore.setItemAsync(k, v, {
    // The device is shared and in use all shift. Requiring authentication to
    // read these would mean the app could not sync at all at the face.
    keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY,
  });
};

export const storedToken = () => get(TOKEN_ENTRY);
export const storedLabel = () => get(LABEL_ENTRY);
export const storedCode = () => get(CODE_ENTRY);

/**
 * Whether this build lets IT point the tablet at another server.
 *
 * Decided when the app is built, not on the tablet: app.config.js sets
 * `extra.testBuild` from the same build profile that decides whether plain
 * http is allowed, so the two always go together. Anything other than an
 * explicit true -- a missing config included -- is a release.
 */
export function serverCanBeChanged(): boolean {
  return (Constants.expoConfig?.extra as { testBuild?: unknown } | undefined)?.testBuild === true;
}

/** The address with its trailing slashes and letter case taken out, for comparing. */
const sameAddress = (a: string, b: string) =>
  a.trim().replace(/\/+$/, '').toLowerCase() === b.trim().replace(/\/+$/, '').toLowerCase();

/**
 * The override if one was set and this build allows one, otherwise what this
 * build was made for.
 *
 * A release ignores a stored override here as well as removing it at
 * startup, because the position tracker can wake the app in the background
 * and sync before any screen -- and so before startup -- has run.
 */
export async function storedBaseUrl(): Promise<string | null> {
  const override = serverCanBeChanged() ? await get(BASE_ENTRY) : null;
  return (override ?? BUILT_IN_BASE) || null;
}

/**
 * Whether IT has pointed this tablet somewhere other than the built-in server.
 *
 * ── THE ADDRESS ITSELF IS NEVER SHOWN (10 Dec 2026) ──────────────────────────
 * The server is reachable from the internet, and the mine asked that its
 * address stay in the background: not on a settings screen, not in an error,
 * not pre-filled in a box. Screens say WHICH server -- built in, or changed by
 * IT -- and that is all anybody at a machine needs to know.
 */
export async function serverChangedOnDevice(): Promise<boolean> {
  return serverCanBeChanged() && (await get(BASE_ENTRY)) !== null;
}

export async function setBaseUrlOverride(url: string | null): Promise<void> {
  if (url === null) {
    try { await SecureStore.deleteItemAsync(BASE_ENTRY); } catch { /* gone */ }
    return;
  }
  // The screens offer no box on a release; this is the backstop if one ever
  // comes back by mistake.
  if (!serverCanBeChanged()) throw new Error('This app talks only to the office server.');
  await put(BASE_ENTRY, url.trim().replace(/\/+$/, ''));
}

/**
 * Let go of everything this device holds from one server, keeping who it is.
 *
 * The key (forget), and also the device code: a code is the other server's
 * name for its own row, and on the office server the same code may belong to
 * a different tablet. Keeping it would put "ask the office to approve DEV-004"
 * on the screen of a tablet the office has never heard of. The install id and
 * claim secret stay, and so does every captured record -- they go once the
 * office has allowed this device. The mark is what lets the join screen say
 * why it is back.
 */
async function leaveServer(): Promise<void> {
  await forget();
  try { await SecureStore.deleteItemAsync(CODE_ENTRY); } catch { /* already gone */ }
  await put(REJOIN_ENTRY, '1');
}

/**
 * On a release, remove a server address set by hand, and the key that came
 * with it. Run at every start and before every background send; does nothing
 * once there is nothing to remove.
 *
 * ── WHY THE KEY GOES TOO ─────────────────────────────────────────────────────
 * 0.3.0 tablets were often pointed at a laptop for testing. Their key was
 * issued by that laptop's server, so the office server would refuse it on
 * every sync and the tablet would sit on the home screen saying the office
 * did not accept it, for ever. Dropping it sends the tablet to the join
 * screen, where it asks the office server to allow it and waits for approval
 * like any new device. Nothing captured is touched.
 *
 * The one exception: an override that IS the built-in address. Nothing moved,
 * the key came from this very server, and throwing it away would leave a
 * tablet the office has already approved with no way to collect a key again.
 *
 * The address is removed LAST, so a tablet killed half way through finds it
 * still there at the next start and finishes the job.
 *
 * Returns true when it let go of a key.
 */
export async function dropServerOverride(): Promise<boolean> {
  if (serverCanBeChanged()) return false;
  const override = await get(BASE_ENTRY);
  if (override === null) return false;
  const moved = !(BUILT_IN_BASE && sameAddress(override, BUILT_IN_BASE));
  if (moved) await leaveServer();
  try { await SecureStore.deleteItemAsync(BASE_ENTRY); } catch { /* already gone */ }
  return moved;
}

/** Whether this device let go of another server's key and has not been allowed back yet. */
export async function rejoinNeeded(): Promise<boolean> {
  return (await get(REJOIN_ENTRY)) === '1';
}

/**
 * This installation's id, made once and kept.
 *
 * It is NOT a hardware id. Android stopped handing those out, for good
 * reasons, and a reinstall producing a new identity is the honest answer
 * anyway: the app cannot prove it is the same software that was approved.
 */
export async function installId(): Promise<string> {
  const have = await get(INSTALL_ENTRY);
  if (have) return have;
  const made = Crypto.randomUUID();
  await put(INSTALL_ENTRY, made);
  return made;
}

async function claimSecret(): Promise<string> {
  const have = await get(SECRET_ENTRY);
  if (have) return have;
  // 32 bytes as hex: comfortably past the server's 32-character minimum.
  const bytes = await Crypto.getRandomBytesAsync(32);
  const made = Array.from(bytes).map((b) => b.toString(16).padStart(2, '0')).join('');
  await put(SECRET_ENTRY, made);
  return made;
}

/** What this device is, in the words an approver will recognise. */
export function deviceFacts() {
  const cfg = Constants.expoConfig as any;
  return {
    platform: Platform.OS,
    os_version: String(Device.osVersion ?? Platform.Version ?? ''),
    manufacturer: Device.manufacturer ?? undefined,
    model: Device.modelName ?? Device.designName ?? undefined,
    app_version: cfg?.version ?? undefined,
    build_number:
      String(cfg?.android?.versionCode ?? cfg?.ios?.buildNumber ?? '') || undefined,
  };
}

/** A human description of this device, for the screen that asks to join. */
export function describeDevice(): string {
  const f = deviceFacts();
  const make = [f.manufacturer, f.model].filter(Boolean).join(' ');
  const os = f.os_version
    ? `${f.platform === 'ios' ? 'iOS' : 'Android'} ${f.os_version}` : '';
  return [make || 'this device', os].filter(Boolean).join(' · ');
}

async function post(path: string, body: unknown): Promise<
  { ok: true; body: any } | { ok: false; problem: string; status?: number }
> {
  const base = await storedBaseUrl();
  if (!base) {
    return { ok: false,
             problem: 'This app was built without a server address. Tell IT.' };
  }
  let answer: Response;
  try {
    answer = await fetch(`${base}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  } catch {
    // Kept apart from every other failure: "cannot reach the server" and "the
    // server said no" need completely different things doing about them.
    // The address stays out of the message: see serverChangedOnDevice().
    return { ok: false,
             problem: 'Cannot reach the office server. Check this device has Wi-Fi or mobile data.' };
  }
  const parsed = await answer.json().catch(() => null);
  if (!answer.ok) {
    const detail = parsed?.detail;
    const problems: string[] = detail?.problems ?? [];
    return { ok: false, status: answer.status,
             problem: problems.join(' ') || detail?.message ||
                      `The server answered ${answer.status}.` };
  }
  return { ok: true, body: parsed ?? {} };
}

/**
 * Ask to be let in. Safe to call again: the server keeps one row per install,
 * so an impatient device does not fill the approval queue with copies.
 */
export async function requestAccess(
  who: string, note?: string,
  // Whose the device is (16 Nov): the office has to be able to tell, now that
  // people put the app on their own phones. The number is optional -- a name
  // is enough -- and only tells two people of the same name apart.
  owner: { emp?: string; ownDevice?: boolean } = {},
): Promise<{ ok: true; deviceCode: string; message: string; pairingCode?: string }
         | { ok: false; problem: string }> {
  const r = await post('/api/hoto/device/register', {
    install_id: await installId(),
    claim_secret: await claimSecret(),
    requested_by_name: who.trim(),
    requested_by_emp: (owner.emp ?? '').trim() || undefined,
    own_device: owner.ownDevice === true,
    requested_note: (note ?? '').trim() || undefined,
    ...deviceFacts(),
  });
  if (!r.ok) return { ok: false, problem: r.problem };
  const code = String(r.body.device_code ?? '');
  if (code) await put(CODE_ENTRY, code);
  return { ok: true, deviceCode: code, message: String(r.body.message ?? ''),
           ...(r.body.pairing_code ? { pairingCode: String(r.body.pairing_code) } : {}) };
}

const claim = async () => post('/api/hoto/device/claim', {
  install_id: await installId(),
  claim_secret: await claimSecret(),
});

/**
 * Have we been allowed yet? Collects the credential if so.
 *
 * Called on a timer by the waiting screen, and once at startup, so a device
 * approved overnight is already working when somebody picks it up.
 */
export async function checkAccess(): Promise<JoinState & { problem?: string }> {
  const r = await claim();
  if (!r.ok) {
    const code = (await storedCode()) ?? '';
    // A device that cannot reach the server has NOT been refused, and must
    // not say so: the two look identical here and mean opposite things.
    return code
      ? { state: 'waiting', deviceCode: code, message: r.problem, problem: r.problem }
      : { state: 'unregistered', problem: r.problem };
  }
  return absorbClaim(r.body);
}

/**
 * Keep what the office said in answer to a claim, and say where that leaves
 * this device. A key in the answer is handed over exactly once, so whoever
 * asked must store it here, whatever they asked for.
 */
async function absorbClaim(b: any): Promise<JoinState> {
  const code = String(b.device_code ?? '');
  const message = String(b.message ?? '');

  if (b.status === 'UNKNOWN') return { state: 'unregistered' };
  if (b.status === 'REJECTED' || b.status === 'REVOKED') {
    return { state: 'refused', deviceCode: code, message };
  }

  if (code) await put(CODE_ENTRY, code);
  if (typeof b.track_location === 'boolean') {
    await put(TRACK_ENTRY, b.track_location ? '1' : '0');
  }
  if (typeof b.location_interval_s === 'number') {
    await put(INTERVAL_ENTRY, String(b.location_interval_s));
  }

  if (b.status === 'ACTIVE' && b.token) {
    await put(TOKEN_ENTRY, String(b.token));
    await put(LABEL_ENTRY, String(b.label ?? code));
    try { await SecureStore.deleteItemAsync(REJOIN_ENTRY); } catch { /* not set */ }
    return { state: 'ready', deviceCode: code, label: String(b.label ?? code) };
  }

  if (b.status === 'ACTIVE' && (await storedToken())) {
    // Approved earlier and the credential is already here: nothing to collect.
    return { state: 'ready', deviceCode: code,
             label: (await storedLabel()) ?? code };
  }

  return { state: 'waiting', deviceCode: code, message,
           ...(b.pairing_code ? { pairingCode: String(b.pairing_code) } : {}) };
}

/**
 * The office answered 401 to this device's key. Find out whether it knows this
 * installation at all, and let go of the key only if it plainly does not.
 *
 * ── WHY A 401 ON ITS OWN IS NOT ENOUGH ───────────────────────────────────────
 * A 401 says that whatever answered did not recognise the key. On 16 Nov that
 * was a second backend that had taken over the laptop's port, and a request
 * routed to the dashboard by mistake gets "Not authenticated." too. A key
 * cannot be collected twice, so throwing away a good one on a wrong answer
 * strands a tablet the office has already approved.
 *
 * So the device asks the claim endpoint, with its own install id and claim
 * secret, and lets go only when the office says it has never approved this
 * installation: UNKNOWN (never registered here, or the row was deleted) or
 * PENDING (registered here and still waiting). Either way the key it holds
 * cannot be one this office issued. That is a tablet built for a laptop that
 * now talks to the office -- the 0.3.0 APK had the laptop's address built in
 * -- and it goes to the join screen instead of failing every sync for ever.
 *
 * Anything else changes nothing: no answer, an error, or an office that knows
 * and approved this installation (the banner on the home screen tells IT to
 * look at it under Devices). A key the office has just issued for this
 * installation is collected here, since this is the only chance to.
 */
export async function recheckRefusedKey(): Promise<'rejoin' | 'kept'> {
  const r = await claim();
  if (!r.ok) return 'kept';
  const status = String(r.body?.status ?? '');
  if (status === 'UNKNOWN' || status === 'PENDING') {
    await leaveServer();
    // A PENDING answer carries the office's own code for this installation:
    // kept, so the join screen opens on it, and its first check fetches the
    // pairing code.
    await absorbClaim(r.body);
    return 'rejoin';
  }
  await absorbClaim(r.body);
  return 'kept';
}

/** Where this device stands, without asking the server. */
export async function joinState(): Promise<JoinState> {
  const token = await storedToken();
  if (token) {
    const code = (await storedCode()) ?? '';
    return { state: 'ready', deviceCode: code, label: (await storedLabel()) ?? code };
  }
  const code = await storedCode();
  if (code) {
    return { state: 'waiting', deviceCode: code,
             message: `Waiting to be allowed. Ask the office to approve ${code}.` };
  }
  return { state: 'unregistered' };
}

/** What the office has told this device to do about its position. */
export async function trackingSettings(): Promise<{ track: boolean; intervalS: number }> {
  const t = await get(TRACK_ENTRY);
  const i = await get(INTERVAL_ENTRY);
  return {
    // Default OFF, not on. When the device cannot tell what it was told, the
    // safer direction on a question about following people around is to stop.
    track: t === '1',
    intervalS: Math.max(30, Math.min(7200, Number(i) || 300)),
  };
}

export async function rememberTracking(track: boolean, intervalS: number): Promise<void> {
  await put(TRACK_ENTRY, track ? '1' : '0');
  await put(INTERVAL_ENTRY, String(Math.round(intervalS)));
}

/**
 * Forget the credential, keeping this installation's identity.
 *
 * Used when the server moves: the device collects again against the SAME row
 * in the office rather than appearing as a second device waiting for approval.
 *
 * DOES NOT touch captured records. A device being set up again still holds
 * handovers somebody signed, and throwing those away because a credential
 * changed would be the worst thing this app could do.
 */
export async function forget(): Promise<void> {
  for (const k of [TOKEN_ENTRY, LABEL_ENTRY]) {
    try { await SecureStore.deleteItemAsync(k); } catch { /* already gone */ }
  }
}

/**
 * Forget everything, including who this installation is.
 *
 * The device registers again as a NEW one and needs approving again. Kept
 * apart from `forget` because the two look the same from the outside and are
 * not: this one makes work for somebody in an office.
 */
export async function forgetEverything(): Promise<void> {
  for (const k of [TOKEN_ENTRY, LABEL_ENTRY, CODE_ENTRY, BASE_ENTRY,
                   INSTALL_ENTRY, SECRET_ENTRY, TRACK_ENTRY, INTERVAL_ENTRY,
                   REJOIN_ENTRY]) {
    try { await SecureStore.deleteItemAsync(k); } catch { /* already gone */ }
  }
}
