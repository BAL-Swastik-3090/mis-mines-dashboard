"use client";

import { useEffect, useRef, useState } from "react";

/**
 * Counts a figure up to its value, and — much more importantly — guarantees it
 * ARRIVES there.
 *
 * ── THIS EXISTS BECAUSE OF A BUG THAT WOULD HAVE BEEN EMAILED ───────────────
 * `requestAnimationFrame` is throttled, and sometimes stopped outright, while
 * a tab or a pane is not being painted. A counter driven by rAF alone can be
 * left stranded part-way: in the prototype every figure on the screen froze at
 * exactly 89.8% — 8,390.22 of 9,340.96 MT, 474 of 528, 388 of 432 — and stayed
 * there, looking entirely plausible.
 *
 * The first fix was a timer that wrote the final value after the animation's
 * duration. It did not work, and the way it failed is the lesson: the timer
 * landed the right figure, then a single late throttled frame woke up, wrote
 * its own stale value over the top, and the loop never ran again. A fallback
 * that does not also STOP the thing it is covering for is not a fallback.
 *
 * So the timer sets `done`, and the frame callback checks `done` before it
 * writes anything.
 *
 * ── WHY THIS MATTERS MORE HERE THAN ON AN ORDINARY SITE ─────────────────────
 * The Executive Summary is exported by walking the live DOM and inlining what
 * it finds, and that export is emailed to nine department heads every morning.
 * A stranded counter is not a visual glitch in that path — it is a wrong
 * tonnage, sent out, over the mine's name, with nothing on the page to say it
 * is wrong. That is the whole reason the animation is allowed to exist at all.
 *
 * ── IT STARTS AT THE ANSWER ─────────────────────────────────────────────────
 * The initial state is the final value, not zero. If React never hydrates, if
 * the effect never runs, if the browser has no rAF at all, the page still
 * shows the correct figure. The animation is an enhancement applied to a
 * correct screen, never the thing that makes it correct.
 */
export default function useCountUp(to: number, ms = 1000): number {
  const [value, setValue] = useState(to);
  const doneRef = useRef(false);

  useEffect(() => {
    // Somebody who has asked for less motion gets the figure, immediately.
    const still =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (still || !Number.isFinite(to)) {
      setValue(to);
      return;
    }

    doneRef.current = false;
    let raf = 0;
    let start: number | null = null;

    const step = (t: number) => {
      // The guard. A late frame after the fallback has landed the figure must
      // not be allowed to write anything — see the note above.
      if (doneRef.current) return;
      if (start === null) start = t;
      const p = Math.min((t - start) / ms, 1);
      setValue(to * (1 - Math.pow(1 - p, 3)));
      if (p < 1) raf = requestAnimationFrame(step);
      else doneRef.current = true;
    };

    setValue(0);
    raf = requestAnimationFrame(step);

    // Lands the real figure whether or not the frames ever came, and closes
    // the loop behind it. The margin over `ms` is for a last slow frame.
    const timer = window.setTimeout(() => {
      doneRef.current = true;
      setValue(to);
    }, ms + 120);

    return () => {
      doneRef.current = true;
      cancelAnimationFrame(raf);
      window.clearTimeout(timer);
    };
  }, [to, ms]);

  return value;
}
