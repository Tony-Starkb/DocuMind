"""
This file is used to create dependency function for the routers/endpoints and other functions
that require the user to authenticated and authorized to access the endpoint. 
The dependency function will be used in the routers/endpoints

"""

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer, HTTPBearer
from sqlalchemy.orm import Session
from database.crud import get_user_by_email, get_user_by_id
from database.database import get_db
from helpers.password_hashing import validate_password_hash
from datetime import timedelta, datetime, timezone
from jose import jwt
from jose.exceptions import JWTError
import os
from dotenv import load_dotenv
from uuid import UUID


load_dotenv()
SECRET_KEY = os.getenv("SECRET_KEY")
ALGORITHM = os.getenv("ALGORITHM")


def authenticate_user(email: str, password: str, db: Session):
    
    user = get_user_by_email(db, email)
    if not user:
        raise HTTPException(
            status_code = status.HTTP_401_UNAUTHORIZED,
            detail = "Invalid email or password"
        )
        
    if not validate_password_hash(password, user.password_hash):
        raise HTTPException(
            status_code = status.HTTP_401_UNAUTHORIZED,
            detail = "Invalid email or password"
        )
        
    return user



def create_token(payload: dict, expire_time: timedelta | None = None):
    
    to_encode = payload.copy()
    
    expire = datetime.now(timezone.utc) + expire_time
    to_encode["exp"] = int(expire.timestamp())

    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    


def get_current_user(token: str = Depends(OAuth2PasswordBearer(tokenUrl="/auth/login")), db: Session = Depends(get_db)):
    """
    Dependency function to get the current user from the JWT token.
    Raises HTTPException if the token is invalid or expired.
    """
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id: str = payload.get("sub")
        if user_id is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication credentials",
            )
        user = get_user_by_id(db, UUID(user_id))
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
            )
        return user
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired",
        )
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
        )