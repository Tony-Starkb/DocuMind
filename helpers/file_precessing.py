"""
Background processing pipeline.
Called after upload — runs OCR, chunking, embedding, vector store creation.
Updates document status in PostgreSQL at each stage.
"""

from core.chunking import (
    text_pdf_to_chunks,
    images_to_text_list,
    images_text_to_chunks,
    create_vector_store,
)
from helpers.pdf_type import is_scanned_pdf, scanned_pdf_to_image
from database import crud, schemas
from database.database import SessionLocal
from uuid import UUID
import os


def process_file(file_path: str, document_id: str, db=None) -> bool:
    """
    Full document processing pipeline. Runs as a background task.

    Pipeline:
    1. Update status → processing
    2. Detect file type (text PDF / scanned PDF / image)
    3. Extract text (PyPDF or Tesseract OCR)
    4. Chunk text into LangChain Documents
    5. Create ChromaDB vector store
    6. Save vector store metadata to PostgreSQL
    7. Update status → complete
    On any failure: update status → failed

    Args:
        file_path: Path to the uploaded file on disk
        document_id: PostgreSQL document UUID — used to update status
        db: SQLAlchemy session (passed from router)
    """

    # Background tasks run in a separate thread — create fresh DB session
    # Do NOT reuse the request session — it may already be closed
    local_db = SessionLocal()

    try:
        doc_uuid = UUID(document_id)

        # Step 1 — Mark as processing
        crud.update_document_status(local_db, document_id=doc_uuid, status="processing")
        print(f"[{document_id}] Status → processing")

        # Step 2 — Detect file type
        file_type = is_scanned_pdf(file_path)

        # Step 3 & 4 — Extract text and chunk based on file type
        if file_type == False:
            # Text-based PDF — use PyPDFLoader
            print(f"[{document_id}] Detected: text-based PDF")
            chunks = text_pdf_to_chunks(file_path)
            is_scanned = False

        elif file_type in ["jpg", "jpeg", "png"]:
            # Image file — use Tesseract OCR
            print(f"[{document_id}] Detected: image ({file_type})")
            images = scanned_pdf_to_image(file_path)
            text_list = images_to_text_list(images)
            chunks = images_text_to_chunks(text_list)
            is_scanned = True

        else:
            # Scanned PDF — convert pages to images first, then OCR
            print(f"[{document_id}] Detected: scanned PDF")
            images = scanned_pdf_to_image(file_path)
            text_list = images_to_text_list(images)
            chunks = images_text_to_chunks(text_list)
            is_scanned = True

        # Validate chunks — if empty, OCR failed or document is blank
        if not chunks:
            print(f"[{document_id}] Error: no text extracted from document")
            crud.update_document_status(local_db, document_id=doc_uuid, status="failed")
            return False

        print(f"[{document_id}] Chunks created: {len(chunks)}")

        # Update page count and scanned flag
        crud.update_document_status(
            local_db,
            document_id=doc_uuid,
            status="processing",
            is_scanned=is_scanned,
            page_count=len(set(
                chunk.metadata.get("page", chunk.metadata.get("page_number", 0))
                for chunk in chunks
            ))
        )

        # Step 5 — Create ChromaDB vector store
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

        # Step 6 — Save vector store metadata to PostgreSQL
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

        # Step 7 — Mark complete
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