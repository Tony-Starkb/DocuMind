from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from uuid import UUID
from pydantic import BaseModel
from typing import Optional

from database.database import get_db
from database import crud, schemas
from helpers.dependencies import get_current_user
from core.analysis_engine import answer_followup_question 
from sqlalchemy import select
from database.models import Chat


router = APIRouter(prefix="/chat", tags=["chat"])


@router.post("/{chat_id}", status_code=status.HTTP_200_OK)
def send_message(
    chat_id: UUID,
    body: schemas.ChatInput,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    # 1 — verify chat belongs to current user
    chat = db.execute(
        select(Chat).where(Chat.id == chat_id)
        .where(Chat.user_id == current_user.id)
    ).scalar_one_or_none()

    if not chat:
        raise HTTPException(status_code=404, detail="Chat session not found")

    # 2 — get collection_name for this document
    vector_store = crud.get_vector_store_by_document(db, chat.document_id)
    if not vector_store:
        raise HTTPException(status_code=404, detail="Vector store not found")

    # 3 — get conversation history for context
    previous_messages = crud.get_chat_messages(db, chat_id)
    chat_history = [
        {"role": msg.role, "content": msg.content}
        for msg in previous_messages
    ]

    # 4 — save user message
    crud.save_chat_message(db, chat_id, role="user", content=body.question)

    # 5 — call the analysis engine
    result = answer_followup_question(
        collection_name=vector_store.collection_name,
        user_question=body.question,
        chat_history=chat_history
    )

    # 6 — save AI response (with real citations from the chunks actually used)
    crud.save_chat_message(
        db,
        chat_id,
        role="assistant",
        content=result["answer"],
        citations=result.get("chunks")
    )

    return {
        "chat_id": str(chat_id),
        "answer": result["answer"],
        "chunks_used": result["chunks_used"]
    }


@router.get("/{chat_id}", status_code=status.HTTP_200_OK)
def get_chat_history(
    chat_id: UUID,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    # verify ownership
    chat = db.execute(
        select(Chat).where(Chat.id == chat_id)
        .where(Chat.user_id == current_user.id)
    ).scalar_one_or_none()

    if not chat:
        raise HTTPException(status_code=404, detail="Chat session not found")

    messages = crud.get_chat_messages(db, chat_id)

    return {
        "chat_id": str(chat_id),
        "messages": [
            {
                "role": msg.role,
                "content": msg.content,
                "created_at": str(msg.created_at)
            }
            for msg in messages
        ]
    }