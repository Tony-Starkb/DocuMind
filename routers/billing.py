


from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from uuid import UUID
from pydantic import BaseModel
from typing import Optional, List

from database.database import get_db
from database import crud, schemas
from helpers.dependencies import get_current_user
from core.analysis_engine import answer_followup_question 
from sqlalchemy import select
from database.models import Chat



router = APIRouter(prefix="/billing", tags=["Billing"])



@router.get("/plans", response_model=List[schemas.BillingPlans], status_code = status.HTTP_200_OK)
def get_billing_plans(
    db: Session = Depends(get_db),
):
    if not (billing_plans := crud.get_plans(db)):
        raise HTTPException(
            status_code = 404,
            detail = "No billing plan found"
        )
    
    return [
        {
            "billing_id": str(plan.id),
            "plan_name": plan.name,
            "plan_price": plan.price_inr,
            "docs": plan.docs_per_month,
        }
        for plan in billing_plans
    ]
    
    
    
@router.get("/subscription", status_code=status.HTTP_200_OK, response_model=schemas.UserSubscription)
def user_subscription(
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user),
):
    subscription = crud.get_user_subscription(db, str(current_user.id))
    if not subscription:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subscription not found")
    return subscription