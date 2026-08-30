

from fastapi import APIRouter, File, UploadFile, BackgroundTasks, Depends, Response, Cookie
from fastapi.responses import JSONResponse
from fastapi.exceptions import HTTPException
import shutil
import os
import uuid
from uuid import UUID
import smtplib
from email.message import EmailMessage
from helpers.file_precessing import process_file
from database.crud import get_user_by_email, create_user, save_refresh_token, get_user_by_id, refresh_token_revoked, get_refresh_token, get_user_by_password_token, update_user_password, save_password_token
from database.database import get_db
from sqlalchemy.orm import Session
from database.schemas import UserCreate, UserOut, LoginInput, TokenResponse, ForgotPassword, ResetPassword
from typing import Annotated, Optional
from fastapi.security import OAuth2PasswordRequestForm


from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from passlib.context import CryptContext

from database import models, schemas
from database.database import get_db
from helpers.validation import validate_password
import random
import os
from datetime import datetime, timezone, timedelta
from helpers.password_hashing import password_to_hash, validate_password_hash
from helpers.dependencies import authenticate_user, create_token
from dotenv import load_dotenv
import jwt


load_dotenv()

REFRESH_TOKEN_EXPIRE_DAYS = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS"))
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES"))
PASSWORD_TOKEN_EXPIRE_MINUTES = int(os.getenv("PASSWORD_TOKEN_EXPIRE_MINUTES"))
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "False").lower() in ("1", "true", "yes")
SECRET_KEY = os.getenv("SECRET_KEY")
ALGORITHM = os.getenv("ALGORITHM")
EMAIL_USER = os.getenv("EMAIL_USER")
EMAIL_PASS = os.getenv("EMAIL_PASS")
SMTP_SERVER = os.getenv("SMTP_SERVER")
SMTP_PORT = int(os.getenv("SMTP_PORT", 465))

router = APIRouter(prefix = "/auth", tags = ["auth"])
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def send_password_reset_email(to_email: str, token: str):
    if not all([EMAIL_USER, EMAIL_PASS, SMTP_SERVER]):
        raise RuntimeError("Email configuration is incomplete")

    message = EmailMessage()
    message["Subject"] = "Password reset request"
    message["From"] = EMAIL_USER
    message["To"] = to_email
    message.set_content(
        f"Use the following password reset token: {token}\n"
        "If you did not request this, you can ignore this email."
    )

    with smtplib.SMTP_SSL(SMTP_SERVER, SMTP_PORT) as server:
        server.login(EMAIL_USER, EMAIL_PASS)
        server.send_message(message)


@router.post(
    "/sign-up",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
)
def sign_up(user_in: UserCreate, db: Session = Depends(get_db)):
    email = user_in.email.lower().strip()
    if db_user := get_user_by_email(db, email):
        raise HTTPException(
            detail="User already exist",
            status_code=409
        )
        
    validate_password(user_in.password)
    
    password_hash = password_to_hash(user_in.password)
    
    new_user = {
        "email": user_in.email.lower().strip(),
        "password_hash": password_hash,
        "full_name": user_in.full_name,
        "org_name": user_in.org_name,
    }
    
    return create_user(db, new_user)


@router.post(
    "/login",
    response_model = TokenResponse,
    status_code = status.HTTP_200_OK
)

def user_login(
    response: Response,
    db: Session = Depends(get_db),
    form_data: OAuth2PasswordRequestForm = Depends()
) -> TokenResponse:
    
    authenticated_user = authenticate_user(form_data.username, form_data.password, db)
    
    access_token_expire = timedelta(minutes=int(ACCESS_TOKEN_EXPIRE_MINUTES))
    access_token = create_token(
        payload={
            "sub": str(authenticated_user.id),
            "email": authenticated_user.email,
            "type": "access",
            "created_at": int(datetime.now(timezone.utc).timestamp()),
        },
        expire_time = access_token_expire
    )
    
    refresh_token_expire = timedelta(days=int(REFRESH_TOKEN_EXPIRE_DAYS))
    refresh_token = create_token(
        payload={
            "sub": str(authenticated_user.id),
            "type": "refresh",
            "created_at": int(datetime.now(timezone.utc).timestamp()),
        },
        expire_time = refresh_token_expire
    )
    
    response.set_cookie(
		key='refresh_token',
        value=refresh_token,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
        max_age=int(REFRESH_TOKEN_EXPIRE_DAYS) * 24 * 60 * 60
	)
    
    refresh_token_data = {
    	"user_id": authenticated_user.id,  
    	"token": refresh_token,
    	"is_revoked": False,                
    	"created_at": datetime.now(timezone.utc),                
        "expires_at": datetime.now(timezone.utc) + refresh_token_expire,
	}
    
    save_refresh_token(db, refresh_token_data)
    
    return TokenResponse(access_token=access_token, token_type="bearer")



@router.put("/refresh", response_model=TokenResponse, status_code=status.HTTP_200_OK)
def renew_refresh_token(
    response: Response,
    refresh_token: Optional[str] = Cookie(None),
    db: Session = Depends(get_db)
):
    if refresh_token is None:
        raise HTTPException(
            status_code = status.HTTP_401_UNAUTHORIZED,
            detail = "Refresh token is missing",
            headers={"WWW-Authenticate": "Bearer"},
        )
        
    token_in_db = get_refresh_token(db, refresh_token)
    
    try:
        payload = jwt.decode(refresh_token, SECRET_KEY, algorithm=[ALGORITHM])
        if payload.get("type") != "refresh":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid refresh token",
                headers={"WWW-Authenticate": "Bearer"},
            )
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has expired",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    
    if not token_in_db:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token not found in database",
            headers={"WWW-Authenticate": "Bearer"},
        )
        
    if token_in_db.is_revoked == True:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked",
            headers={"WWW-Authenticate": "Bearer"},
        )
        
    expires_at = token_in_db.expires_at
    if expires_at < datetime.now(timezone.utc):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="refresh token has expired",
            headers={"WWW-Authenticate": "Bearer"},
        )
        
    refresh_token_revoked(db, refresh_token)
    user = get_user_by_id(db, UUID(token_in_db.user_id))   
    
    access_token_expire = timedelta(minutes=int(ACCESS_TOKEN_EXPIRE_MINUTES))
    access_token = create_token(
        payload={
            "sub": str(user.id),
            "email": user.email,
            "type": "access",
            "created_at": int(datetime.now(timezone.utc).timestamp()),
        },
        expire_time = access_token_expire
    )
    
    refresh_token_expire = timedelta(days=int(REFRESH_TOKEN_EXPIRE_DAYS))
    refresh_token = create_token(
        payload={
            "sub": str(user.id),
            "type": "refresh",
            "created_at": int(datetime.now(timezone.utc).timestamp()),
        },
        expire_time = refresh_token_expire
    )
    
    response.set_cookie(
		key='refresh_token',
        value=refresh_token,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
        max_age=int(REFRESH_TOKEN_EXPIRE_DAYS) * 24 * 60 * 60
	)
    
    refresh_token_data = {
    	"user_id": user.id,  
    	"token": refresh_token,
    	"is_revoked": False,                
    	"created_at": datetime.now(timezone.utc),                
        "expires_at": datetime.now(timezone.utc) + refresh_token_expire,
	}
    
    save_refresh_token(db, refresh_token_data)
    
    return TokenResponse(access_token=access_token, token_type="bearer")    



@router.post("/logout", status_code=status.HTTP_200_OK)
def logout_user(
    db: Session = Depends(get_db),
    refresh_token: Optional[str] = Cookie(None)
):
    if refresh_token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token is missing",
            headers={"WWW-Authenticate": "Bearer"},
        )

    db_token = get_refresh_token(db, refresh_token)

    if not db_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token not found in database",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if db_token.is_revoked:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has already been revoked",
            headers={"WWW-Authenticate": "Bearer"},
        )

    refresh_token_revoked(db, refresh_token)
    
    # client deletes the access token from the memory/storage

    response = Response()
    response.delete_cookie(key="refresh_token")
    return response



@router.post("/forgot-password", status_code=status.HTTP_200_OK)
def forgot_password(
    db: Session = Depends(get_db),
    body: ForgotPassword = None,
    background_tasks: BackgroundTasks = None,
):
    if not body.email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email is required"
        )

    if not isinstance(body.email, str) or "@" not in body.email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid email format"
        )

    user = get_user_by_email(db, body.email.lower().strip())

    if not user:
        return {
            "message": "If an account exists for that email, a password reset email has been sent."
        }

    password_token_expire = timedelta(minutes=int(PASSWORD_TOKEN_EXPIRE_MINUTES))
    password_token = create_token(
        payload={
            "sub": str(user.id),
            "email": user.email,
            "type": "access",
            "created_at": int(datetime.now(timezone.utc).timestamp()),
        },
        expire_time = password_token_expire
    )
    password_token_data = {
        "user_id": user.id,
        "token": password_token,
        "is_revoked": False,
        "expires_at": datetime.now(timezone.utc) + password_token_expire,
    }
    save_password_token(db, password_token_data)

    background_tasks.add_task(send_password_reset_email, user.email, password_token)

    return {
        "message": "Password reset email sent successfully"
    }
    

@router.post("/reset-password", status_code=status.HTTP_200_OK)
def reset_password(
    db: Session = Depends(get_db),
    body: ResetPassword = None
):
    if not body.token or not body.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Token and new password are required"
        )

    user = get_user_by_password_token(db, body.token)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token"
        )
        
    password_hash = password_to_hash(body.new_password)

    update_user_password(db, user.id, password_hash)

    return {
        "message": "Password reset successfully"
    }