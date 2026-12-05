# End-to-End Quality — three consignments show no Mines Analysis

**Reported** 30 Oct 2026, against the Quality E2E screen (1–30 October,
64 consignments / 32 stacks).

**Symptom** Three rows render the Mines Analysis columns blank although SAP
holds the inspection results. One of the same rows also shows 13 trips where
the mine's own sheet shows 12.

**Finding** Both symptoms have one cause, and it is not missing data. Every
assay is present in `balcorpdb.pp_quality_inspection`. The pairing rule in
`_match_by_qty()` cannot attach them.

**Nothing has been changed.** This is a diagnosis with a proposed fix.

---

## 1. Where the data comes from — not Postgres

Worth settling first, because it was raised.

| | |
| --- | --- |
| This screen | `app/routers/quality_e2e.py` uses `Depends(get_db)` → **MySQL `balcorpdb`** |
| On branch `pg-odata-source-28-10-2026` (`a289123`) | **still** `get_db`. Its only three OData call sites are `services/oee.py:304`, `services/production.py:76`, `services/production.py:205` |

So the Mines Analysis is read from MySQL `pp_quality_inspection` on both
branches. The Postgres feed is not involved in this defect.

---

## 2. The rule that fails

`backend/app/services/quality_e2e.py`

```python
QTY_TOL = 0.05                                          # line 120

def _match_by_qty(groups, qty):                         # line 274
    """The consignment whose tonnage is this day's. Ambiguity yields nothing."""
    hits = [g for g in groups if abs(g["qty"] - qty) < QTY_TOL]
    return hits[0] if len(hits) == 1 else None
```

Called at line 349. `groups` comes from `_consign()` (line 253), which collapses
inspection lots into one group per distinct `(moisture, Cr2O3, FeO, Cr/Fe)`
tuple.

It therefore demands that **one single assay group equals the whole day's
despatch tonnage**. Two situations break that, and both occur in October.

---

## 3. Failure mode A — the lab split one consignment into two groups

### J263004592 → Jabamoyee, 28 Oct

115 lots are assayed for this stack, in three groups:

| assay group | lots | tonnes | Mois | Cr2O3 | FeO | Cr/Fe |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 102 | 1,209.33 | 14.50 | 43.77 | 21.62 | 1.78 |
| 2 | 12 | 140.71 | 13.20 | 44.15 | 22.99 | 1.69 |
| 3 | 1 | 11.98 | 12.80 | 43.90 | 23.30 | 1.66 |

Despatch for that day is **13 trips, 152.69 MT**.

```
140.71 + 11.98 = 152.69   exactly
     12 +    1 = 13 trips exactly
```

The thirteenth truck assayed differently, so the lab filed it as its own group.
No single group equals 152.69, so `_match_by_qty` returns `None` and the row
renders blank. Group 1 ties exactly to the 27 Oct Balasore consignment and that
row is correct.

### J263004510 → Jabamoyee, 24 Oct

Same shape. Despatch **16 trips, 190.17 MT**; groups of **178.28 (15 lots)** and
**11.89 (1 lot)**, which sum to 190.17 over 16 lots.

---

## 4. Failure mode B — two groups both inside the tolerance

### J263004510 → Balasore, 24 Oct

Despatch is **1 trip, 11.91 MT**. Two single-lot groups exist:

| group | tonnes | difference | Mois | Cr2O3 | FeO | Cr/Fe |
| --- | --- | --- | --- | --- | --- | --- |
| a | 11.91 | **0.00** | 10.95 | 45.93 | 21.19 | 1.9074 |
| b | 11.89 | 0.02 | 11.80 | 45.67 | 24.75 | 1.62 |

`QTY_TOL` is 0.05, so both qualify, `len(hits) == 2`, and the function returns
`None`. The correct answer is group **a** — it matches to the tonne, and it is
the one in the user's SAP screenshot (inspection lot 20000359118,
Moisture 10.950 / Cr2O3 45.9300 / FeO 21.190 / Cr/Fe 1.9074).

---

## 5. How widespread it is

All 64 consignments on the screen, 1–30 October:

| | count |
| --- | --- |
| Assay attached correctly | 56 |
| Blank because the lab has not assayed them yet — **correct behaviour** | 5 |
| Blank from failure mode A (groups that sum exactly) | **2** |
| Blank from failure mode B (two groups within tolerance) | **1** |

So **3 of 64** are wrongly blank, and all three are recoverable without
guessing.

The 5 correct blanks are 29–30 Oct consignments on stacks J263004644 and
J263004601 whose later trucks have no inspection lots yet. Those must keep
rendering blank.

---

## 6. Proposed fix

Confined to `_match_by_qty()`. Two changes, in this order.

**(a) Prefer the closest group instead of refusing a near-tie.**
When more than one group falls inside `QTY_TOL`, take the one with the smallest
absolute difference — but only if it is *strictly* closest. If two are equally
close, keep returning `None`; that is a genuine ambiguity.

**(b) When no single group matches, try combinations.**
Accept a combination only when **both** conditions hold exactly:

- the summed tonnage is within `QTY_TOL` of the day's despatch, **and**
- the summed lot count equals the day's trip count

Requiring the trip count as well as the tonnage is what makes this safe — it
leaves no room to assemble a plausible-looking wrong answer. Limit the search to
combinations of 2 and 3 groups; anything beyond that is not a lab split, and the
search should stay cheap.

When a combination is accepted, the row's assay is the **tonnage-weighted
average** across the combined groups, consistent with how `_consign()` already
weights within a group. For J263004592 → Jabamoyee that is 12 lots at 44.15 and
1 lot at 43.90, weighted by 140.71 and 11.98.

**What must not change:** a consignment with no assay at all, or with a genuinely
ambiguous one, must still render blank. The module's existing rule — *"MISSING
DATA STAYS MISSING … a zero here reads as 'the lab found none', which is a
different claim entirely"* — still holds.

---

## 7. How to verify a fix

Expected after the change, for 1–30 October:

| consignment | should become |
| --- | --- |
| 28 Oct J263004592 Jabamoyee, 13 trips 152.69 MT | filled, weighted across the 140.71 and 11.98 groups |
| 24 Oct J263004510 Jabamoyee, 16 trips 190.17 MT | filled, weighted across 178.28 and 11.89 |
| 24 Oct J263004510 Balasore, 1 trip 11.91 MT | filled with Mois 10.95 / Cr2O3 45.93 / FeO 21.19 / Cr/Fe 1.9074 |
| 29 Oct J263004644 Balasore, 48 trips | **still blank** — not assayed |
| 30 Oct J263004644 Jabamoyee, 21 trips | **still blank** — not assayed |
| 29 Oct J263004601 Jabamoyee, 10 trips | **still blank** — not assayed |
| The other 56 | unchanged |

The matched count should go from 56 to 59 out of 64, and no row that was
correct before should move.

---

## 8. A separate question for the mine — not a code issue

The same 28 Oct consignment shows **13 trips** on the dashboard and **12** on the
mine's stack sheet. SAP's gate record has 13 distinct deliveries, no duplicates.
The extra one is:

```
28-10-2026 12:43:34   delivery 830056079   vehicle OR04D3336   11.980 MT
```

Every other truck that day carries a delivery number between 830055962 and
830055979. This one is roughly a hundred out of sequence, raised separately —
which is also why the lab assayed it on its own and why failure mode A was
triggered.

`152.69 − 140.710 = 11.98`, and the mine's closing stock for the stack
(156.000 − 140.710 = 15.290) is calculated as though that load did not go.

**The dashboard is reporting SAP correctly.** Somebody at the mine should confirm
whether that load was despatched, or cancelled and re-raised, and the stack sheet
corrected accordingly.
