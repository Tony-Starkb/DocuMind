


from fastapi import APIRouter, File, Depends
from fastapi.exceptions import HTTPException
from sqlalchemy.orm import Session

from helpers.file_precessing import process_file
from helpers.dependencies import get_current_user
from database import crud, schemas
from database.database import get_db
from core.analysis_engine import run_document_analysis


router = APIRouter(prefix="/analysis", tags=["Analysis"])


@router.get("/{document_id}", response_model=schemas.AnalysisReport)
def analysis(db: Session = Depends(get_db), document_id: str = None, current_user = Depends(get_current_user)):
    
    db_document = crud.get_document_by_id(db, document_id=document_id, user_id=current_user.id)
    
    if not db_document:
        raise HTTPException(
            status_code=404,
            detail = f"Document with ID {document_id} not found for the current user."
        )
        
    if db_document.status != "complete":
        raise HTTPException(
            status_code=404,
            detail = f"Document with ID {document_id} is not yet processed. Current status: {db_document.status}"
        )
        
    chat = crud.get_chat_by_document(db, document_id=document_id, user_id=current_user.id)
    if not chat:
        chat = crud.create_chat(db, document_id=document_id, user_id=current_user.id)
    
    vector_store = crud.get_vector_store_by_document(db, document_id=document_id)
    
    if not vector_store:
        raise HTTPException(
            status_code=404,
            detail = f"Vector store for document with ID {document_id} not found."
        )
    
    past_analysis = crud.get_analysis_record(db, document_id=document_id, user_id=current_user.id)
    if past_analysis is not None:
        return schemas.AnalysisReport(complete_analysis=past_analysis.content, chat_id=chat.id)
        
    # Run the analysis engine
    complete_analysis = run_document_analysis(vector_store.collection_name)
    
    crud.store_analysis(db, document_id=document_id, user_id=current_user.id, analysis=complete_analysis["raw_analysis"])
    
    return schemas.AnalysisReport(
        complete_analysis=complete_analysis["raw_analysis"],
        chat_id=chat.id
    )