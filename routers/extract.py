"""Endpoint to export a completed analysis as a downloadable PDF."""

from io import BytesIO

from fastapi import APIRouter, Depends
from fastapi.exceptions import HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from database import crud
from database.database import get_db
from helpers.dependencies import get_current_user
from helpers.pdf_export import build_analysis_pdf

router = APIRouter(prefix="/extract", tags=["Extract"])


@router.get("/{document_id}")
def extract_analysis(
    document_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Return a downloadable PDF containing the persisted analysis for a document."""
    document = crud.get_document_by_id(db, document_id=UUID(document_id), user_id=UUID(current_user.id))
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")

    if document.status != "complete":
        raise HTTPException(status_code=404, detail="Document analysis is not ready yet")

    analysis_record = crud.get_analysis_record(
        db,
        document_id=UUID(document_id),
        user_id=UUID(current_user.id),
    )

    if analysis_record is None:
        raise HTTPException(status_code=404, detail="Analysis not found for this document")

    pdf_bytes = build_analysis_pdf(analysis_record.content)
    buffer = BytesIO(pdf_bytes)

    filename = f"analysis_{document_id}.pdf"
    return StreamingResponse(
        buffer,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )

    