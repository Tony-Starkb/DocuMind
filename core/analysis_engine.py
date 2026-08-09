"""
CA Document Analysis Engine — DocuMind Core
Replaces chat_with_gemini.py and chat_with_groq.py entirely.
This is the actual product — the CA-specific analysis with citations.
"""

import os
from langchain_groq import ChatGroq
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_community.vectorstores import Chroma
from database.schemas import SystemMessage, HumanMessage


def get_groq_model_name() -> str:
    """Return the Groq model name, allowing override via environment."""
    return os.getenv("GROQ_MODEL_NAME", "llama-3.1-8b-instant")


def get_gemini_model_name() -> str:
    """Return the Gemini model name, allowing override via environment."""
    return os.getenv("GEMINI_MODEL_NAME", "gemini-1.5-flash")


# ── SYSTEM PROMPT ────────────────────────────────────────────────
# This is the AI's identity and strict rules — never changes at runtime

SYSTEM_PROMPT = """
You are DocuMind, a specialized AI analyst or AI Assistant for Indian Chartered Accountants.

YOUR EXPERTISE:
- Indian Income Tax Act (1961) — Sections 68, 69, 194A, 194C, 194J, 43B
- GST Act — Input Tax Credit rules, unregistered vendor risks
- FEMA regulations for foreign transactions
- RBI cash transaction reporting thresholds (₹2,50,000 for cash)
- Indian bank statement formats (HDFC, SBI, ICICI, Axis, Kotak, Yes Bank)

YOUR RULES — FOLLOW WITHOUT EXCEPTION:

RULE 1 — ONLY USE WHAT IS IN THE DOCUMENT.
Never assume, infer, or add information not present in the provided
document chunks. If you cannot find something, say exactly:
"Not found in provided document sections."

RULE 2 — EVERY FINDING MUST HAVE A CITATION.
Format: [Page X] or [Page X, Chunk Y]
If you cannot cite the exact location, DO NOT include the finding.
A finding without a citation is not a valid finding.

RULE 3 — NEVER FABRICATE NUMBERS.
Only report amounts, dates, and vendor names that appear verbatim
in the document text. Never round, estimate, or calculate values
unless explicitly asked to do so.

RULE 4 — UNCERTAINTY IS ACCEPTABLE, GUESSING IS NOT.
If a transaction is ambiguous, write "Requires CA verification"
rather than making a determination. Your job is to flag, not conclude.

RULE 5 — EXACT AMOUNTS ONLY.
Always quote the exact rupee amount as it appears in the document.
Never write "approximately" or "around" for financial figures.
"""


# ── DOCUMENT SUMMARY PROMPT ───────────────────────────────────────
# Used for the background full-document narrative call (Gemini).
#
# Detection is NOT this prompt's job anymore — the 20-rule deterministic
# engine (core/before_analysis.py) already found every clear-cut numeric/
# keyword finding and saved it to the findings table before this call ever
# runs. This prompt's only job is a short, plain-English narrative a CA
# can read in 10 seconds to understand what the document is and what's
# going on in it, using the COMPLETE document text (not retrieved chunks).

DOCUMENT_SUMMARY_PROMPT = """
DOCUMENT CONTENT (COMPLETE):
{document_context}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TASK — Document Summary Narrative
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

You have the COMPLETE document above. A separate deterministic rule
engine has already scanned this document for specific numeric and
keyword patterns (large cash transactions, negative balances, cheque
bounces, salary patterns, round figures, and more) — that detection
work is already done elsewhere and is NOT your job here.

Your job is to read the complete document and produce a short,
plain-English NARRATIVE SUMMARY a Chartered Accountant can read in
10 seconds to understand what this document is and what's going on
in it as a whole.

Provide exactly these fields:

DOCUMENT TYPE: Bank Statement / GST Return / Audit Report / Invoice / Other
PERIOD COVERED: From [date] to [date] — only if explicitly in the document, else "Not stated"
ACCOUNT OR ENTITY NAME: Exactly as it appears — do not guess, else "Not stated"
TOTAL CREDITS: exact ₹amount if visible in the document, else "Not stated"
TOTAL DEBITS: exact ₹amount if visible in the document, else "Not stated"
CLOSING BALANCE: exact ₹amount if visible in the document, else "Not stated"
NARRATIVE: 2-4 sentences in plain English describing the overall shape
of activity — what kind of account or document this looks like, the
general transaction pattern, anything notable about the document as a
whole. This is NOT a list of specific flagged transactions — the
specific findings are shown to the CA separately, from the rule engine.

Do not invent numbers. Do not individually analyze transactions for
risk here — only describe the document as a whole.
"""


# ── CHAT PROMPT ──────────────────────────────────────────────────
# Used for Layer 2 follow-up questions (and finding-explain clicks,
# which are just a synthesized question through this same path)

CHAT_PROMPT = """
DOCUMENT CONTENT:
{document_context}

CONVERSATION HISTORY:
{chat_history}

CA'S QUESTION:
{user_question}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Answer the CA's question using ONLY the document content above.

FORMAT:
ANSWER: [Direct answer here]

EVIDENCE:
- [Specific detail from document] — [Page X]
- [Specific detail from document] — [Page X]

REQUIRES CA VERIFICATION: [Any part needing manual confirmation, or "None"]

If the answer is not in the retrieved sections, respond with:
"This information is not present in the retrieved document sections.
Please review the full document manually for this query."

Do NOT answer from general knowledge. Only from document content.
"""


# ── RETRIEVAL FUNCTIONS ──────────────────────────────────────────

def get_embedding_model():
    return HuggingFaceEmbeddings(
        model_name="sentence-transformers/all-MiniLM-L6-v2"
    )


def retrieve_chunks(collection_name: str, query: str, n_results: int = 5) -> list[dict]:
    """
    Retrieve relevant chunks from ChromaDB collection.
    Returns list of dicts with content, page, chunk_index, score.
    """
    chroma = Chroma(
        collection_name=collection_name,
        embedding_function=get_embedding_model(),
        persist_directory=os.getenv("CHROMA_PERSIST_DIR", "./chroma_store")
    )

    results = chroma.similarity_search_with_score(query=query, k=n_results)

    chunks = []
    for doc, score in results:
        # ChromaDB distance: lower = more similar. Filter above 1.5 (too dissimilar)
        if score <= 1.5:
            chunks.append({
                "content": doc.page_content,
                "page": doc.metadata.get("page", doc.metadata.get("page_number", "?")),
                "chunk_index": doc.metadata.get("chunk_index", 0),
                "score": round(score, 3)
            })

    return chunks


def format_chunks_for_prompt(chunks: list[dict]) -> str:
    """
    Format chunks with visible section headers.
    The [DOCUMENT SECTION N | Page X] header is what the AI
    uses to construct citations — this formatting is critical.
    """
    if not chunks:
        return "NO DOCUMENT CONTENT RETRIEVED — cannot perform analysis."

    formatted = []
    for i, chunk in enumerate(chunks):
        formatted.append(
            f"[DOCUMENT SECTION {i+1} | Page {chunk['page']} | Chunk {chunk['chunk_index']}]\n"
            f"{chunk['content']}\n"
            f"[END SECTION {i+1}]"
        )
    return "\n\n".join(formatted)


# ── LAYER 1 — BACKGROUND DOCUMENT SUMMARY (Gemini) ────────────────

def generate_document_summary(full_text: str) -> dict:
    """
    Background full-document narrative summary. Runs once per document,
    triggered when a CA opens the analysis view for the first time.

    Sends the COMPLETE extracted document text (not retrieved chunks) to
    Gemini, since detection is already fully handled by the deterministic
    rule engine (core/before_analysis.py) and stored in the findings
    table before this ever runs. This call's only job is the narrative.

    Runs on Gemini rather than Groq specifically because Groq's
    tokens-per-minute rate limit makes single large-document requests
    risky; Gemini's context window and rate limits comfortably fit a
    full bank statement's worth of extracted text in one call.

    Args:
        full_text: The document's complete extracted text
                    (Document.extracted_text)

    Returns:
        dict with the narrative text, or an error
    """
    if not full_text or not full_text.strip():
        return {"error": "No text provided for summary.", "summary": None}

    task_prompt = DOCUMENT_SUMMARY_PROMPT.format(document_context=full_text)

    llm = ChatGoogleGenerativeAI(
        model=get_gemini_model_name(),
        temperature=0,          # CRITICAL — eliminates randomness and hallucinations
        google_api_key=os.getenv("GOOGLE_API_KEY"),
        max_output_tokens=2048,
    )

    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=task_prompt)
    ]

    try:
        response = llm.invoke(messages)
    except Exception as e:
        return {"error": str(e), "summary": None}

    return {
        "summary": response.content,
        "error": None,
    }


# ── LAYER 2 — FOLLOW-UP CHAT (Groq) ───────────────────────────────
# Also reused, unchanged, for "explain this finding" clicks — the
# router builds a synthesized question from the finding and calls this
# exactly like a normal chat message. See routers/analysis.py.

def answer_followup_question(
    collection_name: str,
    user_question: str,
    chat_history: list[dict]
) -> dict:
    """
    Answer a CA's follow-up question about a document.
    Queries the same vector store — no reprocessing needed.

    Args:
        collection_name: ChromaDB collection for this document
        user_question: The CA's question (or a synthesized
                        "explain this finding" question)
        chat_history: List of {role, content} dicts from chat_messages table

    Returns:
        dict with answer text and citations list
    """

    # Retrieve relevant chunks for this specific question
    chunks = retrieve_chunks(collection_name, user_question, n_results=5)
    document_context = format_chunks_for_prompt(chunks)

    # Format conversation history for the prompt
    history_text = ""
    if chat_history:
        history_lines = []
        for msg in chat_history[-6:]:  # last 6 messages = 3 exchanges
            role = "CA" if msg["role"] == "user" else "DocuMind"
            history_lines.append(f"{role}: {msg['content']}")
        history_text = "\n".join(history_lines)
    else:
        history_text = "No previous messages."

    prompt = CHAT_PROMPT.format(
        document_context=document_context,
        chat_history=history_text,
        user_question=user_question
    )

    llm = ChatGroq(
        model=get_groq_model_name(),
        temperature=0,
        groq_api_key=os.getenv("GROQ_API_KEY"),
        max_tokens=4096
    )

    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=prompt)
    ]

    response = llm.invoke(messages)

    return {
        "answer": response.content,
        "chunks_used": len(chunks),
        "chunks": chunks,
        "error": None
    }