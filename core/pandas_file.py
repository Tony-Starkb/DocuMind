

import os
import re


def _normalize_column_name(column_name):
    """Convert PDF-table column names to a consistent lowercase form."""
    if column_name is None:
        return ""
    cleaned = str(column_name).strip().lower()
    cleaned = cleaned.replace("-", "_").replace(" ", "_")
    cleaned = cleaned.replace("/", "_").replace("(", "").replace(")", "")
    cleaned = cleaned.replace(".", "_").replace(":", "_").replace(";", "_")
    cleaned = re.sub(r"[^a-z0-9_]+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return cleaned


def _safe_numeric(series):
    """Convert values like '₹1,000' or '1,000.00' into float."""
    import pandas as pd

    if series is None or series.empty:
        return pd.Series([], dtype=float)

    cleaned = series.astype(str).str.replace(",", "", regex=False)
    cleaned = cleaned.str.replace("₹", "", regex=False)
    cleaned = cleaned.str.replace("rs", "", case=False, regex=False)
    cleaned = cleaned.str.replace("inr", "", case=False, regex=False)
    cleaned = cleaned.str.replace("%", "", regex=False)
    cleaned = cleaned.str.strip()
    cleaned = cleaned.replace("-", "", regex=False)
    cleaned = cleaned.replace("", pd.NA)
    return pd.to_numeric(cleaned, errors="coerce").fillna(0.0)


def _choose_column(columns, preferred_names):
    normalized = { _normalize_column_name(col): col for col in columns }
    for name in preferred_names:
        if name in normalized:
            return normalized[name]
    return None


def _fallback_bank_statement_columns(table):
    """Fallback for common bank statement layouts when PDF extraction has noisy headers."""
    if table is None or table.empty:
        return table

    sample = table.copy()
    if len(sample.columns) >= 7:
        fallback_names = [
            "tran_date",
            "chq_no",
            "particulars",
            "debit",
            "credit",
            "balance",
            "init_br",
        ]
        sample.columns = [
            fallback_names[i] if i < len(fallback_names) else f"col_{i}"
            for i in range(len(sample.columns))
        ]
        return sample

    return sample


def _normalize_transaction_table(table):
    """Convert a raw extracted bank-statement table into standardized transaction rows.

    Handles the common Indian bank statement structure:
      Tran Date | Chq No | Particulars | Debit | Credit | Balance | Init.Br
    """
    import pandas as pd

    table = table.copy()
    table.columns = [_normalize_column_name(col) for col in table.columns]

    date_col = _choose_column(
        table.columns,
        [
            "tran_date", "date", "transaction_date", "posting_date", "trx_date",
            "value_date", "transactiondate", "date_of_transaction"
        ]
    )

    if date_col is None and len(table.columns) >= 7:
        table = _fallback_bank_statement_columns(table)
        table.columns = [_normalize_column_name(col) for col in table.columns]
        date_col = _choose_column(
            table.columns,
            [
                "tran_date", "date", "transaction_date", "posting_date", "trx_date",
                "value_date", "transactiondate", "date_of_transaction"
            ]
        )

    party_col = _choose_column(
        table.columns,
        [
            "particulars", "narration", "description", "remarks", "details",
            "counterparty", "beneficiary", "customer_name", "party_name", "name"
        ]
    )
    cheque_col = _choose_column(
        table.columns,
        ["chq_no", "cheque_no", "check_no", "checknumber", "cheque", "chq", "reference_no"]
    )
    credit_col = _choose_column(
        table.columns,
        ["credit", "credit_amount", "amount_credit", "cr", "incoming", "receipt", "receipts"]
    )
    debit_col = _choose_column(
        table.columns,
        ["debit", "debit_amount", "amount_debit", "dr", "outgoing", "payment", "withdrawal"]
    )
    balance_col = _choose_column(
        table.columns,
        ["balance", "closing_balance", "running_balance", "balance_amount"]
    )
    opening_balance_col = _choose_column(
        table.columns,
        ["init_br", "initbr", "opening_balance", "initial_balance", "openingbal"]
    )
    industry_col = _choose_column(
        table.columns,
        ["industry", "industry_type", "business", "category", "place", "branch", "location"]
    )

    if date_col is None:
        return pd.DataFrame(columns=[
            "date", "party_name", "narration", "industry_or_place",
            "cheque_no", "credit", "debit", "balance",
            "initial_balance", "month", "year", "month_name", "amount"
        ])

    normalized = pd.DataFrame()
    normalized["date"] = pd.to_datetime(table[date_col], errors="coerce")
    normalized["party_name"] = table[party_col] if party_col else "Unknown"
    normalized["narration"] = table[party_col] if party_col else "Unknown"
    normalized["industry_or_place"] = table[industry_col] if industry_col else "Uncategorized"

    if cheque_col is not None:
        normalized["cheque_no"] = table[cheque_col]
    else:
        normalized["cheque_no"] = ""

    if credit_col is not None:
        normalized["credit"] = _safe_numeric(table[credit_col])
    else:
        normalized["credit"] = 0.0

    if debit_col is not None:
        normalized["debit"] = _safe_numeric(table[debit_col])
    else:
        normalized["debit"] = 0.0

    if balance_col is not None:
        normalized["balance"] = _safe_numeric(table[balance_col])
    else:
        normalized["balance"] = 0.0

    if opening_balance_col is not None:
        normalized["initial_balance"] = _safe_numeric(table[opening_balance_col])
    else:
        normalized["initial_balance"] = 0.0

    # If the bank statement has only debit/credit columns, keep them as is.
    normalized["credit"] = normalized["credit"].fillna(0.0)
    normalized["debit"] = normalized["debit"].fillna(0.0)
    normalized["balance"] = normalized["balance"].fillna(0.0)
    normalized["initial_balance"] = normalized["initial_balance"].fillna(0.0)

    normalized["party_name"] = normalized["party_name"].fillna("Unknown").astype(str).str.strip()
    normalized["narration"] = normalized["narration"].fillna(normalized["party_name"]).astype(str).str.strip()
    normalized["industry_or_place"] = normalized["industry_or_place"].fillna("Uncategorized").astype(str).str.strip()

    normalized["month"] = normalized["date"].dt.month
    normalized["year"] = normalized["date"].dt.year
    normalized["month_name"] = normalized["date"].dt.strftime("%B")
    normalized["amount"] = normalized["credit"] - normalized["debit"]

    return normalized.dropna(subset=["date"]).reset_index(drop=True)


def _build_party_summary(df, amount_column_name, label):
    """Group transactions by business/party then month and year totals."""
    if df.empty:
        return pd.DataFrame(columns=["party_name", "industry_or_place", "year", "month_name", "transaction_count", f"total_{label}"])

    grouped = (
        df.assign(
            month_name=lambda x: x["date"].dt.strftime("%B")
        )
        .groupby(["party_name", "industry_or_place", "year", "month_name"], as_index=False)
        .agg(
            transaction_count=("date", "count"),
            total=(amount_column_name, "sum"),
        )
        .sort_values(["party_name", "year", "month_name"], kind="mergesort")
        .reset_index(drop=True)
    )

    return grouped


def read_file_tables(file_path: str):
    """Read PDF tables and split them into credit and debit records by business.

    Returns a dictionary with:
      - raw_tables
      - combined_transactions
      - credit_table
      - debit_table
      - credit_summary_by_party
      - debit_summary_by_party
    """
    import pandas as pd
    import tabula

    tables = tabula.read_pdf(file_path, pages="all", multiple_tables=True)

    all_transactions = []
    for index, raw_table in enumerate(tables, start=1):
        if raw_table is None or raw_table.empty:
            continue
        try:
            normalized = _normalize_transaction_table(raw_table)
        except Exception:
            continue
        if not normalized.empty:
            normalized["table_index"] = index
            all_transactions.append(normalized)

    if not all_transactions:
        return {
            "raw_tables": [],
            "combined_transactions": pd.DataFrame(),
            "credit_table": pd.DataFrame(),
            "debit_table": pd.DataFrame(),
            "credit_summary_by_party": pd.DataFrame(),
            "debit_summary_by_party": pd.DataFrame(),
        }

    combined = pd.concat(all_transactions, ignore_index=True)
    combined = combined.sort_values(["party_name", "date"], kind="mergesort").reset_index(drop=True)

    credit_df = combined[combined["credit"] > 0].copy().sort_values(["party_name", "date"], kind="mergesort")
    debit_df = combined[combined["debit"] > 0].copy().sort_values(["party_name", "date"], kind="mergesort")

    credit_summary = _build_party_summary(credit_df, "credit", "credit")
    debit_summary = _build_party_summary(debit_df, "debit", "debit")

    # For debugging / console output, print the business-grouped transaction tables.
    for table_name, table_df in [("credit", credit_df), ("debit", debit_df)]:
        print(f"\n=== {table_name.upper()} TABLE ===")
        if table_df.empty:
            print("No records found.")
            continue
        print(table_df[["party_name", "date", "narration", "industry_or_place", "credit", "debit"]].to_string(index=False))

    return {
        "raw_tables": tables,
        "combined_transactions": combined,
        "credit_table": credit_df,
        "debit_table": debit_df,
        "credit_summary_by_party": credit_summary,
        "debit_summary_by_party": debit_summary,
    }


def export_bank_statement_excel(file_path: str, output_path: str):
    """Extract transactions from a PDF and export a CA-style Excel workbook.

    The workbook structure is:
      - Credit
      - Debit
      - Credit Summary
      - Debit Summary
      - Combined Summary

    Each summary is grouped by party/business and month/year totals so it matches
    the structure required for CA reporting.
    """
    import pandas as pd

    result = read_file_tables(file_path)
    credit_df = result["credit_table"]
    debit_df = result["debit_table"]

    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        if not credit_df.empty:
            credit_df[["party_name", "date", "narration", "industry_or_place", "credit", "debit"]].to_excel(
                writer, index=False, sheet_name="Credit"
            )
        else:
            pd.DataFrame(columns=["party_name", "date", "narration", "industry_or_place", "credit", "debit"]).to_excel(
                writer, index=False, sheet_name="Credit"
            )

        if not debit_df.empty:
            debit_df[["party_name", "date", "narration", "industry_or_place", "credit", "debit"]].to_excel(
                writer, index=False, sheet_name="Debit"
            )
        else:
            pd.DataFrame(columns=["party_name", "date", "narration", "industry_or_place", "credit", "debit"]).to_excel(
                writer, index=False, sheet_name="Debit"
            )

        credit_summary = result["credit_summary_by_party"].copy()
        debit_summary = result["debit_summary_by_party"].copy()

        if credit_summary.empty:
            credit_summary = pd.DataFrame(columns=["party_name", "industry_or_place", "year", "month_name", "transaction_count", "total_credit"])
        if debit_summary.empty:
            debit_summary = pd.DataFrame(columns=["party_name", "industry_or_place", "year", "month_name", "transaction_count", "total_debit"])

        credit_summary.to_excel(writer, index=False, sheet_name="Credit Summary")
        debit_summary.to_excel(writer, index=False, sheet_name="Debit Summary")

        combined_summary = pd.concat([
            credit_summary.rename(columns={"total_credit": "total_amount"}).assign(type="credit"),
            debit_summary.rename(columns={"total_debit": "total_amount"}).assign(type="debit")
        ], ignore_index=True)
        combined_summary.to_excel(writer, index=False, sheet_name="Combined Summary")

    return output_path


def readFile(file_path: str):
    """Backward-compatible wrapper for the existing router usage."""
    result = read_file_tables(file_path)
    output_path = os.path.splitext(file_path)[0] + ".xlsx"
    export_bank_statement_excel(file_path, output_path)
    return {"result": result, "excel_path": output_path}


