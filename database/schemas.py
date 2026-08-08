from datetime import datetime
from enum import Enum
from typing import Optional
from uuid import UUID
from pydantic import BaseModel, Field, EmailStr
from langchain_core.messages import HumanMessage as LangChainHumanMessage
from langchain_core.messages import SystemMessage as LangChainSystemMessage


class SystemMessage(LangChainSystemMessage):
    """System instruction sent to the LLM to define its role and behavior."""


class HumanMessage(LangChainHumanMessage):
    """User-facing prompt content sent to the LLM for analysis or chat tasks."""


# ── DOCUMENT SCHEMAS ────────────────────────────────────────────

class DocumentStatus(str, Enum):
    pending = "pending"
    processing = "processing"
    complete = "complete"
    failed = "failed"


class DocumentInput(BaseModel):
    """What the API receives info about after upload."""
    original_filename: str = Field(..., description="The original name of the uploaded file")
    file_type: str = Field(..., description="The MIME type of the uploaded file")


class DocumentCreate(BaseModel):
    """Used internally by crud.add_document()"""
    user_id: Optional[UUID] = None   # Optional until auth is wired up
    original_filename: str
    storage_path: str
    file_type: str


class DocumentStatusUpdate(BaseModel):
    """Used by background task to update status."""
    status: DocumentStatus
    is_scanned: Optional[bool] = None
    page_count: Optional[int] = None
    processed_at: Optional[datetime] = None
    
    
class AllDocumentsReturn(BaseModel):
    """Used for dashboard list — minimal fields."""
    id: UUID
    original_filename: str
    file_type: str
    status: DocumentStatus
    uploaded_at: datetime

    model_config = {"from_attributes": True}


class SingleDocumentReturn(BaseModel):
    """Used for single document detail view."""
    id: UUID
    original_filename: str
    file_type: str
    status: DocumentStatus
    is_scanned: bool
    page_count: Optional[int]
    uploaded_at: datetime     
    processed_at: Optional[datetime]

    model_config = {"from_attributes": True}


class UploadResponse(BaseModel):
    """Returned immediately after upload — before processing completes."""
    message: str
    document_id: str
    status: str


# ── VECTOR STORE SCHEMAS ─────────────────────────────────────────

class VectorStoreCreate(BaseModel):
    """Used by background task after ChromaDB collection is created."""
    document_id: UUID
    collection_name: str
    chunk_count: int
    embedding_model: str


# ── AUTH SCHEMAS ─────────────────────────────────────────────────

class UserCreate(BaseModel):
    """What signup endpoint receives."""
    full_name: str
    email: EmailStr
    password: str
    org_name: Optional[str] = None


class UserOut(BaseModel):
    """What signup/login returns — never expose password_hash."""
    id: UUID
    email: str
    full_name: str

    model_config = {"from_attributes": True}


class LoginInput(BaseModel):
    """What login endpoint receives."""
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    """What login returns."""
    access_token: str
    token_type: str = "bearer"
    
class ForgotPassword(BaseModel):
    
    email: EmailStr
    
class ResetPassword(BaseModel):
    
    password_token: str
    new_password: str
    

class AnalysisReport(BaseModel):
    """Returns the complete analysis of the document that the user upload"""
    complete_analysis: str
    chat_id: Optional[UUID] = None
    
    
class CreateChat(BaseModel):
    """Used to create a new chat session for a specific user and document."""
    user_id: UUID
    document_id: UUID
    title: Optional[str] = None
    
class ChatInput(BaseModel):
    question: str


class Analysis(BaseModel):
    document_id: UUID
    user_id: UUID
    content: str
    
    
    
# ── BILLING SCHEMAS ────────────────────────────────────────────

class BillingPlans(BaseModel):
    billing_id: str
    plan_name: str
    plan_price: int
    docs: int
    

class UserSubscription(BaseModel):
    plan_name: str
    status: str
    docs_used: int
    end_date: Optional[datetime] = None

    model_config = {"from_attributes": True}
