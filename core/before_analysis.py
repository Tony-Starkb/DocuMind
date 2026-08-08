"""
before_analysis.py

Deterministic Python rule engine for DocuMind.

This runs BEFORE the LLM step. Every function here takes the raw text
extracted from a document (PDF text extraction or OCR output for scanned
pages/images) as a single string, and returns ALL matching findings from
that document -- not just the first match. A bank statement can trigger
the same rule many times (e.g. 5 separate large cash deposits), and every
one of them should be reported.

These findings are meant to be:
  1. Stored in the DB as-is (caller's responsibility), and
  2. Later handed to the AI layer as pre-computed facts, so Gemini only
     has to explain *why* a finding matters and never has to re-detect
     what Python can already detect with 100% consistency.

--------------------------------------------------------------------------
IMPORTANT — read before wiring this into the pipeline
--------------------------------------------------------------------------
The functions below parse UNSTRUCTURED text with regex, because that is
the only input available at this point in the pipeline. There is no
guarantee of clean columns (Date | Narration | Debit | Credit | Balance)
after OCR/PDF text extraction -- bank statement layouts vary a lot.

`extract_transactions()` is a best-effort line parser: it looks for a
date and one or more amounts on the same line and tries to work out
mode / debit / credit / balance from context keywords. It WILL need
tuning once you test it against real bank statement text (different
banks format narrations differently). Treat it as a first pass.

Page tracking: if your upstream OCR/extraction step inserts a page
marker line like "[PAGE 3]" or "PAGE: 3" between pages, this file will
pick it up and tag every finding with the correct page number. If no
page markers are present in the text you pass in, `page` will just stay
at 1 for the whole document -- you'll want to add those markers upstream
in helpers/file_precessing.py or core/chunking.py if page-level citation
matters (and per your plan, it does, for click-to-evidence).

"row" in each finding is the line number within the text block you
passed in -- not a literal bank statement row number, since we don't
have a structured table to count rows from.
"""

import re
from datetime import datetime, timedelta
from typing import Optional


# ---------------------------------------------------------------------------
# CONFIG — move this to DB-backed per-firm settings later without touching
# any of the rule logic below. Every rule function accepts a `config` dict
# that overrides these defaults for a single call.
# ---------------------------------------------------------------------------

DEFAULT_CONFIG = {
    "large_cash_deposit":        {"enabled": True, "threshold": 200000, "severity": "HIGH"},
    "large_cash_withdrawal":     {"enabled": True, "threshold": 200000, "severity": "HIGH"},
    "negative_balance":          {"enabled": True, "severity": "HIGH"},
    "cheque_bounce":             {"enabled": True, "severity": "HIGH"},
    "sudden_income_spike":       {"enabled": True, "multiplier": 2.0, "severity": "HIGH"},
    "salary_detection":          {"enabled": True, "severity": "MEDIUM"},
    "salary_missing":            {"enabled": True, "min_months_present": 5, "severity": "MEDIUM"},
    "duplicate_transactions":    {"enabled": True, "severity": "MEDIUM"},
    "round_figure_transactions": {"enabled": True, "threshold": 100000, "severity": "MEDIUM"},
    "frequent_cash_deposits":    {"enabled": True, "count": 10, "window_days": 7, "severity": "MEDIUM"},
    "frequent_cash_withdrawals": {"enabled": True, "count": 10, "window_days": 7, "severity": "MEDIUM"},
    "high_value_upi":            {"enabled": True, "threshold": 100000, "severity": "MEDIUM"},
    "multiple_txn_same_person":  {"enabled": True, "count": 20, "severity": "MEDIUM"},
    "dormant_account":           {"enabled": True, "dormant_days": 90, "severity": "MEDIUM"},
    "loan_emi_detection":        {"enabled": True, "severity": "MEDIUM"},
    "recurring_bills":           {"enabled": True, "severity": "LOW"},
    "investment_detection":      {"enabled": True, "severity": "LOW"},
    "insurance_premium":         {"enabled": True, "severity": "LOW"},
    "credit_card_payment":       {"enabled": True, "severity": "LOW"},
    "rental_income":             {"enabled": True, "severity": "LOW"},
}


# ---------------------------------------------------------------------------
# SHARED PARSING HELPERS
# ---------------------------------------------------------------------------

_PAGE_MARKER_RE = re.compile(r'^\s*\[?\s*PAGE\s*[:#]?\s*(\d+)\s*\]?\s*$', re.IGNORECASE)

_DATE_RE = re.compile(
    r'(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{2,4})'
)

_AMOUNT_RE = re.compile(r'(?<![\d.])-?\d[\d,]*(?:\.\d{1,2})?(?![\d])')

_CASH_RE = re.compile(r'\bCASH\b', re.IGNORECASE)
_UPI_RE = re.compile(r'\bUPI\b', re.IGNORECASE)
_BANK_TRANSFER_RE = re.compile(r'\b(NEFT|RTGS|IMPS)\b', re.IGNORECASE)
_CHEQUE_RE = re.compile(r'\b(CHEQUE|CHQ)\b', re.IGNORECASE)

_CREDIT_HINTS_RE = re.compile(r'\b(CREDIT(ED)?|DEPOSIT(ED)?|CR|RECEIVED)\b', re.IGNORECASE)
_DEBIT_HINTS_RE = re.compile(r'\b(DEBIT(ED)?|WITHDRAW(AL|N)?|DR|PAID)\b', re.IGNORECASE)

_DATE_FORMATS = [
    "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d-%m-%y",
    "%d %b %Y", "%d %B %Y", "%d %b %y", "%d %B %y",
    "%m/%d/%Y", "%Y-%m-%d",
]


def _parse_amount(raw: str) -> float:
    return float(raw.replace(",", ""))


def _parse_date(date_str: str) -> Optional[datetime]:
    date_str = date_str.strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(date_str, fmt)
        except ValueError:
            continue
    return None


def _iter_lines_with_page(text: str):
    """Yield (line_number, page, line) for every non-page-marker line in text."""
    current_page = 1
    for line_number, line in enumerate(text.splitlines(), start=1):
        marker = _PAGE_MARKER_RE.match(line)
        if marker:
            current_page = int(marker.group(1))
            continue
        yield line_number, current_page, line


def extract_transactions(text: str) -> list:
    """
    Best-effort parse of transaction-looking lines out of raw document text.

    Returns a list of dicts:
        {
            "line_number": int,   # position of this line in the text block
            "page": int,          # from [PAGE n] markers if present, else 1
            "raw_line": str,
            "date_raw": str,      # date exactly as matched in the text
            "mode": "CASH" | "UPI" | "BANK_TRANSFER" | "CHEQUE" | "OTHER",
            "debit": float | None,
            "credit": float | None,
            "balance": float | None,
            "amounts_found": list[float],  # every number found on the line
        }

    A line only becomes a transaction candidate if it has a date AND at
    least one amount-looking number after the date text is stripped out.
    """
    transactions = []
    for line_number, page, line in _iter_lines_with_page(text):
        date_match = _DATE_RE.search(line)
        if not date_match:
            continue

        # Strip the matched date out before scanning for amounts, so date
        # fragments (day/month/year) don't get misread as transaction amounts.
        line_without_date = line[:date_match.start()] + " " + line[date_match.end():]
        raw_amounts = _AMOUNT_RE.findall(line_without_date)
        if not raw_amounts:
            continue
        amounts = [_parse_amount(a) for a in raw_amounts]

        mode = "OTHER"
        if _CASH_RE.search(line):
            mode = "CASH"
        elif _UPI_RE.search(line):
            mode = "UPI"
        elif _BANK_TRANSFER_RE.search(line):
            mode = "BANK_TRANSFER"
        elif _CHEQUE_RE.search(line):
            mode = "CHEQUE"

        # Heuristic: if there are >=2 numbers, assume the last one is the
        # running balance and the rest are the transaction amount(s).
        if len(amounts) >= 2:
            balance = amounts[-1]
            txn_amounts = amounts[:-1]
        else:
            balance = None
            txn_amounts = amounts

        debit = credit = None
        if txn_amounts:
            if _CREDIT_HINTS_RE.search(line):
                credit = max(txn_amounts)
            elif _DEBIT_HINTS_RE.search(line):
                debit = max(txn_amounts)
            # If neither hint is present, direction is genuinely ambiguous
            # from text alone -- left as None rather than guessing wrong.

        transactions.append({
            "line_number": line_number,
            "page": page,
            "raw_line": line.strip(),
            "date_raw": date_match.group(0),
            "mode": mode,
            "debit": debit,
            "credit": credit,
            "balance": balance,
            "amounts_found": txn_amounts,
        })

    return transactions


def _make_finding(rule_id, rule_name, severity, description, evidence,
                   page=None, row=None, extra=None):
    finding = {
        "rule_id": rule_id,
        "rule_name": rule_name,
        "severity": severity,
        "description": description,
        "evidence": evidence,
        "page": page,
        "row": row,
    }
    if extra:
        finding.update(extra)
    return finding


def _cfg(rule_id, override):
    merged = {**DEFAULT_CONFIG[rule_id], **(override or {})}
    return merged


# ---------------------------------------------------------------------------
# SALARY HELPERS (shared by rules 5, 6, 7)
# ---------------------------------------------------------------------------

_SALARY_RE = re.compile(r'\b(SALARY|SAL\s*CREDIT|PAYROLL)\b', re.IGNORECASE)


def _detect_salary_transactions(text=None, transactions=None):
    txns = transactions if transactions is not None else extract_transactions(text)
    salary_txns = []
    for t in txns:
        if t["credit"] and _SALARY_RE.search(t["raw_line"]):
            salary_txns.append({**t, "parsed_date": _parse_date(t["date_raw"])})
    return salary_txns


# ---------------------------------------------------------------------------
# HIGH RISK RULES
# ---------------------------------------------------------------------------

def rule_large_cash_deposit(text: str, config: dict = None, transactions: list = None) -> list:
    """Rule 1 — Cash mode transaction with credit >= threshold."""
    cfg = _cfg("large_cash_deposit", config)
    if not cfg["enabled"]:
        return []
    txns = transactions if transactions is not None else extract_transactions(text)
    findings = []
    for t in txns:
        if t["mode"] == "CASH" and t["credit"] and t["credit"] >= cfg["threshold"]:
            findings.append(_make_finding(
                "large_cash_deposit", "Large Cash Deposit", cfg["severity"],
                f"Cash deposit of Rs. {t['credit']:,.2f} on {t['date_raw']} "
                f"exceeds the Rs. {cfg['threshold']:,} threshold.",
                t["raw_line"], t["page"], t["line_number"],
                extra={"amount": t["credit"], "date": t["date_raw"], "mode": t["mode"]},
            ))
    return findings


def rule_large_cash_withdrawal(text: str, config: dict = None, transactions: list = None) -> list:
    """Rule 2 — Cash mode transaction with debit >= threshold."""
    cfg = _cfg("large_cash_withdrawal", config)
    if not cfg["enabled"]:
        return []
    txns = transactions if transactions is not None else extract_transactions(text)
    findings = []
    for t in txns:
        if t["mode"] == "CASH" and t["debit"] and t["debit"] >= cfg["threshold"]:
            findings.append(_make_finding(
                "large_cash_withdrawal", "Large Cash Withdrawal", cfg["severity"],
                f"Cash withdrawal of Rs. {t['debit']:,.2f} on {t['date_raw']} "
                f"exceeds the Rs. {cfg['threshold']:,} threshold.",
                t["raw_line"], t["page"], t["line_number"],
                extra={"amount": t["debit"], "date": t["date_raw"], "mode": t["mode"]},
            ))
    return findings


def rule_negative_balance(text: str, config: dict = None, transactions: list = None) -> list:
    """Rule 3 — Running balance goes below zero."""
    cfg = _cfg("negative_balance", config)
    if not cfg["enabled"]:
        return []
    txns = transactions if transactions is not None else extract_transactions(text)
    findings = []
    for t in txns:
        if t["balance"] is not None and t["balance"] < 0:
            findings.append(_make_finding(
                "negative_balance", "Negative Balance", cfg["severity"],
                f"Account balance went negative (Rs. {t['balance']:,.2f}) on {t['date_raw']}.",
                t["raw_line"], t["page"], t["line_number"],
                extra={"balance": t["balance"], "date": t["date_raw"]},
            ))
    return findings


_BOUNCE_RE = re.compile(r'\b(RETURN(ED)?|BOUNCE(D)?|DISHONOU?R(ED)?|CHQ\s*RETURN)\b', re.IGNORECASE)


def rule_cheque_bounce(text: str, config: dict = None) -> list:
    """Rule 4 — Keyword scan for cheque bounce / dishonour language."""
    cfg = _cfg("cheque_bounce", config)
    if not cfg["enabled"]:
        return []
    findings = []
    for line_number, page, line in _iter_lines_with_page(text):
        if _BOUNCE_RE.search(line):
            findings.append(_make_finding(
                "cheque_bounce", "Cheque Bounce", cfg["severity"],
                "Possible cheque bounce / dishonour keyword found in transaction narration.",
                line.strip(), page, line_number,
            ))
    return findings


def rule_sudden_income_spike(text: str, config: dict = None, transactions: list = None) -> list:
    """Rule 5 — A salary credit more than `multiplier`x the average salary credit."""
    cfg = _cfg("sudden_income_spike", config)
    if not cfg["enabled"]:
        return []
    txns = transactions if transactions is not None else extract_transactions(text)
    salary_txns = [t for t in _detect_salary_transactions(transactions=txns) if t["parsed_date"]]
    if len(salary_txns) < 2:
        return []

    average_salary = sum(t["credit"] for t in salary_txns) / len(salary_txns)
    findings = []
    if average_salary <= 0:
        return []
    for t in salary_txns:
        if t["credit"] > cfg["multiplier"] * average_salary:
            findings.append(_make_finding(
                "sudden_income_spike", "Sudden Income Spike", cfg["severity"],
                f"Salary credit of Rs. {t['credit']:,.2f} on {t['date_raw']} is more than "
                f"{cfg['multiplier']}x the average salary of Rs. {average_salary:,.2f}.",
                t["raw_line"], t["page"], t["line_number"],
                extra={"amount": t["credit"], "average_salary": average_salary, "date": t["date_raw"]},
            ))
    return findings


# ---------------------------------------------------------------------------
# MEDIUM RISK RULES
# ---------------------------------------------------------------------------

def rule_salary_detection(text: str, config: dict = None, transactions: list = None) -> list:
    """Rule 6 — Every credit that looks like a salary payment."""
    cfg = _cfg("salary_detection", config)
    if not cfg["enabled"]:
        return []
    txns = transactions if transactions is not None else extract_transactions(text)
    findings = []
    for t in _detect_salary_transactions(transactions=txns):
        findings.append(_make_finding(
            "salary_detection", "Salary Credit Detected", cfg["severity"],
            f"Recurring salary credit of Rs. {t['credit']:,.2f} identified on {t['date_raw']}.",
            t["raw_line"], t["page"], t["line_number"],
            extra={"amount": t["credit"], "date": t["date_raw"]},
        ))
    return findings


def rule_salary_missing(text: str, config: dict = None, transactions: list = None) -> list:
    """Rule 7 — Salary was regular for N+ months then stops appearing before the statement ends."""
    cfg = _cfg("salary_missing", config)
    if not cfg["enabled"]:
        return []
    txns = transactions if transactions is not None else extract_transactions(text)
    salary_txns = _detect_salary_transactions(transactions=txns)

    salary_months = sorted({
        (t["parsed_date"].year, t["parsed_date"].month)
        for t in salary_txns if t["parsed_date"]
    })
    if len(salary_months) < cfg["min_months_present"]:
        return []

    all_dates = sorted(d for d in (_parse_date(t["date_raw"]) for t in txns) if d)
    if not all_dates:
        return []

    latest_doc_month = (all_dates[-1].year, all_dates[-1].month)
    last_salary_month = salary_months[-1]

    if last_salary_month == latest_doc_month:
        return []

    gap_months = ((latest_doc_month[0] - last_salary_month[0]) * 12
                  + (latest_doc_month[1] - last_salary_month[1]))
    if gap_months < 1:
        return []

    return [_make_finding(
        "salary_missing", "Salary Stopped Appearing", cfg["severity"],
        f"Salary credits were regular for {len(salary_months)} months but have not appeared "
        f"since {last_salary_month[1]:02d}/{last_salary_month[0]} "
        f"({gap_months} month(s) with no salary credit through the end of the statement).",
        evidence=None, page=None, row=None,
        extra={"months_present": len(salary_months),
               "last_salary_month": f"{last_salary_month[1]:02d}/{last_salary_month[0]}"},
    )]


def rule_duplicate_transactions(text: str, config: dict = None, transactions: list = None) -> list:
    """Rule 8 — Same amount + same date + matching narration (proxy for same receiver)."""
    cfg = _cfg("duplicate_transactions", config)
    if not cfg["enabled"]:
        return []
    txns = transactions if transactions is not None else extract_transactions(text)

    groups = {}
    for t in txns:
        amount = t["credit"] or t["debit"]
        if amount is None:
            continue
        narration = re.sub(r'[\d,]+(?:\.\d{1,2})?', '', t["raw_line"]).strip().upper()
        key = (round(amount, 2), t["date_raw"], narration)
        groups.setdefault(key, []).append(t)

    findings = []
    for (amount, date_raw, _narration), group in groups.items():
        if len(group) > 1:
            for t in group:
                findings.append(_make_finding(
                    "duplicate_transactions", "Duplicate Transaction", cfg["severity"],
                    f"{len(group)} matching transactions of Rs. {amount:,.2f} found on "
                    f"{date_raw} with the same narration — possible duplicate entry.",
                    t["raw_line"], t["page"], t["line_number"],
                    extra={"amount": amount, "date": date_raw, "occurrences": len(group)},
                ))
    return findings


def rule_round_figure_transactions(text: str, config: dict = None, transactions: list = None) -> list:
    """Rule 9 — Large transaction amounts that are round multiples of 1000."""
    cfg = _cfg("round_figure_transactions", config)
    if not cfg["enabled"]:
        return []
    txns = transactions if transactions is not None else extract_transactions(text)
    findings = []
    for t in txns:
        for direction, amount in (("credit", t["credit"]), ("debit", t["debit"])):
            if amount and amount >= cfg["threshold"] and amount % 1000 == 0:
                findings.append(_make_finding(
                    "round_figure_transactions", "Round Figure Transaction", cfg["severity"],
                    f"Round-figure {direction} of Rs. {amount:,.2f} on {t['date_raw']} merits review.",
                    t["raw_line"], t["page"], t["line_number"],
                    extra={"amount": amount, "direction": direction, "date": t["date_raw"]},
                ))
    return findings


def _frequent_cash(text, cfg, direction, transactions=None):
    txns = transactions if transactions is not None else extract_transactions(text)
    cash_txns = []
    for t in txns:
        if t["mode"] != "CASH":
            continue
        amount = t["credit"] if direction == "credit" else t["debit"]
        if not amount:
            continue
        parsed_date = _parse_date(t["date_raw"])
        if parsed_date is None:
            continue
        cash_txns.append({**t, "parsed_date": parsed_date, "amount": amount})
    cash_txns.sort(key=lambda t: t["parsed_date"])

    findings = []
    window = timedelta(days=cfg["window_days"])
    n = len(cash_txns)
    for i in range(n):
        group = [cash_txns[i]]
        for j in range(i + 1, n):
            if cash_txns[j]["parsed_date"] - cash_txns[i]["parsed_date"] <= window:
                group.append(cash_txns[j])
            else:
                break
        if len(group) >= cfg["count"]:
            rep = group[0]
            word = "deposits" if direction == "credit" else "withdrawals"
            findings.append(_make_finding(
                f"frequent_cash_{'deposits' if direction == 'credit' else 'withdrawals'}",
                f"Frequent Cash {word.capitalize()}", cfg["severity"],
                f"{len(group)} cash {word} found within {cfg['window_days']} days, "
                f"starting {rep['date_raw']}.",
                rep["raw_line"], rep["page"], rep["line_number"],
                extra={"count": len(group), "window_days": cfg["window_days"],
                       "start_date": rep["date_raw"]},
            ))
    return findings


def rule_frequent_cash_deposits(text: str, config: dict = None, transactions: list = None) -> list:
    """Rule 10 — N or more cash deposits within a rolling day window."""
    cfg = _cfg("frequent_cash_deposits", config)
    if not cfg["enabled"]:
        return []
    return _frequent_cash(text, cfg, "credit", transactions)


def rule_frequent_cash_withdrawals(text: str, config: dict = None, transactions: list = None) -> list:
    """Rule 11 — N or more cash withdrawals within a rolling day window."""
    cfg = _cfg("frequent_cash_withdrawals", config)
    if not cfg["enabled"]:
        return []
    return _frequent_cash(text, cfg, "debit", transactions)


def rule_high_value_upi(text: str, config: dict = None, transactions: list = None) -> list:
    """Rule 12 — UPI transaction (credit or debit) >= threshold."""
    cfg = _cfg("high_value_upi", config)
    if not cfg["enabled"]:
        return []
    txns = transactions if transactions is not None else extract_transactions(text)
    findings = []
    for t in txns:
        if t["mode"] != "UPI":
            continue
        amount = t["credit"] or t["debit"]
        if amount and amount >= cfg["threshold"]:
            findings.append(_make_finding(
                "high_value_upi", "High-Value UPI Transaction", cfg["severity"],
                f"UPI transaction of Rs. {amount:,.2f} on {t['date_raw']} exceeds the "
                f"Rs. {cfg['threshold']:,} threshold.",
                t["raw_line"], t["page"], t["line_number"],
                extra={"amount": amount, "date": t["date_raw"]},
            ))
    return findings


_VPA_RE = re.compile(r'\b([A-Za-z0-9.\-_]+@[A-Za-z]+)\b')


def rule_multiple_txn_same_person(text: str, config: dict = None, transactions: list = None) -> list:
    """
    Rule 13 — 20+ transactions to/from the same counterparty.

    LIMITATION: without a structured "receiver" column, the only reliable
    counterparty identifier extractable from raw narration text is a UPI
    VPA (name@bank). This rule will not catch repeated NEFT/cheque payments
    to the same person unless their VPA appears in the narration text.
    """
    cfg = _cfg("multiple_txn_same_person", config)
    if not cfg["enabled"]:
        return []
    txns = transactions if transactions is not None else extract_transactions(text)

    groups = {}
    for t in txns:
        match = _VPA_RE.search(t["raw_line"])
        if match:
            groups.setdefault(match.group(1).upper(), []).append(t)

    findings = []
    for party, group in groups.items():
        if len(group) >= cfg["count"]:
            rep = group[0]
            findings.append(_make_finding(
                "multiple_txn_same_person", "Multiple Transactions to Same Counterparty",
                cfg["severity"],
                f"{len(group)} transactions found with counterparty {party} "
                f"(threshold: {cfg['count']}).",
                rep["raw_line"], rep["page"], rep["line_number"],
                extra={"counterparty": party, "count": len(group)},
            ))
    return findings


def rule_dormant_account(text: str, config: dict = None, transactions: list = None) -> list:
    """Rule 14 — 90+ day gap between consecutive transactions, then activity resumes."""
    cfg = _cfg("dormant_account", config)
    if not cfg["enabled"]:
        return []
    txns = transactions if transactions is not None else extract_transactions(text)
    dated = sorted(
        (t for t in ({**t, "parsed_date": _parse_date(t["date_raw"])} for t in txns)
         if t["parsed_date"]),
        key=lambda t: t["parsed_date"],
    )

    findings = []
    for i in range(1, len(dated)):
        gap = (dated[i]["parsed_date"] - dated[i - 1]["parsed_date"]).days
        if gap >= cfg["dormant_days"]:
            findings.append(_make_finding(
                "dormant_account", "Dormant Account Reactivated", cfg["severity"],
                f"No activity for {gap} days between {dated[i-1]['date_raw']} and "
                f"{dated[i]['date_raw']}, then a transaction occurred.",
                dated[i]["raw_line"], dated[i]["page"], dated[i]["line_number"],
                extra={"gap_days": gap, "previous_date": dated[i-1]["date_raw"],
                       "resumed_date": dated[i]["date_raw"]},
            ))
    return findings


_LOAN_RE = re.compile(
    r'\b(EMI|LOAN|HOME\s*LOAN|AUTO\s*LOAN|HDFC\s*LOAN|ICICI\s*LOAN|SBI\s*LOAN)\b',
    re.IGNORECASE,
)


def rule_loan_emi_detection(text: str, config: dict = None) -> list:
    """Rule 15 — Keyword scan for loan/EMI-related narration."""
    cfg = _cfg("loan_emi_detection", config)
    if not cfg["enabled"]:
        return []
    findings = []
    for line_number, page, line in _iter_lines_with_page(text):
        if _LOAN_RE.search(line):
            findings.append(_make_finding(
                "loan_emi_detection", "Loan / EMI Payment Detected", cfg["severity"],
                "Loan/EMI-related keyword found in transaction narration.",
                line.strip(), page, line_number,
            ))
    return findings


# ---------------------------------------------------------------------------
# LOW RISK RULES
# ---------------------------------------------------------------------------

_BILLS_RE = re.compile(
    r'\b(ELECTRICITY|BSES|MSEB|INTERNET|BROADBAND|WIFI|MOBILE\s*BILL|PHONE\s*BILL|'
    r'RENT|INSURANCE|SUBSCRIPTION|NETFLIX|PRIME|JIO|AIRTEL|VODAFONE)\b',
    re.IGNORECASE,
)


def rule_recurring_bills(text: str, config: dict = None, transactions: list = None) -> list:
    """Rule 16 — Debit transactions matching common recurring-bill keywords."""
    cfg = _cfg("recurring_bills", config)
    if not cfg["enabled"]:
        return []
    txns = transactions if transactions is not None else extract_transactions(text)
    findings = []
    for t in txns:
        if t["debit"] and _BILLS_RE.search(t["raw_line"]):
            findings.append(_make_finding(
                "recurring_bills", "Recurring Bill Payment", cfg["severity"],
                f"Bill/utility payment of Rs. {t['debit']:,.2f} on {t['date_raw']}.",
                t["raw_line"], t["page"], t["line_number"],
                extra={"amount": t["debit"], "date": t["date_raw"]},
            ))
    return findings


_INVESTMENT_RE = re.compile(
    r'\b(MUTUAL\s*FUND|SIP|NSE|BSE|ZERODHA|GROWW|UPSTOX|DEMAT)\b', re.IGNORECASE
)


def rule_investment_detection(text: str, config: dict = None) -> list:
    """Rule 17 — Keyword scan for investment-related narration."""
    cfg = _cfg("investment_detection", config)
    if not cfg["enabled"]:
        return []
    findings = []
    for line_number, page, line in _iter_lines_with_page(text):
        if _INVESTMENT_RE.search(line):
            findings.append(_make_finding(
                "investment_detection", "Investment Transaction Detected", cfg["severity"],
                "Investment-related keyword found in transaction narration.",
                line.strip(), page, line_number,
            ))
    return findings


_INSURANCE_RE = re.compile(
    r'\b(LIC|HDFC\s*LIFE|ICICI\s*PRUDENTIAL|SBI\s*LIFE|INSURANCE|PREMIUM)\b', re.IGNORECASE
)


def rule_insurance_premium(text: str, config: dict = None) -> list:
    """Rule 18 — Keyword scan for insurance premium narration."""
    cfg = _cfg("insurance_premium", config)
    if not cfg["enabled"]:
        return []
    findings = []
    for line_number, page, line in _iter_lines_with_page(text):
        if _INSURANCE_RE.search(line):
            findings.append(_make_finding(
                "insurance_premium", "Insurance Premium Detected", cfg["severity"],
                "Insurance premium-related keyword found in transaction narration.",
                line.strip(), page, line_number,
            ))
    return findings


_CREDIT_CARD_RE = re.compile(
    r'\b(CC\s*PAYMENT|CREDIT\s*CARD|VISA|MASTERCARD|RUPAY)\b', re.IGNORECASE
)


def rule_credit_card_payment(text: str, config: dict = None) -> list:
    """Rule 19 — Keyword scan for credit card payment narration."""
    cfg = _cfg("credit_card_payment", config)
    if not cfg["enabled"]:
        return []
    findings = []
    for line_number, page, line in _iter_lines_with_page(text):
        if _CREDIT_CARD_RE.search(line):
            findings.append(_make_finding(
                "credit_card_payment", "Credit Card Payment Detected", cfg["severity"],
                "Credit card payment keyword found in transaction narration.",
                line.strip(), page, line_number,
            ))
    return findings


_RENTAL_RE = re.compile(r'\b(RENT|LEASE|HOUSE\s*RENT)\b', re.IGNORECASE)


def rule_rental_income(text: str, config: dict = None, transactions: list = None) -> list:
    """Rule 20 — Recurring rent/lease credits (i.e. incoming, not outgoing rent payments)."""
    cfg = _cfg("rental_income", config)
    if not cfg["enabled"]:
        return []
    txns = transactions if transactions is not None else extract_transactions(text)
    findings = []
    for t in txns:
        if t["credit"] and _RENTAL_RE.search(t["raw_line"]):
            findings.append(_make_finding(
                "rental_income", "Rental Income Detected", cfg["severity"],
                f"Recurring rent/lease credit of Rs. {t['credit']:,.2f} on {t['date_raw']}.",
                t["raw_line"], t["page"], t["line_number"],
                extra={"amount": t["credit"], "date": t["date_raw"]},
            ))
    return findings


# ---------------------------------------------------------------------------
# ENTRY POINT — runs every rule once and groups the output by severity
# ---------------------------------------------------------------------------

RULES = [
    ("large_cash_deposit", rule_large_cash_deposit, True),
    ("large_cash_withdrawal", rule_large_cash_withdrawal, True),
    ("negative_balance", rule_negative_balance, True),
    ("cheque_bounce", rule_cheque_bounce, False),
    ("sudden_income_spike", rule_sudden_income_spike, True),
    ("salary_detection", rule_salary_detection, True),
    ("salary_missing", rule_salary_missing, True),
    ("duplicate_transactions", rule_duplicate_transactions, True),
    ("round_figure_transactions", rule_round_figure_transactions, True),
    ("frequent_cash_deposits", rule_frequent_cash_deposits, True),
    ("frequent_cash_withdrawals", rule_frequent_cash_withdrawals, True),
    ("high_value_upi", rule_high_value_upi, True),
    ("multiple_txn_same_person", rule_multiple_txn_same_person, True),
    ("dormant_account", rule_dormant_account, True),
    ("loan_emi_detection", rule_loan_emi_detection, False),
    ("recurring_bills", rule_recurring_bills, True),
    ("investment_detection", rule_investment_detection, False),
    ("insurance_premium", rule_insurance_premium, False),
    ("credit_card_payment", rule_credit_card_payment, False),
    ("rental_income", rule_rental_income, True),
]


def run_all_rules(text: str, config: dict = None) -> dict:
    """
    Runs all 20 rules against a document's full extracted text and returns
    every finding, grouped by severity.

    config: optional dict keyed by rule_id to override any rule's settings
    for this call, e.g.:
        run_all_rules(text, config={"large_cash_deposit": {"threshold": 300000}})

    Returns:
        {
            "findings": [...],       # flat list, everything found, any order
            "high_risk": [...],
            "medium_risk": [...],
            "low_risk": [...],
            "transaction_count": int,
        }
    """
    config = config or {}
    transactions = extract_transactions(text)

    all_findings = []
    for rule_id, func, needs_transactions in RULES:
        rule_cfg = config.get(rule_id)
        if needs_transactions:
            all_findings.extend(func(text, rule_cfg, transactions))
        else:
            all_findings.extend(func(text, rule_cfg))

    grouped = {"HIGH": [], "MEDIUM": [], "LOW": []}
    for finding in all_findings:
        grouped.setdefault(finding["severity"], []).append(finding)

    return {
        "findings": all_findings,
        "high_risk": grouped["HIGH"],
        "medium_risk": grouped["MEDIUM"],
        "low_risk": grouped["LOW"],
        "transaction_count": len(transactions),
    }


def run_all_rules_flat(text: str, config: dict = None) -> list:
    """
    Same 20 rules as run_all_rules(), but returns a plain flat list of
    finding dicts — no wrapper, no severity grouping, no transaction_count.

    Every item in the returned list has the exact same shape as what any
    individual rule_*() function returns, e.g.:
        {
            "rule_id": "large_cash_deposit",
            "rule_name": "Large Cash Deposit",
            "severity": "HIGH",
            "description": "...",
            "evidence": "...",
            "page": 1,
            "row": 2,
            "amount": 250000.0,
            "date": "01/01/2024",
            "mode": "CASH",
        }

    Use this when you just want to loop over every finding and insert one
    row per finding into a single DB table — e.g.:
        for finding in run_all_rules_flat(text):
            save_finding_to_db(finding)
    """
    config = config or {}
    transactions = extract_transactions(text)

    all_findings = []
    for rule_id, func, needs_transactions in RULES:
        rule_cfg = config.get(rule_id)
        if needs_transactions:
            all_findings.extend(func(text, rule_cfg, transactions))
        else:
            all_findings.extend(func(text, rule_cfg))

    return all_findings