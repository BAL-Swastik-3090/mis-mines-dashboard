# How AMIRA turns lost chromium into rupees

Chromite mine (Kaliapani, Odisha). We reconcile ore along the chain and value
the gaps. Asking whether the money step is the right method.

---

## 1. What is being counted

Ore is weighed four or five times between the block model and the plant gate,
and every weighing disagrees slightly with the one before. A tonne is not the
unit that matters — what the business sells is the **chromium inside the
tonne** — so the reconciliation is done on contained chromium.

```
Net Chromium (MT Cr) = Ore Qty (MT, wet)
                     x (1 - Moisture%)        <- assays are dry basis,
                                                 weighbridges are wet
                     x Cr2O3%
                     x 104/152                <- Cr2O3 -> Cr, stoichiometric
                                                 (2x52) / (2x52 + 3x16)
                                               = 0.684211
```

The 104/152 is chemistry, not a tuning factor.

---

## 2. The loss at each stage

Two different rules, by column:

**Plain difference** — ROM, Plant Receipt, COB Stack, COB Plant Receipt:
```
Chromium Loss = Net Chromium (previous stage) - Net Chromium (this stage)
```

**Quality variance** — ROM Stack, Mines Despatch, COB Despatch. Here the
tonnage did not change in a way we trust, so we hold tonnage constant and let
only the assay move:
```
Chromium Loss = [ this stage's tonnage at the PREVIOUS stage's assay ]
              - [ this stage's tonnage at ITS OWN assay ]
```
This isolates metal that disappeared from metal that is merely still sitting in
a stockpile.

Sign is carried through. A stage that *gained* chromium (the next weighing
assayed higher) shows a **negative** loss, printed in brackets.

---

## 3. The money step — the part I want reviewed

Lost chromium is valued through **the ferro-chrome it would have become**, not
by a rupee-per-tonne-of-Cr rate:

```
Contribution Loss (Rs. Lacs)
    = ( Chromium Loss (MT Cr) / fecr_cr_content )   -> MT of HC FeCr not made
      x ( NSR - Variable Cost )                     -> contribution forgone
      / 100,000                                     -> expressed in Rs. Lacs
```

Current period (effective from Nov 2026, held in a dated table so past months
reproduce rather than being silently repriced):

| Term | Value | Meaning |
|---|---|---|
| `fecr_cr_content` | **0.60** | HC FeCr is 60% Cr, so 1 MT of metal needs 0.6 MT of Cr |
| `NSR` | **Rs 1,05,000 / MT FeCr** | net sales realisation |
| `Variable Cost` | **Rs 75,000 / MT FeCr** | |
| Contribution | **Rs 30,000 / MT FeCr** | NSR - variable cost |

It reduces to **Chromium Loss x 0.5 Lacs** (i.e. Rs 50,000 per MT of contained
Cr), but we deliberately keep the three terms rather than the collapsed
constant, so that when NSR moves it is visible which input changed.

---

## 4. Worked examples, from the live November 2026 screen

ORE chain (HG + MG + LG, excludes COB concentrate):

| Stage | Qty (MT) | Cr2O3 % | Moist % | Net Cr (MT) | Cr Loss (MT) | Contribution (Rs L) |
|---|---|---|---|---|---|---|
| Block Model | 19,528.99 | 46.13 | 10.67 | 5,506.45 | — | — |
| ROM | 19,528.99 | 44.94 | 10.67 | 5,364.17 | 142.28 | **71.14** |
| ROM Stack | 19,095.73 | 45.20 | 11.07 | 5,251.72 | (6.56) | **(3.28)** |
| Mines Despatch | 17,625.81 | 45.71 | 11.34 | 4,887.40 | (39.93) | **(19.97)** |
| Plant Receipt | 17,625.81 | 45.48 | 10.94 | 4,884.75 | 2.65 | **1.33** |
| | | | | | | **Ore chain net 49.22** |

COB chain (LG ore fed to the plant; concentrate followed to the plant gate):

| Stage | Qty (MT) | Cr2O3 % | Moist % | Net Cr (MT) | Cr Loss (MT) | Contribution (Rs L) |
|---|---|---|---|---|---|---|
| Feed — LG ore | 4,666.00 | 19.57 | 19.83 | 501.01 | — | — |
| Production — COB | 1,943.00 | 37.17 | 17.70 | 406.68 | 94.33 | *withheld* |
| COB Stack | 1,873.53 | 37.32 | 17.70 | 393.69 | 12.98 | *withheld* |
| COB Despatch | 1,849.94 | 36.54 | 17.10 | 383.42 | 5.32 | **2.66** |
| Plant Receipt | 1,849.94 | 35.90 | 16.84 | 377.88 | 5.53 | **2.77** |
| Tailings | 2,723.00 | 9.21 | 30.00 | 120.17 | 120.17 | **60.09** |

Two COB cells are suppressed at the business's request (Rs 47.16 L on
Production, Rs 6.49 L on COB Stack) — the chromium losses behind them are
unchanged and correct, only the money is hidden. The Tailings moisture of 30%
is a figure the mine stated, not a measurement; nothing in either database
holds one.

Note Production and Tailings are each measured against the Feed, so the COB
Contribution column must not be summed down.

---

## 5. What I am unsure about — please challenge these

1. **It assumes perfect smelter recovery.** Dividing Cr lost by 0.60 says every
   MT of contained Cr that reached the furnace would have ended up in metal.
   Real HC FeCr recovery is nearer 85–92%. If recovery belongs in the chain,
   the rate should be `x recovery / 0.6`, which would cut the figure by ~10%
   (Rs 50,000 -> ~Rs 45,000 per MT Cr).

2. **It assumes the smelter is ore-constrained.** Valuing the loss at full
   contribution says the furnace would have smelted the extra ore and sold the
   extra metal. If the plant is capacity- or demand-constrained, the marginal
   value of ore we failed to deliver is much lower, possibly zero.

3. **Contribution, not profit.** Fixed costs are excluded by design, so "Rs
   109 lacs lost" is contribution forgone, not cash out of the door. Is that
   the right frame for an operational scorecard, or should it be a cash
   measure?

4. **Negative losses become credits.** A stage that assays higher than the one
   before produces a negative contribution loss, which nets off real losses
   elsewhere. A measurement disagreement that happens to favour us reduces the
   reported cost. Is netting right, or should gains be reported separately?

5. **A quality variance is priced as if metal moved.** ROM Stack and Mines
   Despatch charge an assay disagreement, not material that physically left.
   Pricing a sampling difference at full contribution may overstate it.

6. **Moisture is a very heavy lever and is not always measured.** 1 percentage
   point of moisture on 17,626 MT at 45.5% Cr2O3 is about 55 MT of contained Cr
   — roughly Rs 27 lacs. Some moistures in the COB chain are imputed, and the
   Tailings 30% is a stated figure.

7. **One blended rate for all grades.** HG, MG and LG are valued identically
   per MT of contained Cr, and variable cost per MT FeCr is flat regardless of
   volume — no step costs, no grade-dependent smelting cost.

8. **No recoverability.** Material "lost" to stock is still ours and will be
   despatched later; tailings at 9.21% Cr2O3 may be reprocessable. Both are
   charged at full contribution as if gone forever.

9. **Possible double counting in the COB chain.** Tailings restates the plant's
   own loss by a second route, which is why the column cannot be summed — but
   it is still presented in the same row as losses that are additive.

**The question:** is "contribution forgone on the ferro-chrome that chromium
would have become" the right way to put a rupee on a reconciliation gap, or is
there a better-founded method?
