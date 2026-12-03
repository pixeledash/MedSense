import pytest

from medsense import flags
from medsense.flags import Critical, compute_flag, validate_thresholds

T = {"HGB": Critical("g/dL", 7.0, None), "K": Critical("mmol/L", 2.5, 6.5)}


@pytest.mark.parametrize("name,value,unit,lo,hi,want", [
    ("Hemoglobin", "13.5", "g/dL", 12, 16, "normal"),
    ("Haemoglobin", "10.9", "g/dL", 12, 16, "low"),
    ("Hb", "6.1", "g/dL", 12, 16, "critical"),
    ("Hb", "61", "g/L", 120, 160, "unknown"),            # unit differs from threshold
    ("Potassium", "6.5", "mmol/L", 3.5, 5.1, "critical"),  # bound is inclusive
    ("Potassium", "2.5", "mmol/L", 3.5, 5.1, "critical"),  # lower bound too
    ("Potassium", "5.6", "mmol/L", 3.5, 5.1, "high"),
    ("Hb", "7.0", "g/dL", 12, 16, "critical"),           # inclusive, one-sided threshold
    ("Vitamin D", "25", "ng/mL", 30, 100, "low"),         # known test, no threshold
    ("Cholesterol", "190", "mg/dL", None, 200, "normal"),  # one-sided range
    ("Cholesterol", "250", "mg/dL", None, 200, "high"),
    ("Vitamin D", "25", "ng/mL", None, None, "unknown"),
    ("HIV I & II", "Non-reactive", "", None, None, "unknown"),
    ("TSH", "<0.01", "mIU/L", 0.4, 4.0, "unknown"),
    ("TSH", ">100", "mIU/L", 0.4, 4.0, "unknown"),
    ("TSH", "1_0", "mIU/L", 0.4, 4.0, "unknown"),         # float() would accept this
    ("Zorblax", "3", "U", 1, 5, "unknown"),               # not in the alias map
    ("Glucose", "3", "mg/dL", 70, 100, "unknown"),        # ambiguous: fasting or random
    ("Hemoglobin", "13.5", "g/dL", 16, 12, "unknown"),    # reversed range
    ("Vitamin D", "25", "ng/mL", float("nan"), 100, "unknown"),
    ("Vitamin D", "25", "ng/mL", 30, float("inf"), "unknown"),
    ("Hemoglobin", None, "g/dL", 12, 16, "unknown"),
    ("Hemoglobin", 13.5, "g/dL", 12, 16, "unknown"),
    (None, "13.5", "g/dL", 12, 16, "unknown"),
    ("Hb", "6.1", " g/dL ", 12, 16, "critical"),          # unit is stripped, then matched exactly
    ("Hb", "6.1", "G/DL", 12, 16, "unknown"),
    ("Hb", "6.1", "g/dL", 16, 12, "critical"),            # critical does not need a sane range
])
def test_flag(name, value, unit, lo, hi, want):
    assert compute_flag(name, value, unit, lo, hi, T) == want


def test_demo_codes_and_common_tests_are_mapped():
    names = {"Hb": "HGB", "Platelet Count": "PLT", "Fasting Glucose": "GLU_F", "Potassium": "K",
             "Sodium": "NA", "Vitamin D": "VIT_D", "Cholesterol": "CHOL", "TSH": "TSH",
             "HbA1c": "HBA1C", "Creatinine": "CREAT", "WBC": "WBC", "  haemoglobin ": "HGB"}
    assert {n: flags.test_code(n) for n in names} == names
    assert flags.test_code("Zorblax") is None


def test_lab_thresholds_may_be_firestore_dicts():
    t = {"HGB": {"unit": "g/dL", "low": 7.0, "high": None}}
    assert compute_flag("Hb", "6.1", "g/dL", 12, 16, t) == "critical"


@pytest.mark.parametrize("bad", [
    {"Hemoglobin": Critical("g/dL", 7.0, None)},          # test name, not a code
    {"hgb": Critical("g/dL", 7.0, None)},                 # lowercase code
    {"HGB": Critical("g/dL", float("nan"), None)},
    {"HGB": Critical("g/dL", None, float("inf"))},
    {"HGB": Critical("g/dL", "7", None)},
    {"HGB": Critical("g/dL", True, None)},
    {"HGB": Critical("", 7.0, None)},
    {"HGB": {"unit": "g/dL", "low": 7.0}},                # dict missing a key
    {"HGB": None},
    {"HGB": Critical("g/dL", None, None)},                # no bound: it could never fire
    {"HGB": Critical("   ", 7.0, None)},
    None, [], "HGB", [("HGB", Critical("g/dL", 7.0, None))],   # not a map
    {},                                                   # empty map: no critical check at all
])
def test_bad_thresholds_raise_naming_the_key(bad):
    with pytest.raises(ValueError, match=next(iter(bad), "empty") if isinstance(bad, dict) else "map|empty"):
        validate_thresholds(bad)
    with pytest.raises(ValueError):
        compute_flag("Hb", "6.1", "g/dL", 12, 16, bad)


def test_good_thresholds_pass():
    validate_thresholds(T)


def test_threshold_unit_is_stripped_like_the_value_unit():
    t = {"HGB": Critical(" g/dL ", 7.0, None)}
    assert compute_flag("Hb", "6.1", "g/dL", 12, 16, t) == "critical"


def test_duplicate_alias_is_refused():
    with pytest.raises(ValueError, match="hb"):
        flags._invert({"HGB": ["hb"], "K": ["hb"]})


def test_test_code_is_not_collected_by_pytest():
    assert flags.test_code.__test__ is False
