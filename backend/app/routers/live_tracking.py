from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from ..minehub_db import get_minehub_db
from ..services.live_tracking import get_live_tracking

router = APIRouter(prefix="/api/live-tracking", tags=["live-tracking"])


# minehub, not the shared MySQL. The Technoton feed moved on 17 November 2026
# and the MySQL copy froze at that date; balcorpdb is being retired.
@router.get("")
def live_tracking(db: Session = Depends(get_minehub_db)):
    return get_live_tracking(db)
