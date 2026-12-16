# Kaliapani HOTO — what changed in each version

The dashboard's **HOTO → App** page keeps the same history with each uploaded
APK. Paste a version's section below into "What changed in this version" when
publishing it.

Each new version needs a higher build: raise `version` and `android.versionCode`
in `app.json` before building (`python scripts/build_local_apk.py` copies them
into the Android build). That script builds the release. A test build for a
laptop needs `--dev`, comes out as `hoto-local-dev.apk`, and is never published.

## 0.4.1 (build 5) — 15 December 2026

- Set-up no longer gets stuck after allowing location. When Android sends you to Settings for "Allow all the time", the app now picks up your choice as soon as you come back, instead of waiting for ever on a spinning Finish button
- The device's position reaches the office straight away on set-up and each time the app opens, instead of five minutes later at the earliest
- The position is now reported every 5 minutes even when the device is not moving. It used to need 25 metres of movement too, so a tablet parked in a cab or on a desk sent nothing
- The set-up screen says to set the app's battery use to Unrestricted on Xiaomi, Redmi, realme and Oppo phones, which otherwise stop it in the background

## 0.4.0 (build 4) — 10 December 2026

- Works from anywhere: the tablet sends on mine Wi-Fi, office Wi-Fi or mobile data, with the office server built in
- The server's address is no longer shown anywhere in the app. The Sending screen says only "The office server"
- The app talks only to the office server, and only over a secure connection. "Server moved? (IT only)" on the Sending screen and "Server settings (IT only)" on the set-up screen are gone, so nobody can point a tablet at another server
- A tablet that IT had pointed at a test server asks the office to allow it once after this update, and says why. Handovers already on it are kept, and are sent as soon as it is allowed
- A tablet the office has never allowed goes to the set-up screen instead of failing every send on the home screen
- Positions waiting on a tablet the office did not accept are kept until it is accepted. They used to be thrown away
- The app's data is no longer included in Android backups, and the app no longer asks to draw over other apps
- "Cannot reach the office server" now says to check Wi-Fi or mobile data, instead of naming an address
- Settings no longer has an "Office server" row; its IT link is now "Sending and waiting"
- The office's new handover checklist (tyre mounted or track chain mounted) reaches the tablet with the next sync. No update is needed for that

## 0.3.0 (build 3) — 16 November 2026

- Updates from the office: when the office adds or removes an operator or a machine, or changes a checklist, the tablet says so
- A bell at the top of every screen with the number of new updates, an entry in the menu, and a line on the home screen
- An Android notification for each batch of updates (the tablet asks once whether it may show notifications)
- The Updates screen lists them by day, says what each one means for a handover, and has Check now
- The tablet checks the office's lists every 10 minutes while open (was 30), and every 30 minutes in the background
- All of it in Hindi, Odia and Bengali

## 0.2.0 (build 2) — 16 November 2026

- Terms of use shown before first use, with a summary in Hindi, Odia and Bengali
- The app in Hindi, Odia and Bengali; language chip in the header
- A menu (☰) on every screen: home, start a handover, history, sending, guide, language, settings
- Settings: language, the remembered supervisor and Forget, this tablet's details
- Guide (?) on every screen: what the screen is for and the five steps of a handover
- Discard an unfinished handover, with a reason
- The supervisor filling in handovers is remembered for the next one (12 hours)
- Header buttons now answer a finger press (they missed most presses before)
- Photographs kept where Android cannot clear them before they are sent
- Setting up a phone asks whose it is (own phone or company tablet); name required, employee number optional
- A new device shows a pairing code the office types to allow it
- Balasore Alloys logo in the header, menu, terms and settings

## 0.1.0 (build 1) — November 2026

- First trial version: machine, people, walk-round checks, readings and confirm; sending to the office in the background; history of handovers done on the tablet
