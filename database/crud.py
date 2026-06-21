from sqlalchemy.orm import Session
from sqlalchemy import select, func
from database.models import Document, User, VectorStore
from database.schemas import DocumentCreate, VectorStoreCreate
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

    if status in ["complete", "failed"]:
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


def create_user(db: Session, email: str, password_hash: str,
                full_name: str, org_name: str = None) -> User:
    """Create new CA account."""
    user = User(
        email=email.lower().strip(),
        password_hash=password_hash,
        full_name=full_name,
        org_name=org_name
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user