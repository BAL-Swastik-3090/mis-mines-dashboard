"use client";

import { LABEL_CLASS } from "./tokens";

export type TaperStage = {
  id: string;
  label: string;
  /** The quantity at this point in the chain. Sets the band's thickness. */
  value: number;
};

const fmt = (n: number) =>
  n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/**
 * A chain of quantities drawn as a band whose THICKNESS is the quantity —
 * the AMIRA balance, ROM through to despatch, feed through to product.
 *
 * ── WHY A BAND AND NOT A BAR CHART ──────────────────────────────────────────
 * These stages are one quantity being followed, not five quantities being
 * compared. A bar chart says "here are five numbers"; a band that narrows says
 * "this is the same material, and it is getting smaller" — which is the actual
 * claim, and it makes the losses read as the gaps they are. Five even bars
 * hide a taper the way an even funnel hides a fivefold drop.
 *
 * ── THE DELTA LABELS SIT ON ONE BASELINE ────────────────────────────────────
 * The first version hung each loss under the band's own lower edge, so they
 * stepped down across the chart at five different heights. They read as
 * accidental — as though the label had landed wherever there was room. Put on
 * a single baseline they read as a row of related figures, which is what they
 * are. This is the whole fix; it is small and it changed how the chart feels.
 *
 * ── IT BECOMES A LIST ON A PHONE, IN CSS ────────────────────────────────────
 * Below about 600px the band is too shallow to hold a label and the stage
 * names collide. So the same figures render a second time as ranked rows, and
 * CSS — not JavaScript — chooses between them.
 *
 * That matters for two reasons. A JS resize handler re-rendering this on every
 * event restarted the animation continuously and had to be debounced, which is
 * a bug this version simply does not have. And the Executive Summary's export
 * resolves media queries through `window.matchMedia` as it walks the DOM, so a
 * CSS switch exports the variant the reader would actually have seen. A JS
 * switch would export whichever one React happened to have mounted.
 *
 * ── WHAT IT WILL NOT DO ─────────────────────────────────────────────────────
 * It draws the stages it is given, in order, and it does not compute the
 * losses from anything but those stages. The chain's arithmetic belongs to the
 * service that owns the balance — a chart that derives its own figures is a
 * second implementation of the balance waiting to disagree with the first.
 */
export default function TaperBand({
  stages,
  unit = "MT",
  className = "",
}: {
  /** Two or more. Order is the chain's order, not sorted. */
  stages: TaperStage[];
  unit?: string;
  className?: string;
}) {
  if (stages.length < 2) return null;

  const W = 1000, H = 300, padL = 12, padR = 12, padT = 46, padB = 52;
  const bandH = H - padT - padB;
  const max = Math.max(...stages.map((s) => s.value)) || 1;
  const x = (i: number) =>
    padL + (i * (W - padL - padR)) / (stages.length - 1);
  const top = (v: number) => padT + bandH - (v / max) * bandH;
  const base = padT + bandH;

  // Outline down the top edge, back along the baseline. The baseline is flat
  // because the chain has a floor, not because the shape is centred.
  const poly = [
    ...stages.map((s, i) => `${x(i)},${top(s.value)}`),
    `${x(stages.length - 1)},${base}`,
    `${padL},${base}`,
  ].join(" ");

  return (
    <div className={className}>
      {/* ── the band: anything above a phone ───────────────────────────── */}
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="hidden w-full sm:block"
        role="img"
        aria-label={`${stages[0].label} ${fmt(stages[0].value)} ${unit} through to ${stages[stages.length - 1].label} ${fmt(stages[stages.length - 1].value)} ${unit}`}
      >
        <polygon points={poly} fill="#1a2744" fillOpacity="0.09" stroke="none" />
        <polyline
          points={stages.map((s, i) => `${x(i)},${top(s.value)}`).join(" ")}
          fill="none"
          stroke="#1a2744"
          strokeWidth="1.5"
        />
        <line x1={padL} y1={base} x2={W - padR} y2={base} stroke="#d0d9e8" strokeWidth="1" />

        {stages.map((s, i) => {
          const anchor = i === 0 ? "start" : i === stages.length - 1 ? "end" : "middle";
          return (
            <g key={s.id}>
              <line
                x1={x(i)} y1={top(s.value)} x2={x(i)} y2={base}
                stroke="#d0d9e8" strokeWidth="1"
              />
              <text
                x={x(i)} y={padT - 24} textAnchor={anchor}
                fill="#6b7ea8" fontSize="13"
                fontFamily="var(--font-jetbrains), monospace"
                letterSpacing="2"
              >
                {s.label.toUpperCase()}
              </text>
              <text
                x={x(i)} y={padT - 6} textAnchor={anchor}
                fill="#0f1c35" fontSize="17" fontWeight="600"
                fontFamily="var(--font-jetbrains), monospace"
              >
                {fmt(s.value)}
              </text>
            </g>
          );
        })}

        {/* The deltas, all on one baseline — see the note above. */}
        {stages.slice(1).map((s, i) => {
          const d = s.value - stages[i].value;
          return (
            <text
              key={`d-${s.id}`}
              x={(x(i) + x(i + 1)) / 2}
              y={base + 26}
              textAnchor="middle"
              fill={d < 0 ? "#a07a07" : "#6b7ea8"}
              fontSize="14"
              fontFamily="var(--font-jetbrains), monospace"
            >
              {d < 0 ? "" : "+"}{fmt(d)}
            </text>
          );
        })}
      </svg>

      {/* ── the same figures as ranked rows: phone only ─────────────────── */}
      <ol className="sm:hidden">
        {stages.map((s, i) => (
          <li key={s.id} className="border-b border-border-light py-2.5 last:border-b-0">
            <div className="flex items-baseline justify-between gap-3">
              <span className={LABEL_CLASS}>{s.label}</span>
              <span className="font-jetbrains text-[13px] tabular-nums text-txt-primary">
                {fmt(s.value)}
              </span>
            </div>
            <div className="mt-1.5 h-1 bg-border-light">
              <div className="h-full bg-navy" style={{ width: `${(s.value / max) * 100}%` }} />
            </div>
            {i > 0 && (
              <span className="mt-1 block font-jetbrains text-[11px] tabular-nums text-gold-dark">
                {s.value - stages[i - 1].value < 0 ? "" : "+"}
                {fmt(s.value - stages[i - 1].value)} {unit}
              </span>
            )}
          </li>
        ))}
      </ol>
    </div>
  );
}
