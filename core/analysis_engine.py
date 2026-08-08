"""
CA Document Analysis Engine — DocuMind Core
Replaces chat_with_gemini.py and chat_with_groq.py entirely.
This is the actual product — the CA-specific analysis with citations.
"""

import os
from langchain_groq import ChatGroq
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_community.vectorstores import Chroma
from database.schemas import SystemMessage, HumanMessage


def get_groq_model_name() -> str:
    """Return the Groq model name, allowing override via environment."""
    return os.getenv("GROQ_MODEL_NAME", "llama-3.1-8b-instant")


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


# ── ANALYSIS PROMPT ──────────────────────────────────────────────
# The complete task given to the AI for Layer 1 auto-analysis

CA_ANALYSIS_PROMPT = """
DOCUMENT CONTENT FOR ANALYSIS:
{document_context}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
ANALYSIS TASK — Indian CA Document Review
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Analyze the document content above and identify ALL of the following.
For each finding you MUST provide the citation from the section header.
If a category has no findings, write exactly: "None found in retrieved sections."

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
SECTION 1 — HIGH RISK (Immediate Attention Required)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

1A. CASH TRANSACTIONS ABOVE ₹2,50,000 (Section 68 / Section 269ST Risk)
    List every cash deposit or withdrawal above ₹2,50,000.
    Format: Date | Amount | Type (deposit/withdrawal) | Citation

1B. ROUND FIGURE TRANSACTIONS ABOVE ₹1,00,000 (Accommodation Entry Risk)
    Transactions that are exact round numbers (₹5,00,000 / ₹10,00,000 etc.)
    Format: Date | Amount | Payee or Payer | Citation

1C. PAYMENTS TO UNREGISTERED VENDORS (GST Input Tax Credit Risk)
    Payments where vendor name appears without any GSTIN reference.
    Format: Date | Amount | Vendor Name | Citation

1D. RELATED PARTY TRANSACTIONS (Transfer Pricing Risk)
    Payments to individuals with same surname as account holder.
    Transactions to entities with similar name to the account entity.
    Format: Date | Amount | Party Name | Relationship Indicator | Citation

1E. DUPLICATE OR NEAR-DUPLICATE TRANSACTIONS
    Same amount to same party within 7 days.
    Format: Date 1 | Date 2 | Amount | Party | Citation 1 | Citation 2

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
SECTION 2 — MEDIUM RISK (Review Recommended)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

2A. WEEKEND OR HOLIDAY TRANSACTIONS ABOVE ₹50,000
    Transactions on Saturday or Sunday above ₹50,000.
    Format: Date | Day | Amount | Party | Citation

2B. JUST-BELOW-THRESHOLD TRANSACTIONS (Structuring Pattern)
    Transactions ending in 999 or 998 (e.g. ₹2,49,999 / ₹49,999).
    Format: Date | Amount | Party | Citation

2C. FREQUENT SMALL TRANSACTIONS TO SAME PARTY
    Same party receiving 3 or more transactions in one month,
    each below ₹50,000 but total exceeding ₹1,50,000.
    Format: Party Name | Count | Total Amount | Date Range | Citation

2D. UNUSUALLY LARGE SINGLE TRANSACTIONS
    Any transaction above 20% of the visible monthly total.
    Format: Date | Amount | Percentage of Total | Party | Citation

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
SECTION 3 — COMPLIANCE FLAGS (For CA Records)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

3A. TDS-APPLICABLE PAYMENTS
    Professional fees above ₹30,000 (Section 194J)
    Contractor payments above ₹30,000 (Section 194C)
    Rent above ₹20,000 per month (Section 194I)
    Format: Date | Amount | Likely Category | Applicable Section | Citation

3B. FOREIGN CURRENCY OR INTERNATIONAL TRANSACTIONS
    Any entry mentioning USD, EUR, GBP, or foreign entity names.
    Format: Date | Amount | Currency | Party | Citation

3C. LOAN OR ADVANCE TRANSACTIONS
    Credits described as loan received or advance.
    Debits described as loan repayment or advance given.
    Format: Date | Amount | Party | Type | Citation

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
SECTION 4 — DOCUMENT SUMMARY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

4A. DOCUMENT TYPE: Bank Statement / GST Return / Audit Report / Invoice / Other
4B. PERIOD COVERED: From [date] to [date] — only if explicitly in document
4C. ACCOUNT OR ENTITY NAME: Exactly as it appears — do not guess
4D. TOTAL CREDITS (if visible): ₹amount | Citation
4E. TOTAL DEBITS (if visible): ₹amount | Citation
4F. CLOSING BALANCE (if visible): ₹amount | Citation
4G. ANOMALY COUNT: High Risk: X | Medium Risk: X | Compliance Flags: X
4H. OVERALL RISK: LOW / MEDIUM / HIGH — one sentence justification

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
BEFORE YOU RESPOND — CHECK:
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
□ Every finding has a [Page X] citation from the section headers above
□ Every amount is quoted exactly as it appears in the document
□ Nothing is inferred or assumed — only what is explicitly in the text
□ Ambiguous findings are marked "Requires CA verification"
□ If a section has no findings, it says "None found in retrieved sections"
"""


# ── CHAT PROMPT ──────────────────────────────────────────────────
# Used for Layer 2 follow-up questions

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


# ── LAYER 1 — AUTO ANALYSIS ──────────────────────────────────────

def run_document_analysis(collection_name: str) -> dict:
    """
    Run full CA analysis on an uploaded document.
    Called by background task after vector store is created.

    Uses 6 different retrieval queries to get broad document coverage.
    Deduplicates chunks so same content isn't analyzed twice.
    """

    # Multiple queries = better coverage across the full document
    retrieval_queries = [
        "cash deposits withdrawals large transactions amounts rupees",
        "vendor payments professional fees contractor rent supplier",
        "loan advance related party transactions same name",
        "foreign currency international USD EUR transactions FEMA",
        "duplicate transactions same party repeated payments",
        "round figure suspicious transactions structuring threshold",
    ]

    all_chunks = []
    seen_ids = set()

    for query in retrieval_queries:
        chunks = retrieve_chunks(collection_name, query, n_results=5)
        for chunk in chunks:
            chunk_id = f"{chunk['page']}_{chunk['chunk_index']}"
            if chunk_id not in seen_ids:
                all_chunks.append(chunk)
                seen_ids.add(chunk_id)

    if not all_chunks:
        return {
            "error": "No content retrieved from vector store. Document may be empty.",
            "raw_analysis": None
        }

    document_context = format_chunks_for_prompt(all_chunks)
    task_prompt = CA_ANALYSIS_PROMPT.format(document_context=document_context)

    llm = ChatGroq(
        model=get_groq_model_name(),
        temperature=0,          # CRITICAL — eliminates randomness and hallucinations
        groq_api_key=os.getenv("GROQ_API_KEY"),
        max_tokens=8192
    )

    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=task_prompt)
    ]

    response = llm.invoke(messages)

    return {
        "raw_analysis": response.content,
        "chunks_analyzed": len(all_chunks),
        "collection_name": collection_name,
        "error": None
    }


# ── LAYER 2 — FOLLOW-UP CHAT ─────────────────────────────────────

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
        user_question: The CA's question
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
        "error": None
    }