/**
 * A permission request that cannot hang.
 *
 * ── WHY ─────────────────────────────────────────────────────────────────────
 * On Android 11 and later, "Allow all the time" is not a dialog. Android
 * leaves the app and opens the Settings page for it, and the app's request is
 * answered only when that page hands control back. If Android rebuilds the
 * app's screen while the person is in Settings -- seen on the Lenovo TB336ZU,
 * Android 16, on 15 Dec 2026 -- the answer never arrives. The set-up screen's
 * Finish button waited on it and spun for ever, with no way forward.
 *
 * So the request is raced against two things that always happen: the app
 * coming back to the front after having left it, and a time limit. Either
 * one reads the permission as Android now holds it, which is the only answer
 * that matters anyway -- what the person chose in Settings.
 */

export type AppStateValue = 'active' | 'background' | 'inactive' | string;

export interface SettleDeps {
  /** Subscribe to the app's foreground/background changes; returns unsubscribe. */
  onAppState: (listener: (state: AppStateValue) => void) => () => void;
  /** Wait this long, in ms. */
  sleep: (ms: number) => Promise<void>;
}

export interface SettleOptions {
  /** After the app is back in front, wait this long for Android to settle. */
  backDelayMs?: number;
  /** Give up waiting on the request itself after this long. */
  limitMs?: number;
}

export async function settle<T>(
  request: () => Promise<T>,
  readNow: () => Promise<T>,
  deps: SettleDeps,
  opts: SettleOptions = {},
): Promise<T> {
  const backDelayMs = opts.backDelayMs ?? 800;
  const limitMs = opts.limitMs ?? 90_000;

  let done = false;
  let unsubscribe: () => void = () => undefined;

  const fromRequest = request().catch(() => readNow());

  // Came back from Settings: the request may never answer, so ask Android.
  const fromReturn = new Promise<T>((resolve) => {
    let left = false;
    unsubscribe = deps.onAppState((state) => {
      if (state !== 'active') { left = true; return; }
      if (!left || done) return;
      void deps.sleep(backDelayMs).then(() => (done ? undefined : readNow().then(resolve, () => undefined)));
    });
  });

  const fromLimit = deps.sleep(limitMs).then(() => readNow());

  try {
    return await Promise.race([fromRequest, fromReturn, fromLimit]);
  } finally {
    done = true;
    unsubscribe();
  }
}
