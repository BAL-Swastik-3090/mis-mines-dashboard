/**
 * Takes app.json and adds the things that must differ between a test build
 * and a real one.
 *
 * ── A TEST BUILD IS NAMED, NEVER ASSUMED (pre-VAPT review, 10 Dec 2026) ──────
 * The build profile comes from EAS_BUILD_PROFILE on an Expo cloud build, and
 * from HOTO_BUILD_PROFILE on this machine (scripts/build_local_apk.py sets it:
 * `production` by default, `trial-dev` with --dev). Only a profile named in
 * TEST_PROFILES is a test build. Anything else -- including no profile at all
 * -- is a release.
 *
 * It used to be the other way round: no profile meant "a developer on a
 * laptop", so cleartext was on. Since the cloud quota ran out every APK has
 * been built locally with no profile, so the 0.3.0 release allowed plain http
 * and had a laptop's address built in. A missing setting now fails safe.
 *
 * ── CLEARTEXT HTTP, FOR TESTING ONLY ─────────────────────────────────────────
 * Android 9 and later refuse plain http:// unless the app opts in. A tablet
 * being tested talks to a laptop on the office wifi over http, so a test build
 * has to allow it — and without this the app installs, looks fine, and every
 * single request fails with no explanation anybody can act on.
 *
 * A PRODUCTION BUILD MUST NOT ALLOW IT. These handovers carry operator names,
 * machine states and a device token that files records in the mine's name;
 * sending that over cleartext on a site wifi is not a thing to leave switched
 * on because it was convenient once during a trial. The `trial` profile — the
 * one that points at the real server over https — does not get it either.
 *
 * ── THE SERVER BOX GOES WITH IT ──────────────────────────────────────────────
 * `extra.testBuild` is the same answer, read by the app at runtime. It decides
 * whether "Server moved? (IT only)" exists at all (core/sync/enrolment.ts):
 * a release talks to the server it was built for and nothing else, because
 * that box let whoever held an unlocked tablet send its device key to any
 * address they typed.
 *
 * ── HARDENING, AND WHAT IS LEFT OUT ON PURPOSE ───────────────────────────────
 * app.json also turns Android backup off (`allowBackup: false`) and blocks
 * SYSTEM_ALERT_WINDOW, which the generated Android project asked for (React
 * Native's debug menu draws over other apps with it). A release has no debug
 * menu, and an app allowed to draw over others is a finding in itself. SecureStore's own exclusion
 * rules stay in place too: Android 12 and later copy app data between phones
 * even with backup off, and those rules are what keep the device key out of
 * that copy.
 *
 * NO CERTIFICATE PINNING, deliberately. The server's certificate is renewed
 * every year. A tablet pinned to this year's certificate stops talking to the
 * office the day it is replaced, and a tablet in a cab that cannot sync cannot
 * be sent the update that would fix it. Ordinary certificate checking against
 * Android's trusted authorities, with http refused, is what protects the
 * connection.
 *
 * scripts/build_local_apk.py checks the finished APK for all of the above.
 */

const TEST_PROFILES = ['trial-dev', 'development'];

module.exports = ({ config }) => {
  const profile = process.env.EAS_BUILD_PROFILE || process.env.HOTO_BUILD_PROFILE || undefined;
  const testBuild = profile !== undefined && TEST_PROFILES.includes(profile);

  return {
    ...config,
    plugins: [
      ...(config.plugins ?? []),
      ['expo-build-properties', {
        android: {
          usesCleartextTraffic: testBuild,
          // The tablets in the fleet are Android 10 and 11, so this is the
          // floor the mine actually has rather than the newest one Expo
          // defaults to.
          minSdkVersion: 24,
        },
      }],
    ],
    extra: {
      ...(config.extra ?? {}),
      // Readable at runtime, so the app can say which build somebody is
      // holding when a handover will not send — the first question anybody
      // asks, and otherwise unanswerable from the screen.
      buildProfile: profile ?? 'release',
      allowsCleartext: testBuild,
      testBuild,
    },
  };
};
