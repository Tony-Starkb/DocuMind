"""
Background processing pipeline.
Called after upload — extracts complete text, runs the deterministic rule
engine, chunks + embeds into ChromaDB. Updates document status in
PostgreSQL at each stage.
"""

from core.chunking import (
    extract_text_from_pdf,
    extract_text_from_images,
    chunk_text,
    create_vector_store,
)
from core.before_analysis import run_all_rules_flat
from helpers.pdf_type import is_scanned_pdf, scanned_pdf_to_image
from database import crud, schemas
from database.database import SessionLocal
from uuid import UUID
import os


def process_file(file_path: str, document_id: str) -> bool:
    """
    Full document processing pipeline. Runs as a background task.

    Pipeline:
    1. Update status → processing
    2. Detect file type (text PDF / scanned PDF / image)
    3. Extract the COMPLETE raw text — directly for a typed PDF, via
       Tesseract OCR for a scanned PDF or image. This single text block
       is the source of truth for both of the next two steps:
         a. Run all 20 deterministic rules against it (core/before_analysis.py)
         b. Chunk it and embed the chunks into ChromaDB (core/chunking.py)
    4. Save vector store metadata to PostgreSQL
    5. Update status → complete
    On any failure: update status → failed

    NOTE — page markers: per current design, page numbers are NOT tracked
    yet (skipped deliberately for now). Every rule-engine finding will have
    page=None. Page-level citation is a follow-up once this pipeline is
    verified end-to-end.

    NOTE — findings persistence: `findings` from the rule engine (step 3a)
    are reshaped and saved via crud.save_findings(), keyed by document_id.
    See core/before_analysis.py for the raw finding shape and
    database/crud.py's save_findings() for the DB shape.

    Args:
        file_path: Path to the uploaded file on disk
        document_id: PostgreSQL document UUID — used to update status
    """

    # Background tasks run in a separate thread — create fresh DB session.
    # Do NOT reuse the request session — it may already be closed.
    local_db = SessionLocal()

    try:
        doc_uuid = UUID(document_id)

        # Step 1 — Mark as processing
        crud.update_document_status(local_db, document_id=doc_uuid, status="processing")
        print(f"[{document_id}] Status → processing")

        # Step 2 — Detect file type
        file_type = is_scanned_pdf(file_path)

        # Step 3 — Extract the complete raw text (single source of truth)
        if file_type == False:
            print(f"[{document_id}] Detected: text-based PDF")
            full_text, page_count = extract_text_from_pdf(file_path)
            is_scanned = False

        elif file_type in ["jpg", "jpeg", "png"]:
            print(f"[{document_id}] Detected: image ({file_type})")
            images = scanned_pdf_to_image(file_path)
            full_text, page_count = extract_text_from_images(images)
            is_scanned = True

        else:
            print(f"[{document_id}] Detected: scanned PDF")
            images = scanned_pdf_to_image(file_path)
            full_text, page_count = extract_text_from_images(images)
            is_scanned = True

        # Validate extraction — if empty, OCR failed or document is blank
        if not full_text or not full_text.strip():
            print(f"[{document_id}] Error: no text extracted from document")
            crud.update_document_status(local_db, document_id=doc_uuid, status="failed")
            return False

        print(f"[{document_id}] Text extracted: {len(full_text)} characters, {page_count} page(s)")

        crud.update_document_status(
            local_db,
            document_id=doc_uuid,
            status="processing",
            is_scanned=is_scanned,
            page_count=page_count,
        )

        # Persist the complete raw text so it can be reused later (e.g. the
        # background full-document summary call at analysis time) without
        # re-running OCR/PDF extraction.
        crud.save_extracted_text(local_db, document_id=doc_uuid, extracted_text=full_text)

        # Step 3a — Run the deterministic rule engine on the complete text
        findings = run_all_rules_flat(full_text)
        print(f"[{document_id}] Rule engine found {len(findings)} finding(s)")

        # crud.save_findings() expects rule_id/rule_name/severity/description/
        # evidence/page/row as top-level keys (rule_id is its own NOT NULL
        # column on the Findings model), plus a nested "details" dict for
        # everything else that's rule-specific (amount, date, mode,
        # occurrences, gap_days, ...). The rule engine returns those extras
        # flat, not nested — reshape here.
        top_level_keys = {"rule_id", "rule_name", "severity", "description", "evidence", "page", "row"}
        db_ready_findings = [
            {
                "rule_id": f.get("rule_id"),
                "rule_name": f.get("rule_name"),
                "severity": f.get("severity"),
                "description": f.get("description"),
                "evidence": f.get("evidence"),
                "page": f.get("page"),
                "row": f.get("row"),
                "details": {k: v for k, v in f.items() if k not in top_level_keys},
            }
            for f in findings
        ]
        crud.save_findings(local_db, findings=db_ready_findings, document_id=doc_uuid)
        print(f"[{document_id}] Findings saved to DB")

        # Step 3b — Chunk the SAME text and embed it into ChromaDB
        chunks = chunk_text(full_text)

        if not chunks:
            print(f"[{document_id}] Error: chunking produced no chunks")
            crud.update_document_status(local_db, document_id=doc_uuid, status="failed")
            return False

        print(f"[{document_id}] Chunks created: {len(chunks)}")

        # Step 4 — Create ChromaDB vector store
        # Use document_id as collection name — unique, traceable, no collision
        collection_name = f"doc_{document_id.replace('-', '')}"
        print(f"[{document_id}] Creating vector store: {collection_name}")

        vector_store = create_vector_store(
            chunks=chunks,
            collection_name=collection_name
        )

        if not vector_store:
            print(f"[{document_id}] Error: vector store creation failed")
            crud.update_document_status(local_db, document_id=doc_uuid, status="failed")
            return False

        crud.add_vector_store(
            local_db,
            vector_store=schemas.VectorStoreCreate(
                document_id=doc_uuid,
                collection_name=collection_name,
                chunk_count=len(chunks),
                embedding_model="sentence-transformers/all-MiniLM-L6-v2"
            )
        )
        print(f"[{document_id}] Vector store saved to DB")

        # Step 5 — Mark complete
        crud.update_document_status(local_db, document_id=doc_uuid, status="complete")
        print(f"[{document_id}] Status → complete ✓")

        return True

    except Exception as e:
        print(f"[{document_id}] Pipeline failed: {str(e)}")
        try:
            crud.update_document_status(
                local_db,
                document_id=UUID(document_id),
                status="failed"
            )
        except Exception:
            pass
        return False

    finally:
        local_db.close()