"""Build the tablet APK on this machine, without an Expo cloud build.

  python scripts/build_local_apk.py          a RELEASE, for the office server
  python scripts/build_local_apk.py --dev    a laptop TEST build. Never publish one.

(from the mobile/ folder)

── A RELEASE UNLESS YOU SAY OTHERWISE (pre-VAPT review, 10 Dec 2026) ─────────
Since the cloud build quota ran out, this script IS the release path. It used
to default to the IT laptop's http address, and app.config.js allowed plain
http whenever no EAS profile was set, which is every build made here. So the
0.3.0 APK on the tablets had a laptop's address built in and would talk to
anything over cleartext. A VAPT tester reads that out of the APK in a minute.

Now the default is the build that gets published:
  - the address in eas.json's `production` profile, which must be https;
  - cleartext http refused by Android, and the "Server moved?" box left out
    of the app (both follow HOTO_BUILD_PROFILE, see app.config.js);
  - written to dist-apk/hoto-local.apk, as before.
A laptop test build has to be asked for with --dev. It takes the `trial-dev`
address from eas.json, allows http, keeps the server box, and is written to
dist-apk/hoto-local-dev.apk, so it can never be uploaded by mistake as the
release. HOTO_API still overrides the address in either mode, and a release
refuses one that is not https.

── THE APK IS CHECKED, NOT TRUSTED ─────────────────────────────────────────────
Gradle decides for itself what to rebuild, and it does not know that the
server address or the build mode changed: neither is a file it watches. A
release built straight after a test build could quietly reuse the test
build's JavaScript, with the laptop's address in it. So the JavaScript bundle
is always rebuilt, and afterwards the APK itself is opened and checked: the
manifest Android will read (no cleartext, no backup, no overlay permission,
not debuggable), the app config the app will read, and the address inside the
JavaScript. A build that fails any check is not copied to dist-apk.

── SIGNING, PATHS, TIME ───────────────────────────────────────────────────────
A release APK for arm64 tablets, signed with the Expo key when
mobile/credentials.json is present -- download it once with
`npx eas credentials -p android` -> trial-dev -> credentials.json -> Download --
so it installs over the app already on a tablet:  adb install -r <apk>.
Without that file it is signed with the debug key, and will NOT install over
the app on a tablet. The key and its passwords stay on this machine: git
ignores credentials.json and credentials/, and the passwords reach Gradle
through environment variables, never a command line or the log.

Needs JDK 17, the Android SDK (platform 35, build-tools 35.0.0, NDK
26.1.10909125, CMake 3.22.1), and `npx expo prebuild --platform android
--no-install` run once, with no HOTO_BUILD_PROFILE set. The defaults are the
IT laptop's paths; override with ANDROID_HOME, JAVA_HOME, GRADLE_ZIP and
HOTO_API. First build about 12 minutes, after that about 2.

Written 16 Nov 2026, when the Expo account had used its free Android builds
for the month.
"""
import argparse
import glob
import io
import json
import re
import os
import shutil
import subprocess
import sys
import time
import zipfile
from urllib.parse import urlsplit

MOBILE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANDROID = os.path.join(MOBILE, "android")
SDK = os.environ.get("ANDROID_HOME", r"D:\Android\Sdk")
JDK = os.environ.get("JAVA_HOME", r"C:\Program Files\Eclipse Adoptium\jdk-17.0.7.7-hotspot")
GRADLE_ZIP = os.environ.get("GRADLE_ZIP", "file\\:///D\\:/Android/gradle-8.10.2-all.zip")
OUT_DIR = os.path.join(MOBILE, "dist-apk")
LOG = os.path.join(OUT_DIR, "gradle-build.log")

ap = argparse.ArgumentParser(
    description="Build the HOTO tablet APK locally. A release unless --dev is given.")
ap.add_argument("--dev", action="store_true",
                help="a laptop test build: plain http allowed and the server can be "
                     "changed on the tablet. Never publish one.")
args = ap.parse_args()

# ── which build, for which server ───────────────────────────────────────────
# The profile names are the ones in eas.json and in app.config.js's
# TEST_PROFILES, so a local build and a cloud build of the same name come out
# the same.
PROFILE = "trial-dev" if args.dev else "production"
eas = json.load(io.open(os.path.join(MOBILE, "eas.json"), encoding="utf-8"))
eas_api = eas["build"][PROFILE]["env"]["EXPO_PUBLIC_HOTO_API"]
API = (os.environ.get("HOTO_API") or eas_api).strip().rstrip("/")
api_from = "HOTO_API" if os.environ.get("HOTO_API") else f"eas.json's {PROFILE} profile"
url = urlsplit(API)

if not args.dev:
    if url.scheme.lower() != "https" or not url.hostname:
        sys.exit(f"Refusing to build a release: the server address from {api_from} is "
                 "not an https address. A release talks to the office server over "
                 "https only. For a laptop test build, add --dev.")
    if API != eas["build"]["production"]["env"]["EXPO_PUBLIC_HOTO_API"].rstrip("/"):
        print("NOTE: HOTO_API is not the address in eas.json's production profile.",
              flush=True)
elif url.scheme.lower() not in ("http", "https") or not url.hostname:
    sys.exit(f"The server address from {api_from} is not an http(s) address.")

OUT = os.path.join(OUT_DIR, "hoto-local-dev.apk" if args.dev else "hoto-local.apk")
os.makedirs(OUT_DIR, exist_ok=True)

if not os.path.isdir(ANDROID):
    sys.exit("No android/ folder. Run `npx expo prebuild --platform android --no-install` first.")

if args.dev:
    # The laptop's address is not a secret and IT needs to see which one.
    print(f"TEST build for {API} -- http allowed, server box on. Never publish it.",
          flush=True)
else:
    # The release address is left out of the log: the mine asked that it stay
    # in the background, and build logs get pasted into chats.
    print(f"RELEASE for the office server (https, from {api_from})", flush=True)

env = dict(os.environ)
# app.config.js reads EAS_BUILD_PROFILE first. One left over in this shell
# must not decide what this build is.
env.pop("EAS_BUILD_PROFILE", None)
env.update({
    "ANDROID_HOME": SDK, "ANDROID_SDK_ROOT": SDK, "JAVA_HOME": JDK,
    "PATH": os.path.join(JDK, "bin") + os.pathsep + env.get("PATH", ""),
    "EXPO_PUBLIC_HOTO_API": API,
    # What app.config.js keys cleartext and the server box on. Read again by
    # expo-constants during this Gradle run, so the app config inside the APK
    # says the same thing as its manifest.
    "HOTO_BUILD_PROFILE": PROFILE,
    "NODE_ENV": "production",
})

# A failed build must not leave the last one's APK under this build's name.
if os.path.exists(OUT):
    os.remove(OUT)

# ── the version, from app.json ──────────────────────────────────────────────
# android/ was generated once by `expo prebuild`, which wrote the version into
# build.gradle and never again: every build since said 0.1.0, build 1, so the
# dashboard's app history could not tell them apart and a phone could not tell
# an update from a reinstall. app.json is where the version is raised; it is
# copied into build.gradle here, every build.
app_json = json.load(io.open(os.path.join(MOBILE, "app.json"), encoding="utf-8"))["expo"]
version_name = app_json["version"]
version_code = int(app_json["android"]["versionCode"])
gradle_file = os.path.join(ANDROID, "app", "build.gradle")
gradle = io.open(gradle_file, encoding="utf-8").read()
gradle = re.sub(r"versionCode \d+", f"versionCode {version_code}", gradle, count=1)
gradle = re.sub(r'versionName "[^"]*"', f'versionName "{version_name}"', gradle, count=1)
io.open(gradle_file, "w", encoding="utf-8").write(gradle)
print(f"version {version_name}, build {version_code}", flush=True)

# ── cleartext, in the manifest, every build ─────────────────────────────────
# Same reason as the version: prebuild wrote usesCleartextTraffic once, for
# whatever mode it was run in, and a --dev build followed by a release would
# otherwise ship the test build's answer. Set here to match this build.
def set_cleartext(manifest, allowed):
    """The manifest with <application>'s usesCleartextTraffic set, or None."""
    app_tag = re.search(r"<application\b[^>]*>", manifest)
    if not app_tag:
        return None
    value = "true" if allowed else "false"
    tag = app_tag.group(0)
    if "android:usesCleartextTraffic=" in tag:
        tag = re.sub(r'android:usesCleartextTraffic="[^"]*"',
                     f'android:usesCleartextTraffic="{value}"', tag)
    else:
        tag = tag.replace("<application", f'<application android:usesCleartextTraffic="{value}"', 1)
    return manifest[:app_tag.start()] + tag + manifest[app_tag.end():]


manifest_file = os.path.join(ANDROID, "app", "src", "main", "AndroidManifest.xml")
manifest = set_cleartext(io.open(manifest_file, encoding="utf-8").read(), args.dev)
if manifest is None:
    sys.exit(f"No <application> element in {manifest_file}. Run prebuild again.")
io.open(manifest_file, "w", encoding="utf-8").write(manifest)

with open(os.path.join(ANDROID, "local.properties"), "w") as f:
    f.write("sdk.dir=" + SDK.replace("\\", "\\\\") + "\n")

# ── over a VPN the defaults time out ────────────────────────────────────────
# The Gradle wrapper allows a 10 s connect and failed on its first download,
# so Gradle comes from a copy fetched and checksum-checked separately, and the
# library downloads get two minutes rather than the default.
wrapper = os.path.join(ANDROID, "gradle", "wrapper", "gradle-wrapper.properties")
lines = [l for l in io.open(wrapper, encoding="utf-8").read().splitlines()
         if not l.startswith(("distributionUrl=", "networkTimeout="))]
lines += ["distributionUrl=" + GRADLE_ZIP, "networkTimeout=120000"]
io.open(wrapper, "w", encoding="utf-8").write("\n".join(lines) + "\n")

props = os.path.join(ANDROID, "gradle.properties")
want = {
    "systemProp.org.gradle.internal.http.connectionTimeout": "120000",
    "systemProp.org.gradle.internal.http.socketTimeout": "120000",
    "systemProp.java.net.preferIPv4Stack": "true",
    # The tablets are arm64. Compiling for four CPU types (two of them only
    # for PC emulators) quadruples the native build for nothing.
    "reactNativeArchitectures": "arm64-v8a",
}
have = [l for l in io.open(props, encoding="utf-8").read().splitlines()
        if l.split("=", 1)[0] not in want]
io.open(props, "w", encoding="utf-8").write(
    "\n".join(have + [f"{k}={v}" for k, v in want.items()]) + "\n")

# ── signing ─────────────────────────────────────────────────────────────────
cred_path = os.path.join(MOBILE, "credentials.json")
signed_with = "the DEBUG key -- it will NOT install over the Expo-signed app"
if os.path.exists(cred_path):
    ks = json.load(open(cred_path))["android"]["keystore"]
    env.update({
        "ORG_GRADLE_PROJECT_android.injected.signing.store.file":
            os.path.join(MOBILE, ks["keystorePath"]),
        "ORG_GRADLE_PROJECT_android.injected.signing.store.password": ks["keystorePassword"],
        "ORG_GRADLE_PROJECT_android.injected.signing.key.alias": ks["keyAlias"],
        "ORG_GRADLE_PROJECT_android.injected.signing.key.password": ks["keyPassword"],
    })
    signed_with = "the Expo key (installs over the existing app)"

print(f"signing with {signed_with}", flush=True)
t0 = time.time()
with open(LOG, "w", encoding="utf-8") as log:
    # `--rerun` on the bundle task: see "THE APK IS CHECKED" above. Gradle
    # cannot see that the address or the mode changed, so it would otherwise
    # call the old bundle up to date. About a minute, every build.
    r = subprocess.run([os.path.join(ANDROID, "gradlew.bat"),
                        "--no-daemon", "--console=plain", "--no-parallel",
                        ":app:createBundleReleaseJsAndAssets", "--rerun",
                        "assembleRelease"],
                       cwd=ANDROID, env=env, stdout=log, stderr=subprocess.STDOUT)
print(f"gradle exit {r.returncode} after {round((time.time() - t0) / 60, 1)} min", flush=True)
apk = os.path.join(ANDROID, "app", "build", "outputs", "apk", "release", "app-release.apk")
if r.returncode != 0 or not os.path.exists(apk):
    print(f"build failed -- see {LOG}")
    sys.exit(1)


# ── what is actually in the APK ─────────────────────────────────────────────
def find_aapt2():
    """The newest aapt2 in the SDK's build-tools, which a build already needs."""
    for d in sorted(glob.glob(os.path.join(SDK, "build-tools", "*")), reverse=True):
        for name in ("aapt2.exe", "aapt2"):
            if os.path.isfile(os.path.join(d, name)):
                return os.path.join(d, name)
    return None


def application_attributes(dump):
    """<application>'s attributes from `aapt2 dump xmltree`, name -> value text.

    The lines look like
      E: application (line=24)
        A: http://schemas.android.com/apk/res/android:allowBackup(0x01010280)=false
    and the attributes end at the first child element."""
    attrs, inside = {}, False
    for line in dump.splitlines():
        s = line.strip()
        if s.startswith("E: "):
            if inside:
                break
            inside = s.startswith("E: application ")
            continue
        if inside and s.startswith("A: "):
            m = re.search(r":(\w+)\(0x[0-9a-fA-F]+\)=(.*)$", s)
            if m:
                attrs[m.group(1)] = m.group(2).strip()
    return attrs


def as_bool(v):
    """aapt2 prints a boolean as true/false; older tools as (type 0x12)0x0/0xffffffff."""
    if v is None:
        return None
    v = v.strip().lower()
    if v == "true" or v.endswith("0xffffffff"):
        return True
    if v == "false" or v.endswith(")0x0"):
        return False
    return None


def check_apk(path):
    problems = []
    aapt2 = find_aapt2()
    if not aapt2:
        problems.append(f"no aapt2 under {SDK}\\build-tools, so the manifest could not be read")
    else:
        d = subprocess.run([aapt2, "dump", "xmltree", "--file", "AndroidManifest.xml", path],
                           capture_output=True, text=True)
        if d.returncode != 0 or "E: application" not in d.stdout:
            problems.append("aapt2 could not read the manifest: " + (d.stderr or d.stdout)[:300])
        else:
            a = application_attributes(d.stdout)
            clear = as_bool(a.get("usesCleartextTraffic"))
            # Absent means refused: the app targets Android 9 or later.
            if args.dev and clear is not True:
                problems.append("the test build does not allow http, so it cannot reach a laptop")
            if not args.dev and clear is not False and "usesCleartextTraffic" in a:
                problems.append("the manifest allows cleartext http")
            if not args.dev and "networkSecurityConfig" in a:
                problems.append("the manifest has a network security config, which can allow "
                                "http again; this check cannot see inside it")
            if as_bool(a.get("allowBackup")) is not False:
                problems.append("the manifest allows Android backup (android/ predates "
                                "allowBackup: false -- run `npx expo prebuild --platform "
                                "android --no-install` again)")
            if as_bool(a.get("debuggable")) is True:
                problems.append("the APK is debuggable")
            if "SYSTEM_ALERT_WINDOW" in d.stdout:
                problems.append("the manifest asks for SYSTEM_ALERT_WINDOW (android/ predates "
                                "blocking it -- run `npx expo prebuild --platform android "
                                "--no-install` again)")
    try:
        with zipfile.ZipFile(path) as z:
            cfg = json.loads(z.read("assets/app.config").decode("utf-8"))
            js = z.read("assets/index.android.bundle")
    except (KeyError, ValueError, zipfile.BadZipFile) as e:
        problems.append(f"could not read the app config or the JavaScript in the APK ({e})")
    else:
        if (cfg.get("extra") or {}).get("testBuild") is not args.dev:
            problems.append("the app config inside the APK is for a "
                            + ("release" if args.dev else "TEST build"))
        if API.encode("utf-8") not in js:
            problems.append("the JavaScript in the APK was not built for this server "
                            "(left over from an earlier build?)")
    return problems


problems = check_apk(apk)
if problems:
    print("The APK failed its checks and was NOT copied to dist-apk:")
    for p in problems:
        print("  - " + p)
    sys.exit(1)

shutil.copy(apk, OUT)
print(f"APK: {OUT} ({os.path.getsize(OUT) / 1e6:.1f} MB), signed with {signed_with}")
print("checked: " + ("TEST build, http allowed" if args.dev else
                     "release, https only, no backup, no overlay permission"))
