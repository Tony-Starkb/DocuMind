from sqlalchemy.orm import Session
from sqlalchemy import select, func, update
from database.models import Document, User, VectorStore, RefreshToken, PasswordRefresh, Chat, ChatMessage, Analysis, BillingPlan, UserSubscription, Findings
from database.schemas import DocumentCreate, VectorStoreCreate, CreateChat, UserSubscription as US
from datetime import datetime, timezone
from uuid import UUID  


# ── DOCUMENT CRUD ────────────────────────────────────────────────

def add_document(db: Session, document: DocumentCreate) -> Document:
    """Save a new document record. Called immediately on upload."""
    db_document = Document(**document.model_dump())
    db.add(db_document)
    db.commit()
    db.refresh(db_document)
    return db_document


def get_document_by_id(db: Session, document_id: UUID, user_id: UUID = None) -> Document | None:
    """
    Get single document. Includes ownership check if user_id provided.
    Always pass user_id in production — prevents CA A accessing CA B's docs.
    """
    query = select(Document).where(Document.id == document_id)

    if user_id is not None:
        query = query.where(Document.user_id == user_id)

    result = db.execute(query)
    return result.scalar_one_or_none()


def get_all_documents_by_user(db: Session, user_id: UUID) -> list[Document]:
    """Get all documents for dashboard list. Ordered newest first."""
    result = db.execute(
        select(Document)
        .where(Document.user_id == user_id)
        .order_by(Document.uploaded_at.desc())
    )
    return result.scalars().all()


def update_document_status(
    db: Session,
    document_id: UUID,
    status: str,
    is_scanned: bool = None,
    page_count: int = None,
) -> bool:
    """
    Update document status. Called by background task at each pipeline stage.
    status values: pending → processing → complete / failed
    """
    document = db.execute(
        select(Document).where(Document.id == document_id)
    ).scalar_one_or_none()

    if document is None:
        return False

    document.status = status

    if is_scanned is not None:
        document.is_scanned = is_scanned

    if page_count is not None:
        document.page_count = page_count

    if status in {"complete", "failed"}:
        document.processed_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(document)
    return True


def count_documents_this_month(db: Session, user_id: UUID) -> int:
    """Count documents uploaded this month. Used to enforce subscription limits."""
    now = datetime.now(timezone.utc)
    first_of_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    result = db.execute(
        select(func.count(Document.id))
        .where(Document.user_id == user_id)
        .where(Document.uploaded_at >= first_of_month)
    )
    return result.scalar() or 0


# ── VECTOR STORE CRUD ────────────────────────────────────────────

def add_vector_store(db: Session, vector_store: VectorStoreCreate) -> VectorStore:
    """
    Save ChromaDB collection metadata after processing.
    Called by background task after create_vector_store() succeeds.
    """
    db_vs = VectorStore(**vector_store.model_dump())
    db.add(db_vs)
    db.commit()
    db.refresh(db_vs)
    return db_vs


def get_vector_store_by_document(db: Session, document_id: UUID) -> VectorStore | None:
    """
    Get ChromaDB collection name for a document.
    Used at chat time to query the right collection.
    """
    result = db.execute(
        select(VectorStore).where(VectorStore.document_id == document_id)
    )
    return result.scalar_one_or_none()


# ── USER CRUD ────────────────────────────────────────────────────

def get_user_by_email(db: Session, email: str) -> User | None:
    """Used by login to find user. Used by signup to check for duplicates."""
    result = db.execute(
        select(User).where(User.email == email.lower().strip())
    )
    return result.scalar_one_or_none()


def get_user_by_id(db: Session, user_id: UUID) -> User | None:
    """Used by auth dependency to load current user from JWT."""
    result = db.execute(
        select(User).where(User.id == user_id)
    )
    return result.scalar_one_or_none()


def create_user(db: Session, new_user: dict) -> User:
    """Create new CA account."""
    user = User(**new_user)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user   


# ── JWT TOKEN CRUD ────────────────────────────────────────────────────
def save_refresh_token(db: Session, token_data: dict) -> None:
    """Save refresh token to database. Called on login and refresh."""
    db_token = RefreshToken(**token_data)
    db.add(db_token)
    db.commit()
    

def refresh_token_revoked(db: Session, token: str) -> None:
    """Mark a refresh token as revoked."""
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.token == token)
        .values(is_revoked=True)
    )
    db.commit()
    
def get_refresh_token(db: Session, token: str) -> RefreshToken | None:
    db_token = db.execute(
        select(RefreshToken).where(RefreshToken.token == token)
    )
    
    return db_token.scalar_one_or_none()


def save_password_token(db: Session, token_data: dict) -> None:
    """Save password reset token to database."""
    db_token = PasswordRefresh(**token_data)
    db.add(db_token)
    db.commit()


def get_user_by_password_token(db: Session, token: str) -> User | None:
    """Get user associated with a password reset token."""
    db_password_token = db.execute(
        select(PasswordRefresh).where(PasswordRefresh.token == token)
    ).scalar_one_or_none()
    if db_password_token is None:
        return None
    return get_user_by_id(db, db_password_token.user_id)


def update_user_password(db: Session, user_id: UUID, new_password_hash: str) -> bool:
    """Update user's password hash."""
    user = db.execute(
        select(User).where(User.id == user_id)
    ).scalar_one_or_none()

    if user is None:
        return False

    user.password_hash = new_password_hash
    db.commit()
    db.refresh(user)
    return True


# ── CHAT ────────────────────────────────────────────────────

def get_chat_by_document(db: Session, document_id: UUID, user_id: UUID):
    result = db.execute(
        select(Chat)
        .where(Chat.document_id == document_id)
        .where(Chat.user_id == user_id)
    )
    return result.scalar_one_or_none()


def create_chat(db: Session, document_id: UUID, user_id: UUID) -> Chat:
    chat = Chat(
        document_id=document_id,
        user_id=user_id,
        title="Analysis Session"
    )
    db.add(chat)
    db.commit()
    db.refresh(chat)
    return chat


def save_chat_message(db: Session, chat_id: UUID, role: str, content: str, citations=None) -> ChatMessage:
    message = ChatMessage(
        chat_id=chat_id,
        role=role,
        content=content,
        citations=citations
    )
    db.add(message)
    db.commit()
    db.refresh(message)
    return message


def get_chat_messages(db: Session, chat_id: UUID) -> list[ChatMessage]:
    result = db.execute(
        select(ChatMessage)
        .where(ChatMessage.chat_id == chat_id)
        .order_by(ChatMessage.created_at.asc())
    )
    return result.scalars().all()


# ── ANALYSIS ────────────────────────────────────────────────────


def get_analysis_record(db: Session, document_id: UUID, user_id: UUID):
    result = db.execute(
        select(Analysis)
        .where(Analysis.document_id == document_id)
        .where(Analysis.user_id == user_id)
        .order_by(Analysis.created_at.desc())
    )
    return result.scalar_one_or_none()


def store_analysis(db: Session, analysis: str, document_id: UUID, user_id: UUID):
    db_analysis = Analysis(
        document_id=document_id,
        user_id=user_id,
        content=analysis
    )

    db.add(db_analysis)
    db.commit()
    db.refresh(db_analysis)
    return db_analysis
    
    
    
# ── BILLING ────────────────────────────────────────────────────

def get_plans(db: Session):
    result = db.execute(
        select(BillingPlan).where(BillingPlan.is_active == True)
    )
    
    return result.scalars().all()


def get_user_subscription(db: Session, user_id: str) -> dict | None:
    result = db.execute(
        select(UserSubscription, BillingPlan)
        .join(BillingPlan, UserSubscription.plan_id == BillingPlan.id)
        .where(UserSubscription.user_id == user_id)
    )

    row = result.one_or_none()
    if row is None:
        return None

    subscription, plan = row
    return {
        "plan_name": plan.name,
        "status": subscription.status,
        "docs_used": subscription.docs_used_this_month,
        "end_date": subscription.current_period_end,
    }
    
    
def save_findings(db: Session, findings: list[dict], document_id: str) -> None:
    """
    Save findings from rule engine to the database.
    Each finding is a dict with keys: rule_id, rule_name, severity, description, evidence, page, row, details.
    """
    for finding in findings:
        db_finding = Findings(
            document_id=document_id,
            rule_id=finding.get("rule_id"),
            rule_name=finding.get("rule_name"),
            severity=finding.get("severity"),
            description=finding.get("description"),
            evidence=finding.get("evidence"),
            page=finding.get("page"),
            row=finding.get("row"),
            details=finding.get("details") or {}
        )
        db.add(db_finding)

    db.commit()


def get_findings_by_document(db: Session, document_id: UUID) -> list[Findings]:
    """
    Fetch every rule-engine finding for a document. Used to render the
    findings dashboard instantly, without waiting on any LLM call.
    """
    result = db.execute(
        select(Findings)
        .where(Findings.document_id == document_id)
        .order_by(Findings.severity, Findings.created_at)
    )
    return result.scalars().all()


def get_finding_by_id(db: Session, finding_id: UUID, document_id: UUID = None) -> Findings | None:
    """
    Fetch a single finding — used by the "explain this finding" endpoint.
    Pass document_id too when you need to confirm the finding actually
    belongs to the document the caller has already verified ownership of.
    """
    query = select(Findings).where(Findings.id == finding_id)
    if document_id is not None:
        query = query.where(Findings.document_id == document_id)
    result = db.execute(query)
    return result.scalar_one_or_none()


def save_finding_explanation(db: Session, finding_id: UUID, explanation: str) -> None:
    """
    Cache the LLM-generated reasoning for a finding after its first
    "explain" click, so a repeat click doesn't re-pay for the same call.
    """
    db.execute(
        update(Findings)
        .where(Findings.id == finding_id)
        .values(explanation=explanation)
    )
    db.commit()


def save_extracted_text(db: Session, document_id: UUID, extracted_text: str) -> None:
    """
    Persist the complete raw extracted text for a document, so it can be
    re-read later (e.g. for the background full-document summary call)
    without re-running OCR/PDF extraction.
    """
    db.execute(
        update(Document)
        .where(Document.id == document_id)
        .values(extracted_text=extracted_text)
    )
    db.commit()