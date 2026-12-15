import { settle, type AppStateValue, type SettleDeps } from './settle';

function harness() {
  let listener: ((s: AppStateValue) => void) | null = null;
  const sleeps: { ms: number; resolve: () => void }[] = [];
  const deps: SettleDeps = {
    onAppState: (l) => { listener = l; return () => { listener = null; }; },
    sleep: (ms) => new Promise<void>((resolve) => { sleeps.push({ ms, resolve }); }),
  };
  const fire = (s: AppStateValue) => listener?.(s);
  const wake = (ms: number) => sleeps.filter((x) => x.ms === ms).forEach((x) => x.resolve());
  const tick = () => new Promise((r) => setImmediate(r));
  return { deps, fire, wake, tick, listening: () => listener !== null };
}

const never = <T,>() => new Promise<T>(() => undefined);

describe('settle', () => {
  it('returns the request answer when Android gives one', async () => {
    const h = harness();
    const r = await settle(async () => 'granted', async () => 'denied', h.deps);
    expect(r).toBe('granted');
    expect(h.listening()).toBe(false);
  });

  it('reads the permission when the app comes back from Settings and the request never answers', async () => {
    // The 15 Dec 2026 tablet: Finish spun for ever after "Allow all the time".
    const h = harness();
    let held = 'denied';
    const p = settle(never, async () => held, h.deps, { backDelayMs: 800 });
    h.fire('background');          // Android opened Settings
    held = 'granted';              // the person chose "Allow all the time"
    h.fire('active');              // and came back
    await h.tick();
    h.wake(800);
    await expect(p).resolves.toBe('granted');
    expect(h.listening()).toBe(false);
  });

  it('ignores an "active" that was not a return from somewhere else', async () => {
    const h = harness();
    let answered = false;
    const p = settle(never, async () => 'x', h.deps).then((v) => { answered = true; return v; });
    h.fire('active');
    await h.tick(); h.wake(800); await h.tick();
    expect(answered).toBe(false);
    h.wake(90_000);
    await expect(p).resolves.toBe('x');
  });

  it('gives up at the time limit and reads what Android holds', async () => {
    const h = harness();
    const p = settle(never, async () => 'denied', h.deps, { limitMs: 5 });
    h.wake(5);
    await expect(p).resolves.toBe('denied');
  });

  it('falls back to reading the permission when the request throws', async () => {
    const h = harness();
    const r = await settle(async () => { throw new Error('no activity'); },
                           async () => 'granted', h.deps);
    expect(r).toBe('granted');
  });
});
