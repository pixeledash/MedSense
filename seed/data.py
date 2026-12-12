"""Seed data and the answer key for the Report Parser (Task 7). All data is synthetic."""
LAB_ID = "lab-demo"

LAB = {
    "name": "Demo Diagnostics (synthetic)",
    "timezone": "Asia/Kolkata",
    "callingWindow": {"start": "00:00", "end": "23:59"},  # demo: judges may test at any hour
    "maxCallAttempts": 3,
    "retryGapMinutes": 2,  # demo value
    "ringSeconds": 60,
    "maxIdentityAttempts": 3,
    "criticalThresholds": {
        "HGB": {"unit": "g/dL", "low": 7.0, "high": None},
        "PLT": {"unit": "10^3/uL", "low": 20, "high": None},
        "GLU_F": {"unit": "mg/dL", "low": 50, "high": 400},
        "K": {"unit": "mmol/L", "low": 2.5, "high": 6.5},
        "NA": {"unit": "mmol/L", "low": 120, "high": 160},
    },
}

STAFF = [("staff", "staff@example.com"), ("supervisor", "supervisor@example.com"), ("manager", "manager@example.com")]

# (id, name, yearOfBirth, group, language)
_P = [
    ("p01", "Rohan Deshmukh", 1978, "english"), ("p02", "Fatima Sheikh", 1991, "english"),
    ("p03", "Gurpreet Kaur", 1965, "english"), ("p04", "Thomas Mathew", 1952, "english"),
    ("p05", "Anita Bose", 1983, "english"),
    ("p06", "Vikram Chauhan", 1989, "hinglish"), ("p07", "Sunita Yadav", 1974, "hinglish"),
    ("p08", "Imran Qureshi", 1960, "hinglish"), ("p09", "Neha Saxena", 2001, "hinglish"),
    ("p10", "Harpreet Gill", 1957, "hinglish"),
    ("p11", "Lakshmi Narayanan", 1969, "second"), ("p12", "Karthik Subramanian", 1996, "second"),
    ("p13", "Selvi Rajan", 1958, "second"), ("p14", "Murugan Pillai", 1950, "second"),
    ("p15", "Divya Krishnan", 2004, "second"),
    ("p16", "Anjali Nair", 1987, "malayalam"), ("p17", "Joseph Varghese", 1963, "malayalam"),
    ("p18", "Rajeev Kurup", 1955, "malayalam"), ("p19", "Shabna Rahman", 1994, "malayalam"),
    ("p20", "Meera Menon", 2002, "malayalam"),
]
PATIENTS = [
    {"id": i, "name": n, "yearOfBirth": y, "group": g, "phone": f"+91 00000 000{k:02d}",
     "preferredLanguage": {"second": "ta", "malayalam": "ml"}.get(g, "en-hi"), "consentStatus": "pending"}
    for k, (i, n, y, g) in enumerate(_P, 1)
]


def T(name, value, unit, lo, hi, flag):
    return {"name": name, "value": value, "unit": unit, "refLow": lo, "refHigh": hi, "flag": flag}


HGB = lambda v, f, m=False: T("Hemoglobin", v, "g/dL", 13.0 if m else 12.0, 17.0 if m else 16.0, f)  # noqa: E731
PLT = lambda v, f: T("Platelet Count", v, "10^3/uL", 150, 410, f)  # noqa: E731
GLU = lambda v, f: T("Fasting Glucose", v, "mg/dL", 70, 100, f)  # noqa: E731
K = lambda v, f: T("Potassium", v, "mmol/L", 3.5, 5.1, f)  # noqa: E731
NA = lambda v, f: T("Sodium", v, "mmol/L", 135, 145, f)  # noqa: E731
CHOL = lambda v, f: T("Total Cholesterol", v, "mg/dL", None, 200, f)  # noqa: E731
VITD = lambda v, f: T("Vitamin D", v, "ng/mL", 30, None, f)  # noqa: E731
TSH = lambda v, f: T("TSH", v, "uIU/mL", 0.4, 4.0, f)  # noqa: E731
CREAT = lambda v, f: T("Creatinine", v, "mg/dL", 0.6, 1.3, f)  # noqa: E731
WBC = lambda v, f: T("WBC", v, "10^3/uL", 4.0, 11.0, f)  # noqa: E731
A1C = lambda v, f: T("HbA1c", v, "%", 4.0, 5.6, f)  # noqa: E731

# One report per patient; "pages" > 1 puts a page break after every 6 tests. Flags are written by hand:
# tests/test_seed.py checks each one against compute_flag.
PDFS = [
    {"file": "r01.pdf", "patient": "p01", "layout": "table", "tests": [HGB("14.8", "normal", True), PLT("245", "normal"), GLU("88", "normal"), K("4.2", "normal")]},
    {"file": "r02.pdf", "patient": "p02", "layout": "two-column", "tests": [HGB("13.1", "normal"), WBC("7.2", "normal"), TSH("2.1", "normal"), CREAT("0.8", "normal")]},
    {"file": "r03.pdf", "patient": "p03", "layout": "table", "pages": 2, "tests": [  # two pages, one text result
        HGB("10.9", "low"), PLT("168", "normal"), GLU("126", "high"), CHOL("238", "high"), NA("139", "normal"), K("4.4", "normal"),
        VITD("18", "low"), TSH("3.1", "normal"), CREAT("0.9", "normal"), WBC("6.8", "normal"), A1C("6.4", "high"),
        T("Hepatitis B Surface Antigen", "Non-reactive", "", None, None, "unknown")]},
    {"file": "r04.pdf", "patient": "p04", "layout": "list", "tests": [CHOL("262", "high"), GLU("109", "high"), HGB("11.8", "low", True), CREAT("1.0", "normal")]},
    {"file": "r05.pdf", "patient": "p05", "layout": "two-column", "tests": [HGB("6.4", "critical"), PLT("210", "normal"), WBC("9.8", "normal")]},
    {"file": "r06.pdf", "patient": "p06", "layout": "list", "tests": [K("4.6", "normal"), NA("140", "normal"), GLU("92", "normal"), CREAT("1.1", "normal")]},
    {"file": "r07.pdf", "patient": "p07", "layout": "table", "tests": [HGB("12.9", "normal"), PLT("290", "normal"), TSH("1.8", "normal"), VITD("42", "normal")]},
    {"file": "r08.pdf", "patient": "p08", "layout": "two-column", "tests": [GLU("142", "high"), A1C("7.2", "high"), K("3.2", "low"), NA("138", "normal")]},
    # g/L haemoglobin: the unit does not match the threshold's g/dL, so the flag must be unknown
    {"file": "r09.pdf", "patient": "p09", "layout": "list", "tests": [T("Hemoglobin", "118", "g/L", 120, 160, "unknown"), VITD("14", "low"), WBC("4.8", "normal")]},
    {"file": "r10.pdf", "patient": "p10", "layout": "table", "tests": [GLU("412", "critical"), NA("133", "low"), K("5.0", "normal"), CREAT("1.2", "normal")]},
    {"file": "r11.pdf", "patient": "p11", "layout": "table", "tests": [HGB("12.6", "normal"), PLT("221", "normal"), GLU("95", "normal"), CHOL("176", "normal")]},
    {"file": "r12.pdf", "patient": "p12", "layout": "list", "tests": [HGB("15.1", "normal", True), WBC("6.1", "normal"), NA("141", "normal"), K("4.0", "normal")]},
    {"file": "r13.pdf", "patient": "p13", "layout": "two-column", "tests": [CHOL("224", "high"), A1C("6.9", "high"), HGB("11.2", "low"), CREAT("0.7", "normal")]},
    {"file": "r14.pdf", "patient": "p14", "layout": "scan", "tests": [K("5.8", "high"), CREAT("1.9", "high"), NA("137", "normal")]},
    {"file": "r15.pdf", "patient": "p15", "layout": "list", "tests": [PLT("14", "critical"), HGB("11.5", "low"), WBC("3.2", "low")]},
    {"file": "r16.pdf", "patient": "p16", "layout": "table", "tests": [HGB("12.8", "normal"), PLT("260", "normal"), TSH("1.5", "normal"), VITD("35", "normal")]},
    {"file": "r17.pdf", "patient": "p17", "layout": "list", "tests": [GLU("94", "normal"), CREAT("1.0", "normal"), K("4.1", "normal"), NA("142", "normal")]},
    {"file": "r18.pdf", "patient": "p18", "layout": "two-column", "tests": [CHOL("246", "high"), GLU("118", "high"), CREAT("1.4", "high"), HGB("13.6", "normal", True)]},
    {"file": "r19.pdf", "patient": "p19", "layout": "table", "tests": [HGB("10.4", "low"), VITD("12", "low"), TSH("5.6", "high"), WBC("7.0", "normal")]},
    {"file": "r20.pdf", "patient": "p20", "layout": "list", "tests": [NA("118", "critical"), K("3.9", "normal"), GLU("90", "normal")]},
]


def ref_text(t):
    """The range as a lab prints it: "12.0 - 16.0", "< 200", "> 40"."""
    f = lambda x: f"{x:.1f}" if isinstance(x, float) else str(x)  # noqa: E731
    lo, hi = t["refLow"], t["refHigh"]
    if lo is not None and hi is not None:
        return f"{f(lo)} - {f(hi)}"
    return f"< {f(hi)}" if hi is not None else f"> {f(lo)}" if lo is not None else ""
