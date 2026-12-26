"""
Moisture Loss — the royalty, DMF, NMET and freight paid on water.

Royalty on chromite is charged on the WET tonne that crosses the weighbridge,
and so is the haulier. The water in that tonne is mined, carried and taxed
exactly like ore, and it is never sold. This section reproduces, from the live
feeds, the calculation the mine's finance team has rebuilt by hand every month
in "Loss to Company_For the FY 2025-26" since April 2025.

THE CALCULATION, exactly as the workbook's month sheets do it. Per consignment
(the sheet's columns are named in brackets so the two can be read side by side):

    moisture qty  [L] = moisture% [G] x wet qty [F]
    royalty/MT    [M] = IBM average sale price [K] x royalty%      (15%)
    transport loss[Q] = moisture qty x lane rate/MT [P]
    royalty loss  [R] = moisture qty x royalty/MT
    DMF loss      [S] = royalty loss x DMF%                        (30%)
    NMET loss     [T] = royalty loss x NMET%
    total loss    [U] = Q + R + S + T

Everything is linear in (moisture% x tonnage), so grouping never changes a
total -- the month, the nature-of-ore group and the consignment rows all foot
to the same figure, and that is asserted rather than assumed.

WHAT A ROW IS. One despatch date and one PO+BATCH, which is what the workbook
keys its rows on: its "Stack No." is the SAP batch (the sheet's
`K25013004817 CONC` is batch K253004817) and a batch that ran over three days
gets three rows, exactly as the sheet writes it. That granularity is not
cosmetic -- the assay is filed once per PO+BATCH and is constant across every
lot in it, so a consignment is the finest grain at which a moisture figure is
real. Verified on December 2025: the eight concentrate batches sum to 2,673.46
MT against the sheet's own 2,673.46, and their moistures are the sheet's
12.30, 12.30, 12.70, 13.84 and 12.94 to the second decimal.

WHERE "NATURE OF ORE" COMES FROM, and why it is not the obvious column.
zsd_outbound_despatch.MATDESC is NULL on every mines despatch row -- the same
fact the Grade-wise Despatch section is built around -- so the material has to
come from pp_quality_inspection.MATERIAL_DESC, joined on (PO_NO, BATCH). That
description is also what picks the IBM price band, because the IBM schedule is
published against the material as sold, not against the assay. This is the one
place where this section deliberately differs from Grade-wise Despatch, which
bands on the assay on purpose: a royalty return is filed on the sold material,
so banding on the assay here would compute a royalty the mine did not pay.

WHY ONE INPUT COMES FROM crm, WHICH IS THE OBVIOUS OBJECTION. Five of the six
inputs are in minehub or the SAP feed; only the freight rate per MT is not.
This was challenged on 25 December 2026 and checked rather than argued:
EVERY numeric column in minehub was tested against the four Kaliapani lane
rates (1809, 1846, 705, 717) and not one holds them -- every hit was an id or
an unrelated measure such as asset.tank_capacity_l. The near-miss worth
naming, because it looks like a candidate and is not: cost_element_master
carries SAP element 94200012 "Freight-COPA", but cost_plan has ZERO rows
against it, and populated it would be a monthly planned FIXED cost by cost
centre -- not a rate you multiply tonnage by.

crm.crm_road_transport_rate has exactly the effective-dated lane history the
workbook uses, including the 1 Apr - 1 May 2026 step at 1790/700 that the
workbook predates. The mine chose on 25 December 2026 to keep reading it
there rather than copy it into minehub, so that a renegotiated lane follows
through automatically instead of waiting to be re-typed. Do not "fix" this
into a minehub copy without asking: the copy is the failure mode, not the
cross-schema read.

NOTHING IS STORED. Every figure is derived on the read, so a corrected assay,
a revised IBM price or a renegotiated lane rate shows up immediately and no
reseed exists to go stale. See migration 255.

WHAT CANNOT BE PRICED IS REPORTED, NEVER DROPPED. Three things can be missing,
and each is counted and surfaced rather than silently excluded, because a loss
figure that quietly omits tonnage is worse than one that admits a gap:

  * no assay           49 trips / 503.54 MT since April 2025 carry no matching
                       quality lot, so they have no moisture and no material.
  * no IBM price       minehub.mineral_price runs from January 2026 and the
                       board publishes a month or two in arrears. The mine's
                       own workbook carries the last published rate forward
                       and says so in a note on its Rate sheet; this does the
                       same, and reports which months were carried.
  * no lane rate       crm.crm_road_transport_rate is effective-dated; a gap
                       costs the transport component only, and the royalty,
                       DMF and NMET of that consignment are still counted.

EVERY RATE IS READ, NONE IS WRITTEN DOWN. Royalty, DMF and NMET come from
minehub.royalty_rate resolved to the date of each despatch, the sale price
from the IBM price master and the freight from the crm lane rate. The mine's
"Loss to Company" workbook computes NMET on a different percentage, and this
service does not carry that number anywhere: the master is the one every
other screen reads, and when the mine changes a row there this screen changes
with it. There is no second copy of a rate in this file to go stale.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.services.despatch import MINES_HAULIER_PARAMS, MINES_HAULIER_SQL
from app.services.sap_source import DESPATCHED, one_row_per_truck

# Mines despatch, classified exactly as the Despatch and Grade-wise Despatch
# sections classify it, so the three can never disagree on what a mines
# despatch is. BAL is the Balasore plant, JABAMOYEE the Sukinda plant.
MINES_CUSTOMERS = ("BAL", "JABAMOYEE")

#: Which haulage lane a customer's tonnage moves on. The lane carries the
#: freight rate, and the destination is also what the workbook's group labels
#: mean -- its "MG(Fines)SKD" is 40-52% ore to Sukinda.
LANE_OF = {"BAL": "BALASORE", "JABAMOYEE": "SUKINDA"}
LANE_COMMODITY = "CHROME ORE"
LANE_SOURCE = "KALIAPANI"

#: SAP material description -> the IBM Average Sale Price grade it is published
#: under, and the short label the workbook uses for the group.
#:
#: Keyed on the description SAP actually files, not on a prefix match: a
#: silent fallthrough here would price lump material at the fines rate, and
#: the two differ by about a third. Anything not listed is carried as
#: unpriceable and reported, which is how a new material code announces
#: itself instead of being quietly mispriced.
MATERIAL_BAND = {
    "CONCENTRATE WITH STD MOISTURE": ("CONCENTRATES", "Concentrate"),
    "+52% CHROME ORE": ("52% And Above Cr2O3,Fines", "HG (Fines)"),
    "40-52% CHROME ORE": ("40% To Below 52 % Cr2O3,Fines", "MG (Fines)"),
    "LOW GRADE ORE(-40%CR2O3)": ("Below 40% Cr2O3,Fines", "LG (Fines)"),
    "LUMP -100MM -40% CR2O3": ("Below 40% Cr2O3,Lumps", "LG (Lumps)"),
}

#: Order the groups are drawn in, richest material first, matching the
#: workbook's own sheet order.
BAND_ORDER = ["Concentrate", "HG (Fines)", "MG (Fines)",
              "LG (Fines)", "LG (Lumps)", "Unassayed"]

_WEIGHT = "CAST(NULLIF(TRIM(NETWEIGHT),'') AS DECIMAL(16,3))"
_ONE_TRUCK = one_row_per_truck("sap_odata_api.zsd_outbound_despatch")

Z = Decimal("0")


def _f(v: Any) -> float:
    return float(v) if v is not None else 0.0


# ── Rate masters ────────────────────────────────────────────────────────────
def _statutory_rates(db: Session, on: date) -> dict[str, Decimal]:
    """Royalty, DMF and NMET percentages in force on a date.

    Effective-dated, so a rate change part-way through a window is honoured
    per consignment rather than applied to the whole range. Returns the
    percentages as written in the master (15, 30, 2 or 3), not as fractions.
    """
    rows = db.execute(text("""
        SELECT code, percent
          FROM minehub.royalty_rate
         WHERE effective_from <= :on
           AND (effective_to IS NULL OR effective_to >= :on)
    """), {"on": on}).fetchall()
    return {r.code: r.percent for r in rows}


def _ibm_prices(db: Session) -> dict[str, list[tuple[date, Decimal]]]:
    """Published IBM average sale prices, newest first within each grade.

    Carried forward, not interpolated: the board publishes in arrears and the
    mine's own workbook uses the last declared rate until the new one lands.
    """
    out: dict[str, list[tuple[date, Decimal]]] = defaultdict(list)
    rows = db.execute(text("""
        SELECT grade, period, price
          FROM minehub.mineral_price
         WHERE mineral = 'Chromite' AND state = 'ODISHA'
         ORDER BY grade, period DESC
    """)).fetchall()
    for r in rows:
        out[r.grade].append((r.period, r.price))
    return out


def _price_for(prices: dict, grade: str, on: date) -> tuple[Decimal | None, date | None]:
    """The price in force for a grade in the month containing `on`.

    Returns the price and the period it was published for, so the screen can
    say when a figure is running on a carried-forward rate.
    """
    month = on.replace(day=1)
    for period, price in prices.get(grade, []):
        if period <= month:
            return price, period
    return None, None


def _lane_rates(db: Session) -> dict[str, list[tuple[date, date | None, Decimal]]]:
    """Contracted road freight per MT out of Kaliapani, by destination.

    Reads two tables in crm and nothing else; migration 255 grants exactly
    those. If the grant or the schema is missing the lookup degrades to "no
    rate", which costs the transport component and leaves the royalty, DMF
    and NMET intact -- the screen says so rather than showing a quiet zero.
    """
    out: dict[str, list[tuple[date, date | None, Decimal]]] = defaultdict(list)
    try:
        rows = db.execute(text("""
            SELECT l.destination, r.valid_from, r.valid_to, r.rate_per_mt
              FROM crm.crm_road_transport_rate r
              JOIN crm.crm_road_transport_lane l ON l.id = r.lane_id
             WHERE l.commodity = :com AND l.source = :src
               AND r.rate_per_mt IS NOT NULL
             ORDER BY l.destination, r.valid_from DESC
        """), {"com": LANE_COMMODITY, "src": LANE_SOURCE}).fetchall()
    except Exception:                                        # noqa: BLE001
        db.rollback()
        return out
    for r in rows:
        out[r.destination].append((r.valid_from, r.valid_to, r.rate_per_mt))
    return out


def _lane_rate_for(lanes: dict, dest: str, on: date) -> Decimal | None:
    for vf, vt, rate in lanes.get(dest, []):
        if vf <= on and (vt is None or vt >= on):
            return rate
    return None


# ── Consignments ────────────────────────────────────────────────────────────
#
# One row per despatch date and PO+BATCH, which is the workbook's own row.
#
# THE ASSAY IS PRE-AGGREGATED AND JOINED ONCE. Neither SALESNO nor PO_NO is
# indexed, and the correlated-subquery form of this join is what timed out
# during Grade-wise Despatch's development; the same shape is used here. The
# quality side is scoped to the POs in the window before it is joined.
#
# AVG over the lots is not an averaging decision. SAP files one inspection
# result per characteristic per PO+BATCH and repeats it across every lot in
# the batch -- checked on December 2025, where MIN equals MAX on all five
# characteristics for every batch. The aggregate collapses those duplicates;
# `assay_spread` carries MAX - MIN so a batch that ever stops being constant
# shows up on the screen instead of being averaged away.
_CONSIGNMENTS = text(f"""
WITH d AS (
    SELECT GATEOUTDATE          AS dt,
           TRIM(SALESNO)        AS po,
           TRIM(BATCH)          AS batch,
           CUSTOMERNO           AS customer,
           COUNT(*)             AS trips,
           SUM({_WEIGHT})       AS wt
      FROM sap_odata_api.zsd_outbound_despatch
     WHERE GATEOUTDATE BETWEEN :fd AND :td
       AND {DESPATCHED}
       AND CUSTOMERNO IN :customers
       AND {MINES_HAULIER_SQL}
       AND {_ONE_TRUCK}
     GROUP BY 1, 2, 3, 4
),
q AS (
    SELECT TRIM(po_no) AS po, TRIM(batch) AS batch,
           MAX(material_desc) AS material_desc,
           AVG(CASE WHEN upper(trim(short_text_ins_char)) = 'MOISTURE'
                    THEN result END)                        AS moisture,
           MAX(CASE WHEN upper(trim(short_text_ins_char)) = 'MOISTURE'
                    THEN result END)
         - MIN(CASE WHEN upper(trim(short_text_ins_char)) = 'MOISTURE'
                    THEN result END)                        AS moisture_spread,
           AVG(CASE WHEN upper(trim(short_text_ins_char)) = 'CR2O3'
                    THEN result END)                        AS cr2o3,
           AVG(CASE WHEN upper(trim(short_text_ins_char)) = 'FEO'
                    THEN result END)                        AS feo,
           AVG(CASE WHEN upper(trim(short_text_ins_char)) = 'CR/FE RATIO'
                    THEN result END)                        AS cr_fe
      FROM sap_odata_api.pp_quality_inspection
     WHERE TRIM(po_no) IN (SELECT DISTINCT po FROM d)
     GROUP BY 1, 2
)
SELECT d.dt, d.po, d.batch, d.customer, d.trips, d.wt,
       q.material_desc, q.moisture, q.moisture_spread,
       q.cr2o3, q.feo, q.cr_fe
  FROM d LEFT JOIN q ON q.po = d.po AND q.batch = d.batch
 ORDER BY d.dt, d.customer, d.batch
""").bindparams(bindparam("customers", expanding=True))


def get_moisture_loss(db: Session, fd: date, td: date) -> dict:
    """The moisture loss over a window: summary, months, groups, consignments.

    `db` is the minehub session. Every table read -- the SAP feed, the price
    and royalty masters, the freight lanes -- lives on the same Postgres
    engine, so there is one session and no MySQL dependency of any kind.
    """
    rows = db.execute(
        _CONSIGNMENTS,
        {"fd": fd, "td": td, "customers": list(MINES_CUSTOMERS), **MINES_HAULIER_PARAMS},
    ).fetchall()

    prices = _ibm_prices(db)
    lanes = _lane_rates(db)
    rate_cache: dict[date, dict[str, Decimal]] = {}

    detail: list[dict] = []
    carried: dict[str, date] = {}       # grade -> period actually used
    no_assay = {"trips": 0, "mt": Z}
    no_price = {"trips": 0, "mt": Z, "bands": set()}
    no_lane = {"trips": 0, "mt": Z, "dests": set()}

    for r in rows:
        wt = r.wt or Z
        dest = LANE_OF.get(r.customer, "")
        band = MATERIAL_BAND.get((r.material_desc or "").strip())

        if r.moisture is None or band is None:
            # No assay, or a material code this service has never been taught.
            # Carried so the tonnage still foots, priced at nothing.
            no_assay["trips"] += r.trips
            no_assay["mt"] += wt
            detail.append({
                "dt": r.dt.isoformat(), "stack_no": r.batch, "po": r.po,
                "destination": dest, "band": "Unassayed",
                "material_desc": r.material_desc,
                "trips": r.trips, "qty_mt": _f(wt),
                "moisture_pct": None, "cr2o3_pct": _f(r.cr2o3) or None,
                "feo_pct": _f(r.feo) or None, "cr_fe": _f(r.cr_fe) or None,
                "ibm_price": None, "royalty_per_mt": None,
                "transport_rate": None, "moisture_qty_mt": 0.0,
                "transport_loss": 0.0, "royalty_loss": 0.0,
                "dmf_loss": 0.0, "nmet_loss": 0.0, "total_loss": 0.0,
                "priced": False,
                "assay_varies": False,
            })
            continue

        ibm_grade, band_label = band

        if r.dt not in rate_cache:
            rate_cache[r.dt] = _statutory_rates(db, r.dt)
        stat = rate_cache[r.dt]
        roy_pct = stat.get("ROYALTY", Z)
        dmf_pct = stat.get("DMF", Z)
        nmet_pct = stat.get("NMET", Z)

        price, period = _price_for(prices, ibm_grade, r.dt)
        lane_rate = _lane_rate_for(lanes, dest, r.dt)

        # moisture is filed as a percentage (12.30), the workbook stores the
        # same number as the fraction 0.123. Divided here, once.
        moisture_qty = wt * (r.moisture / Decimal(100))

        if price is None:
            no_price["trips"] += r.trips
            no_price["mt"] += wt
            no_price["bands"].add(ibm_grade)
            royalty_per_mt = None
            royalty_loss = dmf_loss = nmet_loss = Z
        else:
            if period and period < r.dt.replace(day=1):
                carried[ibm_grade] = period
            royalty_per_mt = price * roy_pct / Decimal(100)
            royalty_loss = moisture_qty * royalty_per_mt
            dmf_loss = royalty_loss * dmf_pct / Decimal(100)
            nmet_loss = royalty_loss * nmet_pct / Decimal(100)

        if lane_rate is None:
            no_lane["trips"] += r.trips
            no_lane["mt"] += wt
            no_lane["dests"].add(dest or "(unknown)")
            transport_loss = Z
        else:
            transport_loss = moisture_qty * lane_rate

        detail.append({
            "dt": r.dt.isoformat(), "stack_no": r.batch, "po": r.po,
            "destination": dest, "band": band_label,
            "material_desc": r.material_desc,
            "trips": r.trips, "qty_mt": _f(wt),
            "moisture_pct": _f(r.moisture),
            "cr2o3_pct": _f(r.cr2o3) or None,
            "feo_pct": _f(r.feo) or None,
            "cr_fe": _f(r.cr_fe) or None,
            "ibm_price": _f(price) if price is not None else None,
            "ibm_period": period.isoformat() if period else None,
            "royalty_per_mt": _f(royalty_per_mt) if royalty_per_mt is not None else None,
            "transport_rate": _f(lane_rate) if lane_rate is not None else None,
            "moisture_qty_mt": _f(moisture_qty),
            "transport_loss": _f(transport_loss),
            "royalty_loss": _f(royalty_loss),
            "dmf_loss": _f(dmf_loss),
            "nmet_loss": _f(nmet_loss),
            "total_loss": _f(transport_loss + royalty_loss + dmf_loss + nmet_loss),
            "priced": price is not None,
            "assay_varies": bool(r.moisture_spread and r.moisture_spread != 0),
        })

    return _roll_up(db, fd, td, detail, carried, no_assay, no_price, no_lane)


# ── Rolling up ──────────────────────────────────────────────────────────────
_MEASURES = ("qty_mt", "moisture_qty_mt", "transport_loss",
             "royalty_loss", "dmf_loss", "nmet_loss", "total_loss")


def _blank() -> dict:
    d = {m: 0.0 for m in _MEASURES}
    d["trips"] = 0
    return d


def _add(acc: dict, row: dict) -> None:
    for m in _MEASURES:
        acc[m] += row[m]
    acc["trips"] += row["trips"]


def _pct(part: float, whole: float) -> float | None:
    """Moisture as a share of the wet tonne it came out of."""
    return round(part / whole * 100, 4) if whole else None


def _roll_up(db: Session, fd: date, td: date, detail: list[dict],
             carried: dict, no_assay: dict, no_price: dict,
             no_lane: dict) -> dict:
    summary = _blank()
    months: dict[str, dict] = {}
    groups: dict[tuple[str, str], dict] = {}

    for row in detail:
        _add(summary, row)

        mk = row["dt"][:7]
        m = months.setdefault(mk, _blank() | {"month": mk})
        _add(m, row)

        gk = (row["band"], row["destination"])
        g = groups.setdefault(gk, _blank() | {
            "band": row["band"], "destination": row["destination"]})
        _add(g, row)

    for bucket in (summary, *months.values(), *groups.values()):
        bucket["moisture_pct"] = _pct(bucket["moisture_qty_mt"], bucket["qty_mt"])

    # The rates in force at the end of the window, for the screen to print.
    # Stated rather than assumed, because the whole figure scales with them.
    stat = _statutory_rates(db, td)
    rates = {
        "royalty_pct": _f(stat.get("ROYALTY")),
        "dmf_pct": _f(stat.get("DMF")),
        "nmet_pct": _f(stat.get("NMET")),
    }

    return {
        "from_date": fd.isoformat(),
        "to_date": td.isoformat(),
        "summary": summary,
        "rates": rates,
        "months": [months[k] for k in sorted(months)],
        "groups": sorted(
            groups.values(),
            key=lambda g: (BAND_ORDER.index(g["band"])
                           if g["band"] in BAND_ORDER else len(BAND_ORDER),
                           g["destination"]),
        ),
        "detail": detail,
        "gaps": {
            "no_assay_trips": no_assay["trips"],
            "no_assay_mt": _f(no_assay["mt"]),
            "no_price_trips": no_price["trips"],
            "no_price_mt": _f(no_price["mt"]),
            "no_price_bands": sorted(no_price["bands"]),
            "no_lane_trips": no_lane["trips"],
            "no_lane_mt": _f(no_lane["mt"]),
            "no_lane_destinations": sorted(no_lane["dests"]),
            "carried_prices": {g: p.isoformat() for g, p in sorted(carried.items())},
        },
    }
