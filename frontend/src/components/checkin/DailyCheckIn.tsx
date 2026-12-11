"use client";

/**
 * One tap, once a day, at the first sign-in.
 *
 * The pre-deployment sheet records what every machine is before the shift
 * begins. This records what the people are, which at a mine is the same kind
 * of fact — somebody who has not slept is a hazard in the way a machine with
 * soft brakes is a hazard, and both are knowable before the shift.
 *
 * FIVE FACES AND NOTHING ELSE. No labels, no shift, no explanation. Asked for
 * deliberately, and it costs less than it looks: the words still reach hover
 * and screen readers through title and aria-label, so the control is named
 * even where it is not captioned.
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

export default function DailyCheckIn() {
  const user = useAuth((s) => s.user);
  const [open, setOpen]       = useState(false);
  const [choices, setChoices] = useState<Choice[]>([]);
  const [day, setDay]         = useState<string | null>(null);
  const [busy, setBusy]       = useState(false);
  const [done, setDone]       = useState<string | null>(null);

  useEffect(() => {
    if (!user) return;
    let gone = false;
    api.get("/checkin/mine").then((r) => {
      if (gone) return;
      const d = r.data;
      let skipped = false;
      try { skipped = window.localStorage.getItem(SKIP_KEY) === d.day; } catch { /* private window */ }
      setChoices(d.choices ?? []);
      setDay(d.day ?? null);
      if (!d.answered && !skipped) setOpen(true);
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
    try {
      const r = await api.post("/checkin", { state });
      setDone(r.data?.message ?? "Thanks.");
      window.setTimeout(() => setOpen(false), 2200);
    } catch {
      setOpen(false);     // an unreachable server must never trap anybody
    } finally {
      setBusy(false);
    }
  }, []);

  if (!open) return null;

  const first = (user?.name ?? "").trim().split(/\s+/)[0] ?? "";

  return (
    <div className="fixed inset-0 z-[80] flex items-center justify-center bg-navy/30
                    backdrop-blur-[2px] px-4"
         role="dialog" aria-modal="true" aria-label="How are you today?">
      <div className="w-full max-w-lg rounded-2xl bg-white shadow-xl ring-1 ring-slate-200
                      overflow-hidden">
        {done ? (
          <div className="px-7 py-10 text-center">
            <div className="text-4xl mb-3">🙏</div>
            <p className="text-[15px] font-semibold text-navy">{done}</p>
          </div>
        ) : (
          <>
            {/* The question and nothing under it. "Asked once a day" still
                sits in the footer, which is where somebody wondering whether
                this will interrupt them again goes looking. */}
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
                  // The word is gone from the face of the button but not from
                  // the button: title shows it on hover, aria-label is what a
                  // screen reader announces, and without them the control is
                  // an unnamed picture that cannot be used without a mouse or
                  // guessed at by anybody unsure which face means which.
                  <button key={c.state} type="button" disabled={busy}
                    onClick={() => void answer(c.state)}
                    title={c.label} aria-label={c.label}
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
            <div className="flex items-center justify-between border-t border-slate-100
                            px-7 py-3">
              <button type="button" onClick={skip}
                className="text-[12px] font-semibold text-txt-muted hover:text-navy">
                Not now
              </button>
              <span className="text-[11px] text-txt-light">
                Asked once a day
              </span>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
