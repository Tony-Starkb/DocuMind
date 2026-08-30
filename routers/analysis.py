from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.exceptions import HTTPException
from sqlalchemy.orm import Session
from uuid import UUID

from helpers.dependencies import get_current_user
from database import crud, schemas
from database.database import get_db, SessionLocal
from core.analysis_engine import generate_document_summary, answer_followup_question


router = APIRouter(prefix="/analysis", tags=["Analysis"])


def _generate_and_store_summary(document_id: str, user_id: str) -> None:
    """
    Background task — runs the Gemini full-document narrative call and
    saves the result. Uses its OWN db session, same reason as
    helpers/file_precessing.py: this runs after the request/response
    cycle is done, so the request's session may already be closed.
    """
    local_db = SessionLocal()
    try:
        document = crud.get_document_by_id(local_db, document_id=UUID(document_id))
        if document is None or not document.extracted_text:
            print(f"[{document_id}] Summary skipped — no extracted_text on document")
            return

        result = generate_document_summary(document.extracted_text)

        if result.get("error"):
            print(f"[{document_id}] Summary generation failed: {result['error']}")
            return

        crud.store_analysis(
            local_db,
            document_id=UUID(document_id),
            user_id=UUID(user_id),
            analysis=result["summary"],
        )
        print(f"[{document_id}] Summary saved")
    finally:
        local_db.close()


@router.get("/{document_id}", response_model=schemas.AnalysisReport)
def analysis(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    document_id: str = None,
    current_user=Depends(get_current_user)
):
    db_document = crud.get_document_by_id(db, document_id=UUID(document_id), user_id=current_user.id)

    if not db_document:
        raise HTTPException(
            status_code=404,
            detail=f"Document with ID {document_id} not found for the current user."
        )

    if db_document.status != "complete":
        raise HTTPException(
            status_code=404,
            detail=f"Document with ID {document_id} is not yet processed. Current status: {db_document.status}"
        )

    chat = crud.get_chat_by_document(db, document_id=UUID(document_id), user_id=current_user.id)
    if not chat:
        chat = crud.create_chat(db, document_id=UUID(document_id), user_id=UUID(current_user.id))

    # Findings render instantly — straight from the findings table, no LLM wait
    db_findings = crud.get_findings_by_document(db, document_id=UUID(document_id))
    findings = [schemas.FindingOut.model_validate(f) for f in db_findings]

    # Narrative summary — the slower, background, whole-document Gemini call
    past_analysis = crud.get_analysis_record(db, document_id=UUID(document_id), user_id=current_user.id)
    if past_analysis is not None:
        return schemas.AnalysisReport(
            chat_id=chat.id,
            findings=findings,
            summary=past_analysis.content,
            summary_status="ready",
        )

    # No summary yet — kick it off in the background and return immediately.
    # The frontend polls this same endpoint again; once summary_status flips
    # to "ready" (an Analysis row now exists), the summary text comes back.
    background_tasks.add_task(
        _generate_and_store_summary,
        document_id=str(document_id),
        user_id=str(current_user.id),
    )

    return schemas.AnalysisReport(
        chat_id=chat.id,
        findings=findings,
        summary=None,
        summary_status="pending",
    )


@router.post("/{document_id}/findings/{finding_id}/explain", response_model=schemas.ExplainFindingResponse)
def explain_finding(
    document_id: str,
    finding_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):
    """
    "Click to verify" — explain one specific finding.

    Reuses the exact same mechanism as the Audit Assistant chat
    (answer_followup_question): the finding's own evidence text becomes
    the retrieval query, so only the relevant ChromaDB chunk(s) get
    pulled in — not the whole document. The exchange is saved as a real
    turn in that document's chat thread, so the CA can ask follow-up
    questions about it afterward with full context.

    Cached: if this finding was already explained once, the cached
    explanation is returned with no new LLM call.
    """
    db_document = crud.get_document_by_id(db, document_id=UUID(document_id), user_id=UUID(current_user.id))
    if not db_document:
        raise HTTPException(status_code=404, detail=f"Document with ID {document_id} not found for the current user.")

    finding = crud.get_finding_by_id(db, finding_id=UUID(finding_id), document_id=UUID(document_id))
    if not finding:
        raise HTTPException(status_code=404, detail=f"Finding with ID {finding_id} not found for this document.")

    chat = crud.get_chat_by_document(db, document_id=UUID(document_id), user_id=current_user.id)
    if not chat:
        chat = crud.create_chat(db, document_id=UUID(document_id), user_id=current_user.id)

    # Already explained once — serve the cache, no LLM call
    if finding.explanation:
        return schemas.ExplainFindingResponse(
            finding_id=finding.id,
            explanation=finding.explanation,
            chat_id=chat.id,
            cached=True,
        )

    vector_store = crud.get_vector_store_by_document(db, document_id=UUID(document_id))
    if not vector_store:
        raise HTTPException(status_code=404, detail=f"Vector store for document with ID {document_id} not found.")

    # Synthesize the "question" from the finding itself — this is what
    # ties the explanation to the exact evidence line, not the whole doc
    synthetic_question = (
        f"Explain this specific finding in detail for the CA reviewing this document: "
        f"\"{finding.description}\" (Rule: {finding.rule_name}, Severity: {finding.severity}). "
        f"The exact evidence line flagged was: \"{finding.evidence or 'not available'}\". "
        f"Explain why this matters, what the compliance/risk implication is, "
        f"and what the CA should verify or do next."
    )

    previous_messages = crud.get_chat_messages(db, chat.id)
    chat_history = [{"role": msg.role, "content": msg.content} for msg in previous_messages]

    result = answer_followup_question(
        collection_name=vector_store.collection_name,
        user_question=synthetic_question,
        chat_history=chat_history,
    )

    if result.get("error"):
        raise HTTPException(status_code=502, detail=f"Explanation generation failed: {result['error']}")

    # Save as a real chat turn — same as a typed question — so the CA can
    # ask follow-ups about it later with this context already in history
    crud.save_chat_message(db, chat.id, role="user", content=synthetic_question)
    crud.save_chat_message(
        db,
        chat.id,
        role="assistant",
        content=result["answer"],
        citations=result.get("chunks"),
    )

    # Cache on the finding so a repeat click doesn't re-pay for the same call
    crud.save_finding_explanation(db, finding_id=finding.id, explanation=result["answer"])

    return schemas.ExplainFindingResponse(
        finding_id=finding.id,
        explanation=result["answer"],
        chat_id=chat.id,
        cached=False,
    )