# Bringing the KCM Excavator–Tipper / PM / Business-Plan dashboard into the platform

Source studied: `KCM_Excavator_Tipper_PM_Dashboard.html` (170 KB, 1,428 lines,
saved 9 Dec 2026). Platform checked against **dev** `192.168.10.30 / devappdb`
on 12 Dec 2026 — row counts below are dev counts.

---

## 1. What the HTML actually is

One self-contained file. No server, no database, no saved state. Everything is
recomputed in the browser from one `DEF` object, and the only way out is the
hand-rolled XLSX writer behind the **Save** button.

Five tabs:

| Tab | What it produces |
|---|---|
| **Overview** | Six KPIs, excavator deployment with matched tippers, 3-shift plan |
| **Tipper Requirement** | Fleet build-up: bucket → passes → loading time → haul/return by lead → trips/day → fleet required, per tipper make, plus a sensitivity curve against haul lead |
| **PM Calendar & Schedule** | A month calendar with PM assigned day by day, an equipment × day PM grid, and three PM scope checklists |
| **Business Plan** | Summary, Ore & OB sources, day-wise ore & OB, despatch plan, COB plan, shift-wise plan |
| **Assumptions** | Working-hours matrix, per-machine excavator matrix (bucket, fill, swell, eight cycle elements, utilisation, role), targets, tipper and haulage inputs, business-plan inputs |

It is a **planning model**, not a report. It answers "what should next month
look like", where the platform today mostly answers "what happened".

---

## 2. What we have already built

### 2.1 The arithmetic core — already ours, and it is the same model

`backend/app/services/productivity.py` carries exactly the model the HTML
uses: capacity per scoop = bucket × fill ÷ swell, and the same eight cycle
elements (`dig, lift, swing, lower, tilt, wait, unload, return`). The HTML's
`CYC` array and this module are the same workbook, one generation apart.

| Platform piece | Where | State in dev |
|---|---|---|
| `productivity_assumption` | migration 065 | **1 row** — fill 0.80, swell 1.00, 20 h/day, 3.0 t/Cum |
| `excavator_cycle` (per machine) | migration 065 | **0 rows** — the per-machine override exists and nobody has ever used it |
| `tipper_class` | migration 065 | 3 rows — NORMAL 15 t, BIG 23 t, a disabled 25 t test |
| `face_plan` | migration 065 | **9 rows, 25–26 Sep 2026 only** — used for two days, then dropped |
| `face_activity` | migration 066 | 8 activities incl. ORE, OB, REHANDLING, STACK_FEED |
| API | `routers/productivity.py` | 21 endpoints incl. `PUT /machines/{id}/bucket`, `PUT /machines/{id}/cycle`, face-plan CRUD and copy |
| UI | `CapacitySection.tsx` (1,724 lines) | Live page "Capacity" in the sidebar |

**So the engine is built and reachable; what is missing above it is the month.**
Today it plans one day at a time, by hand, and nobody filled it in.

### 2.2 Masters the HTML hardcodes that we already hold

| HTML hardcodes | We already have |
|---|---|
| `HOLIDAYS` — 26 dates for 2026 | `minehub.holiday` — **the same 26 rows**, same source ("Statement of Holidays dated 26-12-2025, signed by the CHRO"), with `kind` = PUBLIC / FESTIVAL / OPTIONAL and a `stops_work` flag |
| `DEF.exc` bucket sizes 0.65 / 1.5 / 0.9 / 2.0 / 1.0 | `asset.fitted_bucket_cum` and `asset.rated_bucket_cum` — **the same numbers**, on EX-2, EX-7, SANY-480, TATA-HITACHI-210/350/490 |
| Nine excavators | `oee_equip_master` — 10 active excavators; 8 of the 9 are the same machines |
| `MAN` / `PRIMA` fleets | `oee_equip_master` — 37 active tippers (27 MAN, 10 PRIMA) |
| Which machine digs ore, which digs OB | `oee_equip_exc_plan` (25 rows) + `services/equipment_plan.py` + `EquipmentPlanModal` — a month-by-month ORE/OB assignment the mine already maintains, already feeding LCM |

### 2.3 Plan tables the Business Plan tab would write into

| HTML tab | Table that already exists | Rows |
|---|---|---|
| Despatch Plan (day-wise) | `despatch_plan` — Balasore/Sukinda × CrFe/HG/MG/LG/COB/Lump per day | 245 |
| COB Plan (day-wise) | `cobp_plan` — avail hr, shutdown hr, feed rate, feed grade, recovery, concentrate and tailings qty | 275 |
| Shift-wise / shifting | `shifting_plan` — LG / TAILINGS / REHANDLING Cum per day | 183 |
| Reserve by grade | `mines_resource_reserve` — HG/MG/LG tonnes with Cr₂O₃ % | 6 |
| Entry screens and upload | `routers/plan_entry.py`, `services/plan_sheet.py`, `PlanEntrySection.tsx` | live, with template + upload + history |

These are the **destination**. The platform can already store a day-wise
despatch and COB plan; what it cannot do is *work one out*. Today somebody
types it in or uploads a sheet.

---

## 3. What has to be developed

Ordered by how much is genuinely new.

### 3.1 PM placement — much smaller than it first looked, because SAP PM is already in the feed

**Corrected 13 Dec 2026.** An earlier draft of this document called the PM
calendar an entirely new build. It is not. SAP's Plant Maintenance module runs
this today and we already receive it.

`sap_odata_api.mm_plant_maint_calibration` is misnamed — it is not calibration,
it is the **maintenance order / plan-call table**. 48,608 rows, carrying
`maintenance_plan`, `plan_call_no`, `maint_item`, `maint_item_text`,
`maint_strategy`, `basic_start_date`, `completion_date`, `equipment_no` and
`main_work_ctr`.

| Coverage | |
|---|---|
| Mines, plant 1200 | 9,523 calls across MINEAUTO / MINEMECH / MINEELEC / MINEINST, **168 distinct maintenance plans** |
| COB, plant 1210 | 1,482 calls across COBMECH / COBELECT / COBINSTR — the HTML's hardcoded 75-row `COBPM` array is a snapshot of exactly these |
| Owned excavators | 470-2: 149 calls, 470-7: 96, 370-5: 96, 370-4: 135, 220-8: 95 — hour-based plans ("ZAXIS-470-7 500 HRS", "1000HRS", "tooth point") |
| MAN tippers | 35 machines on "MINES MAN__ CLIT TASK" plans, **14.4 days average between calls** — the HTML's "MAN fortnightly" is a description of SAP, not an assumption |
| Completion | Nov 2026, plant 1200: 554 calls, 399 completed (72 %) |

`asset_maintenance_schedule` in our own schema (migration 004, 1 row) is a
second, empty copy of the same idea and should not become the source of truth.

**Three gaps, only one of which is development.**

1. **The feed stops at today.** Max `basic_start_date` over all 48,608 rows is
   4 Dec 2026, and `basic_start_date > current_date` returns zero rows. We
   receive orders already generated (types BA03 and PM05), not SAP's forward
   scheduling overview — IP24 / IP19 scheduled calls. Planning next month needs
   the future calls. **This is a sync request to the SAP team, not code.**
2. **The hired fleet is not in SAP PM at all.** SANY, TATA-490, both TATA-350s
   and the 210 have 0 rows in `zpm_equipment_master` and 0 PM calls. PRIMA has
   23 rows in the equipment master and **0 maintenance plans**. A large part of
   what the HTML's calendar schedules is machines SAP does not maintain —
   exactly the hired ones. Those need a PM register of our own, or a contract
   term that puts them in SAP.
3. **SAP schedules by machine, not by mine availability.** It knows an
   excavator is due at 500 engine hours. It does not know that taking 370-5
   down on a blasting day, or three PRIMA on one Sunday, costs the month its OB
   target.

So the build is a **placement layer**, not a PM system: read the due calls,
choose which day inside each due window the call lands on so the fleet can
still meet the plan, and surface the clash. Due dates, task lists, plan numbers
and the completion record stay SAP's — **including the HTML's three PM scope
checklists, which duplicate SAP task lists and must not be retyped into this
app.**

### 3.2 PM calendar and equipment-wise PM grid — new UI

Month calendar with per-day chips, a clickable day detail panel, and an
equipment × day matrix. Plus the three PM scope checklists (excavator / PRIMA /
MAN), which should be rows an engineer can edit, not markup.

### 3.3 Working-hours model — new

The HTML computes the month's available hours from: shifts, shift length, lost
hours per shift, blasting days × blasts × hours, holiday factors (national,
festival and optional each at their own fraction), Sunday shift count, the ore
production window, and weighbridge minutes per ore trip. The platform stores
**none** of this. `productivity_assumption.operating_hours` is a single flat
20.

### 3.4 Fleet sizing — new

`productivity.py` answers "is this face short of trucks or short of digging".
It does not answer "how many tippers of each make does the month need". That
needs: passes per tipper, loading time weighted by which excavator loads it,
haul and return by lead and loaded/empty speed, queue and spotting, mechanical
availability, PM cover, PRIMA-to-ore-first allocation, and the lead sensitivity
curve.

### 3.5 Ore and OB source register, bench-wise — new

The HTML carries nine ore source rows (East / West × LG / MG / HG, with tonnes,
Cr % and Fe %) and four OB sources broken into bench slices (`'66 → 62': 2170`
Cum) taken from DTM surveys of 23 Nov 2026.

We have `location` with the pit zones (East, West, North, North-West, …) and an
`rl_metres` column — **but every `rl_metres` is null and there is no bench
table at all**. `mines_resource_reserve` is a mine-level total by grade, not a
source list you can mine against. This is the single biggest data gap.

### 3.6 Monthly projection engine — new

Day-by-day ore and OB from the capacity model, with rain days, light days
(0.45 ore / 0.79 OB factors), dilution factors per side, LG dump, HG minimum
grade, and the running balance against the month's target.

### 3.7 Despatch plan builder — new (the table exists, the logic does not)

Truck ceiling per day, Cr/Fe aim window (2.00–2.20), Cr grade window 45–48,
Sukinda share, LG balance, COB carry and lot size, holiday despatch rule.
`despatch_plan` can hold the answer; nothing computes it.

### 3.8 COB plan with cost — partly new

`cobp_plan` holds the technical side already. It has **no cost columns** —
spares, consumables, labour, cess, hired excavator hours, loader hours,
dumpers, boulder — which the HTML's COB tab carries and prices.

### 3.9 COB PM schedule from SAP — already in the feed, just unread

The HTML hardcodes 75 SAP maintenance-plan rows (`"Rod Mill No 1 FORT M PLAN
MECH"`, work centres `COBMECH` / `COBELECT` / `COBINSTR`). They are real SAP
plans and they are **already in `mm_plant_maint_calibration`** — 1,482 calls
for plant 1210. Nothing in the platform reads them yet, but no new data is
needed: a query replaces the hardcoded array. See 3.1.

### 3.10 Saving a plan — new

The HTML's only output is an XLSX download. A plan that matters needs a saved
version, a revision trail and a plan-vs-actual comparison — which is what
`face_plan` was meant to be and what killed it after two days.

---

## 4. Numbers that disagree — these need a decision before any build

| Thing | HTML | Platform DB | Measured |
|---|---|---|---|
| MAN payload | 10 t | `tipper_class` NORMAL 15 t | 14.45 t median (weighbridge) |
| PRIMA payload | 20 t | `tipper_class` BIG 23 t | 16.77 t median (weighbridge) |
| MAN fleet | 14 | 27 active in master | — |
| PRIMA fleet | 14 | 10 active in master | 13 on Fleet Edge |
| Fill factor | 0.90 | 0.80 | — |
| Swell | 1.00 (100 %) | 1.00 | — |
| Working hours/day | 19.5 (3 × 6.5) | 20 flat | 10–13 h running (telematics) |
| Excavator cycle, dig | 40 s | 50 s | — |
| EX-350 count | 2 (EX350-1, EX350-2) | 2 in `oee_equip_master`, **1** in `asset` | — |

**Three naming systems for the same machines.** The HTML says `470-2A`,
`oee_equip_master` says `TATA-470(2)`, `asset` says `EX-2`. And `470-2A` /
`470-2B` are not two machines — they are one machine split between two
operations (70 % / 30 % of its hours). Any integration has to pick one identity
and map the rest; `oee_equip_master.name_shift_log` and `location_alias` are
the precedent for how this has been handled before.

---

## 5. Suggested order of work

1. **Masters and identity.** Map the nine HTML machines onto `asset` /
   `oee_equip_master`, fill the missing bucket sizes, settle the payload and
   fleet-count questions. Nothing else is trustworthy until this is done.
2. **Working-hours model.** A month's available hours, driven by the `holiday`
   table we already have plus shift, blasting and ore-window settings.
3. **Fleet sizing on top of `productivity.py`.** Reuse the cycle maths; add
   passes, lead, availability and the PRIMA-first allocation. Gives the Overview
   and Tipper Requirement tabs.
4. **PM placement.** Read the SAP calls we already receive; ask the SAP team
   for the forward schedule (IP24); add a PM register for the hired machines
   SAP does not cover; then the calendar and the equipment × day grid. The
   scheduling rules are ours, the plans are SAP's.
5. **Ore and OB source register.** Bench-level rows under `location`, fed from
   survey DTM. Unlocks the Business Plan tab.
6. **Monthly projection + despatch and COB builders**, writing into
   `despatch_plan`, `cobp_plan` and `shifting_plan` as a saved, revisioned plan.
7. **Plan vs actual**, against `prev_day_actual` and the weighbridge — the step
   that was missing when `face_plan` was abandoned.

Steps 1–3 are mostly connecting what exists. Steps 4–6 are real new
development.
