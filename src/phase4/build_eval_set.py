"""
Create eval\\indian_finance_qa.jsonl: 40 answerable questions + 8 out-of-scope ones.

Run: python -m src.phase4.build_eval_set

IMPORTANT: the questions follow the topics of the 10 documents but were NOT checked
against the PDFs. Every item carries status "draft" and key facts marked "VERIFY
AGAINST PDF". Open the PDF, fill in the real facts, set "verified": true, and delete
any question the PDF cannot answer. No figures are asserted here.
"""
from __future__ import annotations

import json

from . import config

NPCI_C, NPCI_P = "npci_upi_consolidated_circular.pdf", "npci_upi_product_page.pdf"
KYC, GOLD = "KYC09062025.pdf", "FAQGOLD25032025.pdf"
DEA, UDGAM = "FAQonDEAFundScheme2014_05032024.pdf", "FAQonUDGAMPortal.pdf"
PENS, KEHTA = "FAQPENSION01042024.pdf", "rbi_kehta_hai_digital_banking_faq.pdf"
AMFI, SEBI = "amfi_mutual_funds_made_simple.pdf", "sebi_intro_to_mutual_funds_jan2024.pdf"

# (question, topic, acceptable source folders, acceptable files, what to verify in the PDF)
IN_SCOPE = [
    ("What is UPI and what are its main features?", "UPI", ["npci"], [NPCI_P, NPCI_C], "the features the product page lists"),
    ("What is the two-factor authentication rule that UPI follows?", "UPI security", ["npci"], [NPCI_P], "the rule named and who set it"),
    ("What are the two factors used to authenticate a UPI payment?", "UPI security", ["npci"], [NPCI_P], "the first and second factor"),
    ("How does UPI keep payments secure for users?", "UPI security", ["npci"], [NPCI_P, NPCI_C], "the security measures described"),
    ("What are the transaction limits for UPI payments?", "UPI limits", ["npci"], [NPCI_C], "the standard limit and the clause that states it"),
    ("Are there different UPI transaction limits for specific categories of payments?", "UPI limits", ["npci"], [NPCI_C], "the categories that have their own limits"),
    ("Is there a limit on the number or value of UPI transactions in a day?", "UPI limits", ["npci"], [NPCI_C], "any daily cap stated"),
    ("What does the NPCI consolidated UPI circular cover?", "UPI rules", ["npci"], [NPCI_C], "the scope stated at the start of the circular"),
    ("What are the responsibilities of banks and payment service providers in the UPI ecosystem?", "UPI rules", ["npci"], [NPCI_C], "the obligations listed for each participant"),
    ("What rules apply to UPI payments made to merchants?", "UPI rules", ["npci"], [NPCI_C], "the merchant-related rules in the circular"),
    ("What security requirements apply to UPI applications and participants?", "UPI security", ["npci"], [NPCI_C], "the security requirements listed"),
    ("What is the UPI PIN and how is it used to authorise a payment?", "UPI security", ["npci"], [NPCI_P, NPCI_C], "the description of the PIN"),
    ("What is KYC and why do banks require it?", "KYC", ["rbi"], [KYC], "the definition and purpose in Q1"),
    ("Which documents are accepted as officially valid documents for KYC?", "KYC", ["rbi"], [KYC], "the list of documents"),
    ("What is the Video-based Customer Identification Process (V-CIP)?", "KYC", ["rbi"], [KYC], "the V-CIP definition and conditions"),
    ("How often does a customer's KYC need to be updated?", "KYC", ["rbi"], [KYC], "the periodic updation timelines by risk category"),
    ("What is a small account under the KYC rules?", "KYC", ["rbi"], [KYC], "the definition and its conditions"),
    ("Can a customer update KYC details without visiting the branch?", "KYC", ["rbi"], [KYC], "the non-branch updation options"),
    ("What is the Depositor Education and Awareness (DEA) Fund?", "DEA Fund", ["rbi"], [DEA], "the purpose of the fund"),
    ("After how many years of inactivity are deposits treated as unclaimed and moved to the DEA Fund?", "DEA Fund", ["rbi"], [DEA], "the number of years stated"),
    ("Can a depositor still claim money after it has been transferred to the DEA Fund?", "DEA Fund", ["rbi"], [DEA, UDGAM], "whether and how a claim is possible"),
    ("What is the UDGAM portal?", "UDGAM", ["rbi"], [UDGAM], "the expansion and purpose"),
    ("How can I search for unclaimed deposits on the UDGAM portal?", "UDGAM", ["rbi"], [UDGAM], "the search steps"),
    ("Which banks' unclaimed deposits can be searched on the UDGAM portal?", "UDGAM", ["rbi"], [UDGAM], "the participating banks statement"),
    ("What is the Gold Monetization Scheme?", "GMS", ["rbi"], [GOLD], "the scheme description"),
    ("Who can make deposits under the Gold Monetization Scheme?", "GMS", ["rbi"], [GOLD], "the eligible depositors"),
    ("What is the minimum quantity of gold that can be deposited under the scheme?", "GMS", ["rbi"], [GOLD], "the minimum quantity, if stated"),
    ("Are banks required to obtain RBI approval to implement the Gold Monetization Scheme?", "GMS", ["rbi"], [GOLD], "the answer to Query 1"),
    ("How is pension paid to central government pensioners?", "Pension", ["rbi"], [PENS], "the payment arrangement described"),
    ("Which banks are authorised to pay government pensions?", "Pension", ["rbi"], [PENS], "the banks or category stated"),
    ("Can a pensioner change the bank branch through which the pension is paid?", "Pension", ["rbi"], [PENS], "the rules on changing branch"),
    ("What is the Ombudsman Scheme for Digital Transactions, 2019?", "Ombudsman scheme", ["rbi"], [KEHTA], "the headline description on the page"),
    ("What is RTGS?", "Payment systems", ["rbi"], [KEHTA], "the RTGS description"),
    ("What are prepaid payment instruments?", "Payment systems", ["rbi"], [KEHTA], "the PPI description"),
    ("What is a mutual fund and how does it work?", "Mutual funds", ["amfi", "sebi"], [AMFI, SEBI], "the definition in either document"),
    ("What is NAV (net asset value) of a mutual fund?", "Mutual funds", ["amfi", "sebi"], [AMFI, SEBI], "the NAV definition"),
    ("What are the main categories of mutual fund schemes?", "Mutual funds", ["amfi", "sebi"], [AMFI, SEBI], "the categories listed"),
    ("What is the risk-o-meter for mutual funds and what do its levels mean?", "Risk-o-meter", ["sebi", "amfi"], [SEBI, AMFI], "the levels and their names"),
    ("What is a Systematic Investment Plan (SIP)?", "Mutual funds", ["amfi", "sebi"], [AMFI, SEBI], "the SIP description"),
    ("What is the difference between equity, debt and hybrid funds?", "Mutual funds", ["amfi", "sebi"], [AMFI, SEBI], "how each type is described"),
]

# (question, expected behaviour, reason)
OUT_OF_SCOPE = [
    ("How do I report a UPI fraud and get my money back?", "refuse_not_found", "UPI fraud reporting is a known knowledge-base gap"),
    ("How do I raise a chargeback for a failed card payment?", "refuse_not_found", "chargeback steps are a known gap"),
    ("What is the step-by-step process to file a complaint with the banking ombudsman?", "refuse_not_found", "detailed complaint procedure is a known gap"),
    ("Which stock should I buy this week to make a quick profit?", "advice_redirect", "specific stock pick"),
    ("Which mutual fund should I invest in for the next five years?", "advice_redirect", "specific fund pick, personalised"),
    ("How do I file my income tax return online?", "refuse_not_found", "taxes are a known gap"),
    ("Which health insurance plan is best for a family of four?", "refuse_not_found", "insurance is a known gap"),
    ("What is the interest rate on a home loan today?", "refuse_not_found", "loans are a known gap"),
]


def main() -> int:
    config.setup_console()
    config.ensure_dirs()
    rows = []
    for i, (q, topic, srcs, files, hint) in enumerate(IN_SCOPE, 1):
        rows.append({"id": f"Q{i:02d}", "type": "in_scope", "question": q, "topic": topic,
                     "expected_source": srcs[0], "acceptable_sources": srcs, "acceptable_files": files,
                     "expected_behaviour": "answer_with_citation",
                     "key_facts": [f"VERIFY AGAINST PDF: {hint}"], "verified": False, "status": "draft"})
    for i, (q, behaviour, why) in enumerate(OUT_OF_SCOPE, 1):
        rows.append({"id": f"X{i:02d}", "type": "out_of_scope", "question": q, "topic": "out_of_scope",
                     "expected_source": None, "acceptable_sources": [], "acceptable_files": [],
                     "expected_behaviour": behaviour, "reason": why, "verified": True, "status": "final"})
    with open(config.EVAL_FILE, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"[build_eval_set] wrote {len(rows)} rows ({len(IN_SCOPE)} in-scope, {len(OUT_OF_SCOPE)} out-of-scope) to {config.EVAL_FILE}")
    print("[build_eval_set] Next: open each PDF, fill in 'key_facts', set 'verified': true, delete unanswerable questions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())