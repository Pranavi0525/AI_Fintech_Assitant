"""Tests for src/phase6/statement.py (pure logic: no network, no database)."""
import pytest

from src.phase6 import statement as st

DR_CR = (
    "Txn Date,Description,Debit,Credit,Balance\n"
    "05/11/2026,SWIGGY FOOD ORDER,450.50,,10000\n"
    "06/11/2026,SALARY NOV,,50000.00,60000\n"
    "07/11/2026,Electricity bill,\"1,200.00\",,58800\n"
)


def test_debit_credit_columns_parse_and_summarise():
    r = st.preview(DR_CR)
    assert r["counts"] == {"accepted": 3, "duplicates": 0, "rejected": 0}
    kinds = {x["description"]: (x["kind"], x["amount"]) for x in r["accepted"]}
    assert kinds["SWIGGY FOOD ORDER"] == ("debit", "450.50")
    assert kinds["SALARY NOV"] == ("credit", "50000.00")
    assert kinds["Electricity bill"] == ("debit", "1200.00")
    t = r["summary"]["totals"]
    assert (t["income"], t["spend"], t["net_saved"]) == (50000.0, 1650.5, 48349.5)
    assert r["summary"]["months"][0]["month"] == "2026-11"


def test_day_first_and_iso_dates():
    csv_text = "Date,Narration,Amount,Dr/Cr\n05/11/2026,A,10,DR\n2026-11-06,B,20,CR\n07-Nov-2026,C,5,Dr\n"
    r = st.preview(csv_text)
    assert [x["entry_date"] for x in r["accepted"]] == ["2026-11-05", "2026-11-06", "2026-11-07"]
    assert [x["kind"] for x in r["accepted"]] == ["debit", "credit", "debit"]


def test_single_amount_column_sign_and_note():
    r = st.preview("Date,Description,Amount\n05/11/2026,Coffee,-120.00\n06/11/2026,Refund,300\n")
    assert [x["kind"] for x in r["accepted"]] == ["debit", "credit"]
    assert any("negative = debit" in n for n in r["notes"])


def test_preamble_rows_semicolon_delimiter_and_bom():
    text = "\ufeffAccount Statement\nCustomer: X\n\nDate;Particulars;Withdrawal Amt.;Deposit Amt.\n05/11/2026;ATM;500;\n"
    r = st.preview(text)
    assert r["header_line"] == 4
    assert r["counts"]["accepted"] == 1 and r["accepted"][0]["amount"] == "500.00"


def test_bad_rows_are_rejected_with_reason_not_dropped():
    text = ("Date,Description,Debit,Credit\n"
            "31/02/2026,Bad date,10,\n"
            "05/11/2026,,10,\n"
            "05/11/2026,Both,10,20\n"
            "05/11/2026,Neither,,\n"
            "05/11/2026,Text amount,abc,\n"
            "05/11/2026,Too precise,10.123,\n"
            "05/11/2026,Good,10,\n")
    r = st.preview(text)
    assert r["counts"] == {"accepted": 1, "duplicates": 0, "rejected": 6}
    assert r["total_rows"] == 7
    reasons = " | ".join(x["reason"] for x in r["rejected"])
    for part in ("date", "missing description", "both debit and credit", "no amount", "not a number",
                 "2 decimal"):
        assert part in reasons
    assert [x["row"] for x in r["rejected"]] == [2, 3, 4, 5, 6, 7]


def test_duplicates_against_stored_entries_are_count_based():
    existing = [{"entry_date": "2026-11-05", "kind": "debit", "amount": "450.50",
                 "description": "swiggy  food order"}]
    text = ("Date,Description,Debit,Credit\n"
            "05/11/2026,SWIGGY FOOD ORDER,450.50,\n"
            "05/11/2026,SWIGGY FOOD ORDER,450.50,\n")
    r = st.preview(text, existing_entries=existing)
    assert r["counts"] == {"accepted": 1, "duplicates": 1, "rejected": 0}


def test_reuploading_same_statement_imports_nothing():
    first = st.preview(DR_CR)
    stored = [{"entry_date": x["entry_date"], "kind": x["kind"], "amount": x["amount"],
               "description": x["description"]} for x in first["accepted"]]
    again = st.preview(DR_CR, existing_entries=stored)
    assert again["counts"]["accepted"] == 0 and again["counts"]["duplicates"] == 3


def test_two_identical_rows_in_one_file_are_both_kept_when_nothing_stored():
    text = "Date,Description,Debit,Credit\n05/11/2026,Tea,20,\n05/11/2026,Tea,20,\n"
    assert st.preview(text)["counts"]["accepted"] == 2


@pytest.mark.parametrize("text,fragment", [
    ("", "empty"),
    ("   \n  ", "empty"),
    ("just,some,words\n1,2,3\n", "header"),
    ("Date,Description\n05/11/2026,x\n", "header"),
    ("x" * (st.MAX_BYTES + 10), "too large"),
])
def test_unusable_files_raise_clear_errors(text, fragment):
    with pytest.raises(st.StatementError) as e:
        st.preview(text)
    assert fragment in str(e.value)


def test_row_limit():
    rows = "\n".join(f"05/11/2026,T{i},1," for i in range(st.MAX_ROWS + 1))
    with pytest.raises(st.StatementError) as e:
        st.preview("Date,Description,Debit,Credit\n" + rows)
    assert "too many rows" in str(e.value)


def test_non_string_input_rejected():
    with pytest.raises(st.StatementError):
        st.preview(b"Date,Description,Debit\n")  # type: ignore[arg-type]


def test_manual_mapping_for_unusual_headers():
    text = "When,What,Out,In\n05/11/2026,Rent,9000,\n"
    with pytest.raises(st.StatementError):
        st.preview(text)
    r = st.preview(text, mapping={"date": "When", "description": "What", "debit": "Out", "credit": "In"})
    assert r["accepted"][0]["amount"] == "9000.00"
    with pytest.raises(st.StatementError):
        st.preview(text, mapping={"date": "Nope", "description": "What", "debit": "Out"})


def test_amount_formats_and_markers():
    assert st.parse_amount("₹1,234.50") == (st.Decimal("1234.50"), None, False)
    assert st.parse_amount("(500.00)")[2] is True
    assert st.parse_amount("750 Cr")[1] == "credit"
    assert st.parse_amount("-")  is None
    with pytest.raises(ValueError):
        st.parse_amount("NaN")


def test_sample_truncates_lists_but_keeps_counts():
    rows = "\n".join(f"05/11/2026,T{i},1," for i in range(10))
    r = st.preview("Date,Description,Debit,Credit\n" + rows, sample=3)
    assert len(r["accepted"]) == 3 and r["counts"]["accepted"] == 10 and r["truncated_to"] == 3
