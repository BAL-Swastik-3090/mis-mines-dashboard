"use client";

/**
 * One tap, once a day, at the first sign-in.
 *
 * The pre-deployment sheet records what every machine is before the shift
 * begins. This records what the people are, which at a mine is the same kind
 * of fact — somebody who has not slept is a hazard in the way a machine with
 * soft brakes is a hazard, and both are knowable before the shift.
 *
 * DESIGN RULES THIS SCREEN KEEPS, each of which is the difference between
 * real data and a table full of OK:
 *
 *   * It can be dismissed. A prompt that cannot be closed gets answered
 *     at random by somebody in a hurry, and a random answer is worse than a
 *     missing one because nothing marks it as noise. Dismissing asks again
 *     tomorrow, not later today.
 *
 *   * It promises what happens next, in the prompt itself. Nobody says
 *     "Unwell" to a screen that might cost them the shift. If the promise
 *     is not on screen at the moment of answering, it is not believed.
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
  const [shift, setShift]     = useState<string | null>(null);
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
      setShift(d.shift ?? null);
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
            <div className="px-7 pt-7 pb-2 text-center">
              <h2 className="text-[19px] font-bold text-navy">
                {first ? `Good day, ${first}.` : "Good day."} How are you today?
              </h2>
              <p className="mt-1.5 text-[12.5px] text-txt-muted">
                {shift ? `Before your ${shift} shift. ` : ""}One tap, once a day.
              </p>
            </div>

            <div className="flex flex-wrap justify-center gap-2.5 px-6 py-5">
              {choices.map((c) => {
                const f = FACE[c.state] ?? { emoji: "🙂", ring: "", bg: "" };
                return (
                  <button key={c.state} type="button" disabled={busy}
                    onClick={() => void answer(c.state)}
                    className={`flex w-[88px] flex-col items-center gap-1.5 rounded-xl
                                px-2 py-3.5 ring-1 ring-slate-200 transition
                                disabled:opacity-50 ${f.ring} ${f.bg}`}>
                    <span className="text-[30px] leading-none">{f.emoji}</span>
                    <span className="text-[12px] font-semibold text-navy">{c.label}</span>
                  </button>
                );
              })}
            </div>

            {/* THE PROMISE. Not a footnote — the reason the answer above it is
                worth anything. Nobody taps "Unwell" at a screen that might
                cost them the shift, so the screen has to say it will not. */}
            <div className="border-t border-slate-100 bg-slate-50/70 px-7 py-3.5">
              <p className="text-[11.5px] leading-relaxed text-txt-muted">
                This is for your safety, not your record. Nobody sees your
                answer against your name, it never affects your pay, your shift
                or your attendance, and it is not shown to your supervisor.
              </p>
            </div>

            <div className="flex items-center justify-between px-7 py-3">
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
