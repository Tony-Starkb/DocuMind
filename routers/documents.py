"""
Document router — handles upload, status polling, and document listing.
"""

from fastapi import APIRouter, File, UploadFile, BackgroundTasks, Depends
from fastapi.exceptions import HTTPException
import shutil
import os
import uuid
from sqlalchemy.orm import Session

from helpers.file_precessing import process_file
from helpers.dependencies import get_current_user
from database import crud, schemas
from database.database import get_db

router = APIRouter(prefix="/documents", tags=["Documents"])

UPLOAD_DIR = "upload-pdf"
os.makedirs(UPLOAD_DIR, exist_ok=True)


@router.post("/upload", response_model=schemas.UploadResponse, status_code=201)
async def upload_file(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)  # uncomment when auth is ready
):
    """
    Upload a document for analysis.
    - Validates file type
    - Saves file to disk
    - Creates document record in PostgreSQL with status=pending
    - Starts background processing (OCR → chunk → embed → analyze)
    - Returns immediately with document_id — do NOT wait for processing
    """

    allowed_types = ["application/pdf", "image/jpeg", "image/png", "image/jpg"]
    if file.content_type not in allowed_types:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type: {file.content_type}. Allowed: PDF, JPG, PNG"
        )

    # Generate unique filename to prevent collisions
    file_id = str(uuid.uuid4())
    file_extension = os.path.splitext(file.filename)[1].lower()
    file_path = os.path.join(UPLOAD_DIR, f"{file_id}{file_extension}")

    # Save file to disk
    try:
        with open(file_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save file: {str(e)}")
    finally:
        file.file.close()

    # Save document record to PostgreSQL — status starts as "pending"
    
    document = crud.add_document(
        db=db,
        document=schemas.DocumentCreate(
            user_id=current_user.id,               # Replace with current_user.id after auth
            original_filename=file.filename,
            storage_path=file_path,
            file_type=file.content_type,
        )
    )
    

    # Start background processing — passes document.id so it can update status
    background_tasks.add_task(
        process_file,
        file_path=file_path,
        document_id=str(document.id),
        db=db
    )

    return schemas.UploadResponse(
        message=f"File '{file.filename}' uploaded successfully. Analysis starting.",
        document_id=str(document.id),
        status="pending"
    )


@router.get("/", response_model=list[schemas.AllDocumentsReturn])
def get_all_documents(
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    """
    Return all documents for the logged-in CA.
    Used by dashboard to show recent uploads list.
    """
    # Replace "temp-user-id" with current_user.id after auth is wired
    # For now returns empty list since user_id filtering needs auth
    return crud.get_all_documents_by_user(db, user_id=current_user.id)


@router.get("/{document_id}/status", response_model=schemas.SingleDocumentReturn)
def get_document_status(
    document_id: str,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    """
    Poll document processing status.
    Frontend calls this every 3 seconds on the processing screen.
    Returns: pending / processing / complete / failed
    """
    document = crud.get_document_by_id(db, document_id=document_id)

    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")

    return document