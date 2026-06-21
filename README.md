# DocuMind

**AI-powered document analysis for Indian Chartered Accountants.**

DocuMind reads bank statements, GST returns, and financial documents, then automatically flags anomalies — cash transactions above legal thresholds, TDS-applicable payments, GST input credit risks, structuring patterns, and related-party transactions — with exact page-level citations for every finding.

Built to reduce the hours CAs spend manually scanning client documents, while staying strictly grounded in what the document actually says — no guessing, no hallucinated numbers.

---

## Why This Exists

CAs in India spend significant time manually reviewing client bank statements and financial records, looking for:

- Cash transactions above ₹2,50,000 (Section 269ST risk)
- TDS-applicable payments (Sections 194C, 194J, 194I)
- Payments to GST-unregistered vendors (Input Tax Credit risk)
- Round-figure and structuring patterns
- Related-party transactions
- Foreign currency transactions (FEMA relevance)

This is slow, repetitive, and error-prone work. DocuMind automates the first pass — flagging what needs attention so the CA can focus on verification, not searching.

---

## How It Works

```
Upload Document
      ↓
Detect file type (text PDF / scanned PDF / image)
      ↓
Extract text (PyPDFLoader) or OCR (Tesseract)
      ↓
Chunk text → Generate embeddings → Store in ChromaDB
      ↓
Run 6 parallel retrieval queries for full document coverage
      ↓
LLM analysis (temperature=0) against Indian tax law rules
      ↓
Structured findings — every claim backed by a page citation
      ↓
CA can ask follow-up questions — answers stay grounded
in the same document content
```

---

## Core Design Principles

**1. Citation or it doesn't exist.**
Every finding must reference its exact location in the document (`[Page X]`). If the system cannot cite a source, the finding is dropped — not included.

**2. No fabricated numbers.**
Amounts, dates, and names are only reported if they appear verbatim in the document. Nothing is rounded, estimated, or inferred.

**3. Uncertainty over guessing.**
Ambiguous transactions are marked `"Requires CA verification"` rather than the model making a determination it isn't qualified to make.

**4. Deterministic output.**
The LLM runs at `temperature=0` for analysis — consistency and accuracy matter more than creative variation when the output affects financial decisions.

---

## Features

### 📄 Universal Document Processing
- Automatically detects text-based PDFs vs. scanned PDFs vs. images
- Text PDFs parsed directly via `PyPDFLoader`
- Scanned PDFs and images processed through Tesseract OCR
- Both paths converge into the same chunk format — consistent downstream processing

### 🧠 RAG-Based Analysis Engine
- Documents embedded using `sentence-transformers/all-MiniLM-L6-v2`
- Stored in ChromaDB with per-document collections
- 6 independent retrieval queries run per document (cash transactions, vendor payments, related-party transactions, foreign currency, duplicates, structuring patterns) for broad coverage instead of a single narrow search
- Results deduplicated before analysis

### ⚖️ Built on Real Indian Tax Law
The analysis engine checks specifically for:

| Category | Rule Reference |
|---|---|
| Large cash transactions | Section 269ST (₹2,50,000 threshold) |
| Professional fee TDS | Section 194J |
| Contractor payment TDS | Section 194C |
| Rent TDS | Section 194I |
| Foreign transactions | FEMA |
| GST input credit risk | Unregistered vendor detection |

### 💬 Document-Grounded Chat
After the automated analysis, CAs can ask natural-language follow-up questions. Every answer is restricted to the uploaded document's content, returned with supporting evidence and citations — never general knowledge.

### 🔄 Asynchronous Processing Pipeline
Uploads return immediately with a `document_id`. Processing (OCR → chunking → embedding → vector store creation) runs as a background task, with status tracked in PostgreSQL at every stage:

```
pending → processing → complete / failed
```

Frontend polls `/documents/{id}/status` to track progress.

---

## Tech Stack

| Layer | Technology |
|---|---|
| API Framework | FastAPI |
| Database | PostgreSQL + SQLAlchemy + Alembic |
| Vector Store | ChromaDB |
| Embeddings | sentence-transformers (all-MiniLM-L6-v2) |
| LLM | Google Gemini 1.5 Flash (via LangChain) |
| OCR | Tesseract + PyMuPDF |
| PDF Parsing | PyPDFLoader |
| Containerization | Docker (PostgreSQL service) |

---

## Project Structure

```
DocuMind/
│
├── app/
│   └── main.py                  # FastAPI app entry point, CORS, router registration
│
├── core/
│   ├── analysis_engine.py       # CA analysis prompts, RAG retrieval, LLM calls
│   └── chunking.py              # PDF/OCR text extraction, chunking, vector store creation
│
├── routers/
│   ├── auth.py                  # Authentication routes
│   └── documents.py             # Upload, status polling, document listing
│
├── database/
│   ├── models.py                # SQLAlchemy models (User, Document, VectorStore, Chat, BillingPlan)
│   ├── schemas.py                # Pydantic schemas
│   ├── crud.py                   # Database operations
│   └── database.py               # DB session and engine setup
│
├── helpers/
│   ├── file_precessing.py       # Background processing pipeline orchestration
│   ├── pdf_type.py              # Scanned vs. text PDF detection
│   ├── dependencies.py
│   └── user_input_validation.py
│
├── alembic/                      # Database migrations
├── docker-compose.yml            # PostgreSQL container setup
├── pyproject.toml                # Project dependencies
└── .env                          # Environment variables (not committed)
```

---

## Database Schema

| Table | Purpose |
|---|---|
| `users` | CA accounts |
| `documents` | Uploaded files with processing status |
| `vector_stores` | ChromaDB collection metadata per document |
| `chats` | Conversation threads per document |
| `chat_messages` | Individual messages with citations (JSONB) |
| `billing_plans` | Subscription tiers — built in from day one |

---

## Setup

### 1. Clone and install dependencies

```bash
git clone <repo-url>
cd DocuMind
pip install -e .
```

### 2. Start PostgreSQL

```bash
docker-compose up -d
```

### 3. Configure environment variables

Create a `.env` file:

```
DATABASE_URL=postgresql://documind:documind@localhost:5432/documind
GOOGLE_API_KEY=your_gemini_api_key
CHROMA_PERSIST_DIR=./chroma_store
```

### 4. Run database migrations

```bash
alembic upgrade head
```

### 5. Install Tesseract OCR

**Windows:** Download from [UB-Mannheim Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) and ensure the path matches `helpers/pdf_type.py`

**Linux:**
```bash
sudo apt install tesseract-ocr
```

### 6. Run the server

```bash
uvicorn app.main:app --reload
```

API available at `http://localhost:8000` — interactive docs at `http://localhost:8000/docs`

---

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/documents/upload` | Upload a document for analysis |
| `GET` | `/documents/` | List all documents for the user |
| `GET` | `/documents/{document_id}/status` | Poll processing status |

> More endpoints (chat, analysis retrieval, auth) are under active development.

---

## Roadmap

- [x] Document upload and background processing pipeline
- [x] OCR fallback for scanned documents
- [x] RAG-based CA analysis engine with citation enforcement
- [x] Document-grounded follow-up chat
- [ ] User authentication and session management
- [ ] Frontend dashboard
- [ ] Billing and subscription integration
- [ ] Multi-document comparison
- [ ] Export analysis reports as PDF

**Target: First version launch — July 21, 2026**

---

## Status

This is an early-stage product under active development, built to solve a real workflow problem for Indian CAs. Not yet production-deployed.