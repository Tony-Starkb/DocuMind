

from fastapi import APIRouter, File, UploadFile, BackgroundTasks, Depends
from fastapi.responses import JSONResponse
from fastapi.exceptions import HTTPException
import shutil
import os
import uuid
from helpers.file_precessing import process_file
from database import crud, schemas
from database.database import get_db
from sqlalchemy.orm import Session


from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from passlib.context import CryptContext

from database import models, schemas
from database.database import get_db

router = APIRouter()
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


@router.post(
    "/sign-up",
    response_model=schemas.UserOut,
    status_code=status.HTTP_201_CREATED,
)
def sign_up(user_in: schemas.UserCreate, db: Session = Depends(get_db)):
    email = user_in.email.lower().strip()

    existing_user = db.query(models.User).filter(models.User.email == email).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    user = models.User(
        email=email,
        password_hash=pwd_context.hash(user_in.password),
    )

    db.add(user)
    db.commit()
    db.refresh(user)

    return {
        "id": user.id,
        "email": user.email,
    }