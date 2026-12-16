"use client";

/**
 * One tap, once a day, at the first sign-in.
 *
 * The pre-deployment sheet records what every machine is before the shift
 * begins. This records what the people are, which at a mine is the same kind
 * of fact — somebody who has not slept is a hazard in the way a machine with
 * soft brakes is a hazard, and both are knowable before the shift.
 *
 * FIVE FACES AND NOTHING ELSE. No labels, no shift, no explanation, and no
 * tooltip on hover either. The word survives in exactly one place: aria-label,
 * which never renders and is only what a screen reader announces. Without it
 * the five options are unnamed pictures — unusable by keyboard, silent to
 * anybody who cannot see them.
 *
 * WHAT WENT WITH THEM, so nobody has to rediscover it. The screen used to
 * promise that an answer would not touch somebody's pay, shift, attendance or
 * standing with their supervisor. That paragraph was not decoration — it is
 * the reason a person taps "Unwell" instead of "OK", and without it the
 * honest answer and the safe answer stop being the same answer. The server
 * still keeps every promise it made: no endpoint returns one named person's
 * answers, and counts below five in a group are withheld. The screen simply
 * no longer tells anybody that, so nobody answering it knows.
 *
 * STILL TRUE OF THIS SCREEN:
 *
 *   * It can be dismissed. A prompt that cannot be closed gets answered
 *     at random by somebody in a hurry, and a random answer is worse than a
 *     missing one because nothing marks it as noise. Dismissing asks again
 *     tomorrow, not later today.
 *
 *   * It does not ask who or why. One tap and it is gone. Anything longer
 *     gets dismissed by the second week, and then the data records who is
 *     patient rather than who is tired.
 */

import React, { useCallback, useEffect, useState } from "react";
import api from "@/lib/api";
import { useAuth } from "@/contexts/useAuth";

type Choice = { state: string; label: string };

/** The face for each answer, and the colour that goes with it. Deliberately
 *  not a red-to-green severity ramp: "Tired" is a rostering fact, not a
 *  failing grade, and colouring it like one is how a scale starts lying. */
const FACE: Record<string, { emoji: string; ring: string; bg: string }> = {
  FRESH:    { emoji: "😃", ring: "hover:ring-emerald-300", bg: "hover:bg-emerald-50" },
  OK:       { emoji: "🙂", ring: "hover:ring-sky-300",     bg: "hover:bg-sky-50" },
  TIRED:    { emoji: "😴", ring: "hover:ring-amber-300",   bg: "hover:bg-amber-50" },
  UNWELL:   { emoji: "🤒", ring: "hover:ring-rose-300",    bg: "hover:bg-rose-50" },
  STRESSED: { emoji: "😰", ring: "hover:ring-violet-300",  bg: "hover:bg-violet-50" },
};

/** Remember a dismissal for the rest of the day, in this browser only. The
 *  server is the authority on whether somebody has ANSWERED; this only stops
 *  the prompt reappearing on every navigation after they closed it. */
const SKIP_KEY = "checkin-skipped";

/** Where each spark flies and what colour it is. Fixed rather than random so
 *  the burst is the same every time -- a celebration that looks different on
 *  each tap reads as a glitch, and two people comparing screens should see the
 *  same thing. Twelve points on a circle, nudged so it is not a clock face. */
const SPARKS = [
  { dx:  0, dy: -46, delay: 0, colour: "#f59e0b" },
  { dx: 24, dy: -39, delay: 22, colour: "#10b981" },
  { dx: 41, dy: -21, delay: 44, colour: "#3b82f6" },
  { dx: 46, dy:   3, delay: 11, colour: "#f43f5e" },
  { dx: 38, dy:  26, delay: 33, colour: "#8b5cf6" },
  { dx: 19, dy:  42, delay: 0, colour: "#f59e0b" },
  { dx: -4, dy:  46, delay: 49, colour: "#10b981" },
  { dx:-26, dy:  38, delay: 16, colour: "#3b82f6" },
  { dx:-42, dy:  19, delay: 38, colour: "#f43f5e" },
  { dx:-46, dy:  -5, delay: 5, colour: "#8b5cf6" },
  { dx:-36, dy: -28, delay: 27, colour: "#f59e0b" },
  { dx:-17, dy: -43, delay: 46, colour: "#10b981" },
];

/** Scoped by class name rather than written as Tailwind arbitrary values,
 *  because keyframes cannot be expressed in utilities and a one-off animation
 *  does not earn a place in the shared config.
 *
 *  prefers-reduced-motion is honoured properly: the sparks are removed and the
 *  face simply appears. Something that pops, spins and throws confetti at
 *  somebody who has asked their machine to stop doing that is not a
 *  celebration, it is a problem. */
const CELEBRATION_CSS = `
@keyframes checkin-pop {
  0%   { transform: scale(0.3) rotate(0deg); opacity: 0; }
  55%  { transform: scale(1.22) rotate(0deg); opacity: 1; }
  75%  { transform: scale(0.95) rotate(0deg); }
  100% { transform: scale(1.08) rotate(0deg); opacity: 1; }
}
/* The reaction itself. It rocks and bounces rather than saying anything --
   a sentence at this moment reads as a receipt for data collected, which is
   the opposite of what the gesture is for. */
@keyframes checkin-rock {
  0%   { transform: scale(1.08) rotate(0deg)    translateY(0); }
  12%  { transform: scale(1.12) rotate(-13deg)  translateY(-5px); }
  26%  { transform: scale(1.08) rotate(11deg)   translateY(0); }
  40%  { transform: scale(1.12) rotate(-9deg)   translateY(-4px); }
  54%  { transform: scale(1.08) rotate(8deg)    translateY(0); }
  68%  { transform: scale(1.10) rotate(-5deg)   translateY(-2px); }
  84%  { transform: scale(1.08) rotate(3deg)    translateY(0); }
  100% { transform: scale(1.08) rotate(0deg)    translateY(0); }
}
@keyframes checkin-spark {
  0%   { transform: translate(0,0) scale(0.4); opacity: 0; }
  25%  { opacity: 1; }
  100% { transform: translate(var(--dx), var(--dy)) scale(0.9); opacity: 0; }
}
/* Pop in, then rock once. Two animations on one element, the second starting
   as the first ends, so the face never sits still between them.

   KEPT SHORT ON PURPOSE. This sits between somebody and the dashboard they
   signed in to open. A celebration they have to wait out stops being a
   reward for answering and becomes the toll for it -- and the second time
   that happens they learn to tap whatever closes it fastest. The whole
   thing is done in under a second: pop, one swing, gone. */
.checkin-cheer {
  animation: checkin-pop  340ms cubic-bezier(.34,1.56,.64,1) both,
             checkin-rock 440ms ease-in-out 340ms 1 both;
}
.checkin-spark {
  position: absolute; left: 50%; top: 50%;
  width: 7px; height: 7px; margin: -3.5px 0 0 -3.5px;
  border-radius: 9999px;
  animation: checkin-spark 620ms ease-out var(--d) both;
}
@media (prefers-reduced-motion: reduce) {
  .checkin-spark { display: none; }
  .checkin-cheer { animation: none; opacity: 1; transform: none; }
}
`;

export default function DailyCheckIn() {
  const user = useAuth((s) => s.user);
  const [open, setOpen]       = useState(false);
  const [choices, setChoices] = useState<Choice[]>([]);
  const [day, setDay]         = useState<string | null>(null);
  const [busy, setBusy]       = useState(false);
  const [chosen, setChosen]   = useState<string | null>(null);
  const [leaving, setLeaving] = useState(false);

  useEffect(() => {
    if (!user) return;
    // NEVER IN THE REPORT RENDERER. The scheduled Executive Summary is taken by
    // a headless browser signed in as a real employee; the prompt opened over
    // the page, took the export button's click, and the report failed every
    // retry on 13 and 16 Dec 2026. A browser driven by automation says so.
    try {
      if (navigator.webdriver || /HeadlessChrome/.test(navigator.userAgent)) return;
    } catch { /* no navigator: nothing to ask anyway */ }
    let gone = false;
    api.get("/checkin/mine").then((r) => {
      if (gone) return;
      const d = r.data;
      let skipped = false;
      try { skipped = window.localStorage.getItem(SKIP_KEY) === d.day; } catch { /* private window */ }
      setChoices(d.choices ?? []);
      setDay(d.day ?? null);
      // always_ask comes from the server, which hangs it off app_env — so it
      // is on while this is being built and off in production without anybody
      // having to remember to turn it off. A "Not now" is ignored under it
      // too, otherwise one dismissal would end the day's testing.
      if (d.always_ask) setOpen(true);
      else if (!d.answered && !skipped) setOpen(true);
    }).catch(() => { /* never block the dashboard over a check-in */ });
    return () => { gone = true; };
  }, [user]);

  const skip = useCallback(() => {
    // The server's day, not the browser clock: the two can disagree and a
    // disagreement would re-ask somebody who has already said not now.
    try { if (day) window.localStorage.setItem(SKIP_KEY, day); } catch { /* private window */ }
    setOpen(false);
  }, [day]);

  const answer = useCallback(async (state: string) => {
    setBusy(true);
    // The face goes up BEFORE the request comes back. A tap that does nothing
    // for 300ms gets tapped again, and the second tap lands on whichever
    // option has moved under the finger by then.
    setChosen(state);
    try {
      await api.post("/checkin", { state });
    } catch {
      // An unreachable server must never trap anybody: the celebration runs
      // and the dialog closes either way. A failed answer is not worth an
      // error message on a screen whose whole job is to take one second.
    } finally {
      setBusy(false);
      // Hold the celebration, then fade the whole dialog rather than cutting
      // it: a modal that vanishes on a frame reads as a crash, not an ending.
      // Face settles at 780ms. Start fading then; gone a little after a
      // second, which is about as long as a gesture like this can hold
      // somebody's patience when they came here to open a dashboard.
      window.setTimeout(() => setLeaving(true), 800);
      window.setTimeout(() => setOpen(false), 1150);
    }
  }, []);

  if (!open) return null;

  const first = (user?.name ?? "").trim().split(/\s+/)[0] ?? "";

  return (
    <div className={`fixed inset-0 z-[80] flex items-center justify-center bg-navy/30
                     backdrop-blur-[2px] px-4 transition-opacity duration-300
                     ${leaving ? "opacity-0" : "opacity-100"}`}
         role="dialog" aria-modal="true" aria-label="How are you today?">
      <div className={`w-full max-w-lg rounded-2xl bg-white shadow-xl ring-1 ring-slate-200
                       overflow-hidden transition-transform duration-300
                       ${leaving ? "scale-95" : "scale-100"}`}>
        <style>{CELEBRATION_CSS}</style>
        {chosen ? (
          // THE CELEBRATION. The face they picked comes back bigger, with a
          // ring of sparks thrown outward from behind it. Everything here is
          // CSS keyframes rather than a library: it runs once, for under two
          // seconds, and a dependency for that would outlive the animation by
          // several years.
          <div className="relative flex items-center justify-center px-7 py-14
                          overflow-hidden">
            <div className="relative h-[96px] w-[96px]">
              {SPARKS.map((sp, i) => (
                <span key={i} aria-hidden
                      className="checkin-spark"
                      style={{ "--dx": `${sp.dx}px`, "--dy": `${sp.dy}px`,
                               "--d": `${sp.delay}ms`,
                               background: sp.colour } as React.CSSProperties} />
              ))}
              <span className="checkin-cheer absolute inset-0 flex items-center
                               justify-center text-[70px] leading-none">
                {(FACE[chosen] ?? { emoji: "🙂" }).emoji}
              </span>
            </div>
          </div>
        ) : (
          <>
            {/* The question and nothing under it. The footer holds only
                "Not now" (the "Asked once a day" note was removed on request,
                11 Dec 2026). */}
            <div className="px-7 pt-7 pb-1 text-center">
              <h2 className="text-[19px] font-bold text-navy">
                {first ? `Good day, ${first}.` : "Good day."} How are you today?
              </h2>
            </div>

            {/* A grid, not a wrapping flex row: five at 88px plus gaps came to
                more than the dialog's inner width, so the fifth dropped onto a
                line of its own and the scale read as four options and an
                afterthought. Five equal columns at any width instead. */}
            <div className="grid grid-cols-5 gap-2 px-5 py-5">
              {choices.map((c) => {
                const f = FACE[c.state] ?? { emoji: "🙂", ring: "", bg: "" };
                return (
                  // NO title HERE, DELIBERATELY. title is what paints the
                  // little tooltip on hover, and the word is not wanted on
                  // screen in any form. aria-label is the other half of that
                  // pair and behaves nothing like it: it never renders, it is
                  // only what a screen reader announces. Dropping it too would
                  // leave five unnamed pictures that cannot be used without a
                  // mouse and say nothing to somebody who cannot see them.
                  <button key={c.state} type="button" disabled={busy}
                    onClick={() => void answer(c.state)}
                    aria-label={c.label}
                    className={`flex items-center justify-center rounded-xl
                                py-4 ring-1 ring-slate-200 transition
                                hover:scale-105 disabled:opacity-50
                                ${f.ring} ${f.bg}`}>
                    <span className="text-[34px] leading-none">{f.emoji}</span>
                  </button>
                );
              })}
            </div>

            {/* The paragraph that stood here promised the answer would not
                cost anybody their pay, their shift or a word from their
                supervisor. Removed on request for now. Worth remembering what
                it was doing: it is the reason somebody taps "Unwell" rather
                than "OK", and the server still keeps every promise it made --
                no endpoint returns a named person's answers, and counts below
                five in a group are withheld. The screen just no longer says
                so, so nobody reading it knows. */}
            <div className="flex items-center justify-center border-t border-slate-100
                            px-7 py-3">
              <button type="button" onClick={skip}
                className="text-[12px] font-semibold text-txt-muted hover:text-navy">
                Not now
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
