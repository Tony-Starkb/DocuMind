# DocuMind

**AI document analysis for Indian Chartered Accountants.**

DocuMind helps CAs process bank statements, GST returns, invoices, and financial documents by extracting text, applying deterministic compliance rules, storing embeddings in ChromaDB, and offering follow-up chat and export capabilities.

---

## What It Does Today

- Uploads text PDFs, scanned PDFs, JPG, and PNG files
- Detects scanned vs text documents and applies OCR when needed
- Extracts the full document text as the single source of truth
- Runs deterministic rule-based findings on the raw text
- Creates ChromaDB vector stores for retrieval-based follow-up analysis
- Provides authenticated endpoints for documents, analysis, chat, billing, and export
- Extracts bank-statement tables and creates a structured Excel workbook

---

## Core Design Principles

- **Grounded in document text.** All analysis is derived from the extracted document content, not from external knowledge.
- **Deterministic status flow.** Documents move through `pending → processing → complete / failed`.
- **Separation of concerns.** Text extraction, rule analysis, embedding, and retrieval are distinct pipeline stages.
- **User-owned documents.** All document, chat, and analysis access is guarded by JWT-based auth.

---

## Current Capabilities

### Document Upload and Processing
- Saves uploads to `upload-pdf/`
- Background processing uses `helpers/file_precessing.py`
- Text-based PDFs use `PyPDFLoader`
- Scanned PDFs and images use `pytesseract` OCR
- Both extraction paths produce the same unified raw text
- The same text is used for deterministic findings and Chroma embeddings

### Bank Statement Excel Processing
- Supports bank statements with columns such as `Tran Date`, `Chq No`, `Particulars`, `Debit`, `Credit`, `Balance`, and `Init.Br`
- Normalizes common PDF-extracted header variations
- Separates credit and debit transactions and groups them by party, year, and month
- Creates an Excel workbook beside each uploaded PDF in `upload-pdf/`, using the same unique filename with an `.xlsx` extension
- The workbook contains `Credit`, `Debit`, `Credit Summary`, `Debit Summary`, and `Combined Summary` sheets
- The workbook is currently stored on the server filesystem; a dedicated workbook download endpoint is not yet available

### Analysis and Chat
- `/analysis/{document_id}` returns the document analysis when processing is complete
- `/chat/{chat_id}` sends follow-up questions and returns grounded answers
- Chat preserves conversation history and validates user ownership

### Auth and User Flow
- Signup and login
- Access token via JWT
- Refresh tokens stored in SQLite and delivered via HTTP-only cookie
- Logout revokes refresh token
- Password reset via email token flow

### Billing and Subscription Read Paths
- Active plans available at `/billing/plans`
- Current user subscription at `/billing/subscription`

### Export
- Export completed analysis as PDF from `/extract/{document_id}`

---

## Tech Stack

| Layer | Technology |
|---|---|
| API | FastAPI |
| Database | SQLite + SQLAlchemy + Alembic |
| Vector Store | ChromaDB |
| Embeddings | sentence-transformers/all-MiniLM-L6-v2 |
| LLM | Groq via `langchain-groq` |
| OCR | Tesseract via `pytesseract` |
| PDF parsing | PyPDFLoader |
| Bank table extraction | `tabula-py` |
| Excel generation | `pandas` + `openpyxl` |
| Container | Docker Compose (optional; SQLite is file-based) |

---

## Project Structure

```
DocuMind/
├── app/
│   └── main.py
├── core/
│   ├── analysis_engine.py
│   ├── before_analysis.py
│   ├── chunking.py
│   └── pandas_file.py
├── routers/
│   ├── auth.py
│   ├── billing.py
│   ├── chat.py
│   ├── documents.py
│   ├── extract.py
│   └── analysis.py
├── database/
│   ├── database.py
│   ├── crud.py
│   ├── models.py
│   └── schemas.py
├── helpers/
│   ├── dependencies.py
│   ├── file_precessing.py
│   ├── password_hashing.py
│   ├── pdf_export.py
│   ├── pdf_type.py
│   └── validation.py
├── alembic/
├── docker-compose.yml
├── pyproject.toml
├── requirements.txt
└── .env
```

---

## Database Schema

| Table | Purpose |
|---|---|
| `users` | CA accounts |
| `documents` | Uploaded files and processing status |
| `vector_stores` | ChromaDB collection metadata per document |
| `chats` | Follow-up chat sessions per document |
| `chat_messages` | Chat transcripts and citations |
| `billing_plans` | Active subscription plans |
| `user_subscriptions` | User plan subscriptions and usage |
| `analysis` | Persisted full analysis reports |
| `findings` | Rule-engine findings stored per document |
| `refresh_token` | Persisted refresh tokens |
| `password_refresh` | Password reset tokens |

---

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| POST | `/auth/sign-up` | Register a new user |
| POST | `/auth/login` | Authenticate and receive access token |
| PUT | `/auth/refresh` | Refresh access token using refresh token cookie |
| POST | `/auth/logout` | Revoke refresh token |
| POST | `/auth/forgot-password` | Send password reset email |
| POST | `/auth/reset-password` | Reset password with token |
| POST | `/documents/upload` | Upload a document for analysis |
| GET | `/documents/` | List current user documents |
| GET | `/documents/{document_id}/status` | Get processing status |
| GET | `/analysis/{document_id}` | Retrieve document analysis report |
| GET | `/extract/{document_id}` | Download analysis as PDF |
| POST | `/chat/{chat_id}` | Ask a follow-up question |
| GET | `/chat/{chat_id}` | Get chat history |
| GET | `/billing/plans` | List active billing plans |
| GET | `/billing/subscription` | Get current subscription status |

---

## Environment Variables

Required:

- `DATABASE_URL`
- `SECRET_KEY`
- `ALGORITHM`
- `ACCESS_TOKEN_EXPIRE_MINUTES`
- `REFRESH_TOKEN_EXPIRE_DAYS`
- `PASSWORD_TOKEN_EXPIRE_MINUTES`
- `EMAIL_USER`
- `EMAIL_PASS`
- `SMTP_SERVER`
- `SMTP_PORT`

Optional:

- `CHROMA_PERSIST_DIR` (default: `./chroma_store`)

---

## Setup

### 1. Clone and install dependencies

```bash
git clone <repo-url>
cd DocuMind
pip install -e .
```

### 2. Configure SQLite

SQLite is file-based, so no database service or container is required.

### 3. Configure environment variables

Create a `.env` file at the repo root:

```bash
DATABASE_URL=sqlite:///./documind.db
SECRET_KEY=your_secret_key
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=15
REFRESH_TOKEN_EXPIRE_DAYS=7
PASSWORD_TOKEN_EXPIRE_MINUTES=30
EMAIL_USER=you@example.com
EMAIL_PASS=your-email-password
SMTP_SERVER=smtp.example.com
SMTP_PORT=465
CHROMA_PERSIST_DIR=./chroma_store
```

### 4. Install Tesseract OCR

**Windows:** install Tesseract and ensure `pytesseract` can access the executable.

**Linux:**

```bash
sudo apt install tesseract-ocr
```

### 5. Install Java for bank-statement extraction

`tabula-py` requires a Java runtime. Install Java and confirm it is available:

```bash
java -version
```

### 6. Run database migrations

```bash
alembic upgrade head
```

### 7. Start the API server

```bash
uvicorn app.main:documind --reload
```

Open `http://localhost:8000/docs` for interactive API docs.

---

## Notes

- Uploads are saved under `upload-pdf/`.
- After a bank-statement PDF upload, the Excel result is saved as `upload-pdf/<uploaded-file-id>.xlsx`.
- PDFs uploaded before Excel export was enabled must be processed again to create their `.xlsx` file.
- Processing first extracts full text, then runs deterministic rules and creates Chroma embeddings from the same raw text.
- The analysis endpoint persists results in the `analysis` table.
- Refresh tokens and password reset tokens are stored in SQLite.

## Troubleshooting

### Excel file is not created

Ensure the project virtual environment has the Excel writer installed:

```bash
pip install openpyxl
```

Also confirm Java is installed for `tabula-py`.

### Windows pandas import errors

Pandas, Tabula, and OCR dependencies are loaded when their processing functions run instead of during API startup. This keeps the server startup path available when a Windows security policy blocks a native dependency. The bank-statement feature still requires a working pandas installation in the project virtual environment.

---

## Status

The backend API is implemented and the core document ingestion pipeline is active. Auth, billing read endpoints, chat, analysis retrieval, and PDF export are available. UI and deeper subscription enforcement remain in progress.
