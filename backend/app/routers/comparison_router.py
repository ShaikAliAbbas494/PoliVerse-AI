from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.comparison_service import (
    ComparisonError,
    DEFAULT_INTERVAL,
    compare_targets,
)


router = APIRouter(
    tags=["Comparison"]
)


# =========================================================
# LEADER VS LEADER COMPARISON
# =========================================================
# GET /compare?target_a=KCR&target_b=Revanth%20Reddy&interval=week
#
# Read-only: stance is computed at request time per target,
# sentiment comes from stored predictions. See
# app/services/comparison_service.py for how each number is made.

@router.get("/compare")
def compare(
    target_a: str = Query(..., min_length=1, description="First leader or party, e.g. KCR"),
    target_b: str = Query(..., min_length=1, description="Second leader or party, e.g. Revanth Reddy"),
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD, inclusive (UTC)"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD, inclusive (UTC)"),
    interval: str = Query(DEFAULT_INTERVAL, description="day, week or month"),
    db: Session = Depends(get_db)
):

    try:
        return compare_targets(
            db,
            target_a=target_a,
            target_b=target_b,
            start_date=start_date,
            end_date=end_date,
            interval=interval,
        )

    except ComparisonError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error)
        )
