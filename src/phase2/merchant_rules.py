"""
Keyword rules for common Indian merchants.
Used ONLY for (i) weak labeling when a dataset has no labels, and (ii) a rules-first fallback at prediction
time, so the report can show how much the ML model adds over rules.
Order matters: first match wins, so specific names come before generic ones.
Rule tuple: (merchant, category, direction_filter, [regex patterns]); direction_filter None = any direction.
"""
import re

from src.phase2.text_clean import clean_narration, extract_merchant

MERCHANT_RULES = [
    # --- specific names that would otherwise be caught by a broader rule below ---
    ("Swiggy Instamart", "Groceries", None, [r"instamart"]),
    ("JioMart", "Groceries", None, [r"jio ?mart"]),
    ("Amazon Fresh", "Groceries", None, [r"amazon fresh"]),
    ("Uber Eats", "Food & Dining", None, [r"uber ?eats"]),
    ("Amazon Prime", "Entertainment & Subscriptions", None, [r"amazon prime", r"prime ?video"]),
    ("Disney+ Hotstar", "Entertainment & Subscriptions", None, [r"hotstar", r"disney"]),
    ("LIC Housing Finance", "EMI & Loans", None, [r"lic housing"]),
    # --- Food & Dining ---
    ("Swiggy", "Food & Dining", None, [r"swiggy"]),
    ("Zomato", "Food & Dining", None, [r"zomato"]),
    ("Domino's", "Food & Dining", None, [r"domino"]),
    ("McDonald's", "Food & Dining", None, [r"mcdonald"]),
    ("KFC", "Food & Dining", None, [r"\bkfc\b"]),
    ("Pizza Hut", "Food & Dining", None, [r"pizza ?hut"]),
    ("Burger King", "Food & Dining", None, [r"burger king"]),
    ("Starbucks", "Food & Dining", None, [r"starbucks"]),
    ("Cafe Coffee Day", "Food & Dining", None, [r"cafe coffee day", r"\bccd\b"]),
    ("Haldiram's", "Food & Dining", None, [r"haldiram"]),
    ("Restaurant / Cafe", "Food & Dining", None,
     [r"restaurant", r"\bcafe\b", r"biryani", r"bakery", r"dhaba", r"bhavan"]),
    # --- Groceries ---
    ("BigBasket", "Groceries", None, [r"big ?basket"]),
    ("Blinkit", "Groceries", None, [r"blinkit", r"grofers"]),
    ("Zepto", "Groceries", None, [r"zepto"]),
    ("DMart", "Groceries", None, [r"\bd ?mart\b", r"avenue supermarts"]),
    ("Reliance Fresh", "Groceries", None, [r"reliance (?:fresh|smart)"]),
    ("More Supermarket", "Groceries", None, [r"more supermarket"]),
    ("Supermarket / Kirana", "Groceries", None, [r"supermarket", r"kirana", r"provision", r"vegetable"]),
    # --- Transport & Travel ---
    ("Uber", "Transport & Travel", None, [r"\buber\b"]),
    ("Ola", "Transport & Travel", None, [r"\bola\b", r"olacabs", r"ola ?cabs"]),
    ("Rapido", "Transport & Travel", None, [r"rapido"]),
    ("IRCTC", "Transport & Travel", None, [r"irctc"]),
    ("redBus", "Transport & Travel", None, [r"redbus"]),
    ("MakeMyTrip", "Transport & Travel", None, [r"makemytrip", r"goibibo", r"cleartrip", r"yatra"]),
    ("Airline", "Transport & Travel", None,
     [r"indigo", r"air india", r"vistara", r"spicejet", r"akasa"]),
    ("FASTag / Toll", "Transport & Travel", None, [r"fastag", r"\btoll\b"]),
    ("Metro / Bus", "Transport & Travel", None, [r"bmtc", r"dmrc", r"bmrcl", r"namma metro", r"metro rail"]),
    ("Fuel Station", "Transport & Travel", None,
     [r"indian ?oil", r"iocl", r"hpcl", r"bpcl", r"bharat petroleum", r"hp petrol", r"petrol", r"fuel",
      r"\bshell\b", r"nayara"]),
    # --- Shopping ---
    ("Amazon", "Shopping", None, [r"amazon", r"\bamzn\b"]),
    ("Flipkart", "Shopping", None, [r"flipkart"]),
    ("Myntra", "Shopping", None, [r"myntra"]),
    ("Ajio", "Shopping", None, [r"\bajio\b"]),
    ("Nykaa", "Shopping", None, [r"nykaa"]),
    ("Meesho", "Shopping", None, [r"meesho"]),
    ("Croma", "Shopping", None, [r"\bcroma\b", r"reliance digital", r"vijay sales"]),
    ("Decathlon", "Shopping", None, [r"decathlon"]),
    ("Tata Cliq", "Shopping", None, [r"tata ?cliq"]),
    ("Apparel Store", "Shopping", None, [r"zudio", r"westside", r"pantaloons", r"max fashion"]),
    # --- Entertainment & Subscriptions ---
    ("Netflix", "Entertainment & Subscriptions", None, [r"netflix"]),
    ("Spotify", "Entertainment & Subscriptions", None, [r"spotify"]),
    ("YouTube Premium", "Entertainment & Subscriptions", None, [r"youtube"]),
    ("Apple Services", "Entertainment & Subscriptions", None,
     [r"apple\.? ?com", r"itunes", r"apple services"]),
    ("Google Play", "Entertainment & Subscriptions", None, [r"google ?play"]),
    ("OTT / Music", "Entertainment & Subscriptions", None,
     [r"sony ?liv", r"zee ?5", r"jio ?cinema", r"jiosaavn", r"gaana"]),
    ("BookMyShow", "Entertainment & Subscriptions", None,
     [r"bookmyshow", r"book my show", r"\bpvr\b", r"\binox\b"]),
    ("Gaming", "Entertainment & Subscriptions", None,
     [r"steam ?games", r"playstation", r"xbox", r"dream11", r"\bmpl\b"]),
    # --- Utilities & Bills ---
    ("Jio", "Utilities & Bills", None, [r"\bjio\b", r"reliance jio", r"jio ?fiber"]),
    ("Airtel", "Utilities & Bills", None, [r"airtel"]),
    ("Vodafone Idea", "Utilities & Bills", None,
     [r"vodafone", r"idea cellular", r"\bvi (?:prepaid|postpaid|recharge)"]),
    ("BSNL", "Utilities & Bills", None, [r"bsnl", r"mtnl"]),
    ("DTH", "Utilities & Bills", None,
     [r"tata ?(?:play|sky)", r"dish ?tv", r"sun ?direct", r"videocon d2h", r"\bdth\b"]),
    ("Broadband", "Utilities & Bills", None, [r"act ?fibernet", r"hathway", r"broadband", r"excitel"]),
    ("Electricity Board", "Utilities & Bills", None,
     [r"bescom", r"tangedco", r"\btneb\b", r"msedcl", r"\bbses\b", r"tata power", r"adani electricity",
      r"\bcesc\b", r"kseb", r"tsspdcl", r"electricity", r"power bill"]),
    ("Water / Gas", "Utilities & Bills", None,
     [r"bwssb", r"metro ?water", r"water (?:bill|board|supply)", r"indane", r"bharat ?gas",
      r"mahanagar gas", r"\bigl\b", r"\blpg\b", r"piped gas"]),
    ("Bill Payment", "Utilities & Bills", None,
     [r"recharge", r"postpaid", r"prepaid", r"bill ?desk", r"bbps", r"bill payment"]),
    # --- Health ---
    ("Apollo", "Health", None, [r"apollo"]),
    ("Online Pharmacy", "Health", None, [r"\b1mg\b", r"tata 1mg", r"pharmeasy", r"netmeds", r"medplus"]),
    ("Practo", "Health", None, [r"practo"]),
    ("Pharmacy / Clinic", "Health", None,
     [r"pharmacy", r"pharma\b", r"chemist", r"hospital", r"clinic", r"diagnostic", r"pathology",
      r"thyrocare", r"dr lal", r"dental", r"dentist", r"doctor", r"lenskart", r"cult ?fit"]),
    # --- Education ---
    ("Education", "Education", None,
     [r"byju", r"unacademy", r"udemy", r"coursera", r"upgrad", r"vedantu", r"physics ?wallah", r"\bedx\b",
      r"school", r"college", r"tuition", r"universit", r"academy", r"exam fee"]),
    # --- Rent & Housing (before loans and transfers so "IMPS ... HOUSE RENT" lands here) ---
    ("Rent", "Rent & Housing", None,
     [r"\brent\b", r"house rent", r"\brental\b", r"landlord", r"\bpg\b", r"nobroker", r"nestaway",
      r"hostel", r"society maintenance", r"maintenance charges", r"apartment"]),
    # --- Investments (before EMI so SIP mandates are not read as loans) ---
    ("Zerodha", "Investments", None, [r"zerodha"]),
    ("Groww", "Investments", None, [r"\bgroww\b"]),
    ("Broker / Fund App", "Investments", None,
     [r"upstox", r"kuvera", r"indmoney", r"angel one", r"angelbroking", r"paytm money", r"smallcase"]),
    ("SIP / Mutual Fund", "Investments", None,
     [r"\bsip\b", r"mutual fund", r"nippon india", r"sbi mf", r"hdfc mf", r"icici pru", r"\bppf\b",
      r"\bnps\b", r"\bepf\b"]),
    ("LIC / Insurance", "Investments", None,
     [r"\blic\b", r"life insurance", r"hdfc life", r"sbi life", r"max life", r"policybazaar", r"insurance"]),
    # --- EMI & Loans ---
    ("Loan / EMI", "EMI & Loans", None,
     [r"\bemi\b", r"\bloan\b", r"home loan", r"bajaj fin", r"housing finance", r"kreditbee", r"moneyview",
      r"lazypay", r"\bcred\b", r"credit card"]),
    # --- Income (credits only) ---
    ("Salary", "Income & Salary", "credit",
     [r"salary", r"\bsal\b", r"payroll", r"stipend", r"bonus", r"freelance", r"consulting fee"]),
    ("Interest / Dividend", "Income & Salary", "credit",
     [r"dividend", r"int\.? ?pd", r"interest (?:credit|paid|pd)", r"credit interest", r"\bint\b"]),
    # --- Cash and transfers (most generic, last) ---
    ("ATM Withdrawal", "Cash Withdrawal", None,
     [r"\batm\b", r"cash wdl", r"cash withdrawal", r"\bnfs\b", r"cash w/d"]),
    ("Person-to-person UPI", "Transfers", None, [r"\b[6-9]\d{9}@", r"sent using", r"received from"]),
    (None, "Transfers", None,
     [r"\bimps\b", r"\bneft\b", r"\brtgs\b", r"self transfer", r"fund transfer", r"transfer to",
      r"sent to", r"own account"]),
]

_COMPILED = [(name, cat, dirn, [re.compile(p, re.I) for p in pats]) for name, cat, dirn, pats in MERCHANT_RULES]


def rules_predict(description, direction="debit"):
    """Return {'merchant','category','rule'} for the first matching rule, or None."""
    if not isinstance(description, str) or not description.strip():
        return None
    haystack = clean_narration(description) + " " + description.lower()
    for name, cat, dirn, patterns in _COMPILED:
        if dirn and direction and dirn != direction:
            continue
        for p in patterns:
            if p.search(haystack):
                return {"merchant": name or extract_merchant(description), "category": cat,
                        "rule": p.pattern}
    return None


def rules_category(description, direction="debit"):
    """Rules-only baseline: category, or 'Other' if no rule fires."""
    hit = rules_predict(description, direction)
    return hit["category"] if hit else "Other"


def weak_label(descriptions, directions=None):
    """Weak labeling for datasets that have no labels: category or None (no rule matched) per row."""
    out = []
    for i, d in enumerate(descriptions):
        dirn = directions[i] if directions is not None else "debit"
        hit = rules_predict(d, dirn)
        out.append(hit["category"] if hit else None)
    return out