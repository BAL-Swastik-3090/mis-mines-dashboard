"""Response shapes for the Moisture Loss section.

KEEP EVERY FIELD DECLARED. FastAPI's response_model drops any key the model
does not name, silently and with no error -- the field simply never reaches
the screen, which then renders an empty column and looks like a data problem.
The route declares this model, so a key added to the service and forgotten
here is invisible rather than broken.
"""
from typing import Optional

from pydantic import BaseModel


class MoistureBucket(BaseModel):
    """A total, at whatever grain it was rolled up to.

    Every measure is linear in (moisture% x tonnage), so the summary, the
    months and the groups are the same arithmetic over different sets and
    must foot to each other exactly.
    """
    trips:            int
    qty_mt:           float
    moisture_qty_mt:  float
    moisture_pct:     Optional[float] = None
    transport_loss:   float
    royalty_loss:     float
    dmf_loss:         float
    nmet_loss:        float
    total_loss:       float


class MoistureMonth(MoistureBucket):
    month: str                      # YYYY-MM


class MoistureGroup(MoistureBucket):
    band:        str                # Concentrate, HG (Fines), ... , Unassayed
    destination: str                # BALASORE | SUKINDA


class MoistureRates(BaseModel):
    """The percentages the figure was built on, printed on the screen.

    Stated rather than assumed: the whole loss scales with them. All three
    are resolved from minehub.royalty_rate on the date, never from a constant.
    """
    royalty_pct:        float
    dmf_pct:            float
    nmet_pct:           float


class MoistureConsignment(BaseModel):
    """One despatch date and one PO+BATCH -- the workbook's own row."""
    dt:               str
    stack_no:         str
    po:               str
    destination:      str
    band:             str
    material_desc:    Optional[str] = None
    trips:            int
    qty_mt:           float
    moisture_pct:     Optional[float] = None
    cr2o3_pct:        Optional[float] = None
    feo_pct:          Optional[float] = None
    cr_fe:            Optional[float] = None
    ibm_price:        Optional[float] = None
    ibm_period:       Optional[str] = None
    royalty_per_mt:   Optional[float] = None
    transport_rate:   Optional[float] = None
    moisture_qty_mt:  float
    transport_loss:   float
    royalty_loss:     float
    dmf_loss:         float
    nmet_loss:        float
    total_loss:       float
    # False when the consignment could not be priced; its tonnage is still
    # counted so the table foots to the Despatch section.
    priced:           bool
    # True when SAP's moisture is not constant across the batch's lots, so
    # the figure shown is an average over them rather than a single reading.
    assay_varies:     bool = False


class MoistureGaps(BaseModel):
    """What could not be priced, counted rather than dropped."""
    no_assay_trips:       int
    no_assay_mt:          float
    no_price_trips:       int
    no_price_mt:          float
    no_price_bands:       list[str]
    no_lane_trips:        int
    no_lane_mt:           float
    no_lane_destinations: list[str]
    # grade -> the period whose price was carried forward into this window
    carried_prices:       dict[str, str]


class MoistureLossResponse(BaseModel):
    from_date: str
    to_date:   str
    summary:   MoistureBucket
    rates:     MoistureRates
    months:    list[MoistureMonth]
    groups:    list[MoistureGroup]
    detail:    list[MoistureConsignment]
    gaps:      MoistureGaps
