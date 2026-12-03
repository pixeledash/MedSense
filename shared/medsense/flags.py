import math
import re
from typing import NamedTuple

from .enums import Flag


class Critical(NamedTuple):
    unit: str
    low: float | None
    high: float | None


# Keys are names lowercased with punctuation turned into spaces. A bare "glucose" is left out on
# purpose: fasting and random glucose have different thresholds, so guessing could miss a critical.
_ALIASES = {
    "HGB": ["hemoglobin", "haemoglobin", "hb", "hgb"],
    "PLT": ["platelet count", "platelets", "plt"],
    "GLU_F": ["fasting glucose", "glucose fasting", "fasting blood sugar", "fbs", "glucose f"],
    "K": ["potassium", "serum potassium"],
    "NA": ["sodium", "serum sodium"],
    "VIT_D": ["vitamin d", "vitamin d total", "25 oh vitamin d", "25 hydroxy vitamin d"],
    "CHOL": ["cholesterol", "total cholesterol"],
    "TSH": ["tsh", "thyroid stimulating hormone"],
    "HBA1C": ["hba1c", "glycated hemoglobin", "glycosylated haemoglobin", "hemoglobin a1c"],
    "CREAT": ["creatinine", "serum creatinine"],
    "WBC": ["wbc", "white blood cell count", "total leucocyte count", "tlc", "leukocyte count"],
}


def _invert(aliases):
    out = {}
    for code, names in aliases.items():
        for n in names:
            if out.setdefault(n, code) != code:  # one alias on two codes would pick the wrong threshold
                raise ValueError(f"alias {n!r} maps to {out[n]} and {code}")
    return out


_CODE = _invert(_ALIASES)


def test_code(name: str) -> str | None:
    if not isinstance(name, str):
        return None
    return _CODE.get(re.sub(r"[^a-z0-9]+", " ", name.lower()).strip())


test_code.__test__ = False  # the name starts with "test": keep pytest from collecting it


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def validate_thresholds(thresholds) -> dict[str, Critical]:
    """Raise ValueError naming the bad key. A wrong key or bound would silently lose a critical value."""
    if not isinstance(thresholds, dict):
        raise ValueError("thresholds must be a map of test code to {unit, low, high}")
    if not thresholds:  # an empty map would turn the critical check off without a word
        raise ValueError("thresholds are empty")
    out = {}
    for key, c in thresholds.items():
        if key not in _ALIASES:
            raise ValueError(f"threshold key {key!r} is not a canonical test code")
        try:
            c = Critical(**c) if isinstance(c, dict) else Critical(*c)
        except (TypeError, ValueError):
            raise ValueError(f"threshold {key!r} must be {{unit, low, high}}") from None
        if not isinstance(c.unit, str) or not c.unit.strip():
            raise ValueError(f"threshold {key!r} has no unit")
        if any(b is not None and not _num(b) for b in (c.low, c.high)):
            raise ValueError(f"threshold {key!r} has a bound that is not a finite number")
        if c.low is None and c.high is None:
            raise ValueError(f"threshold {key!r} has no bound")
        out[key] = c._replace(unit=c.unit.strip())
    return out


def compute_flag(name, value, unit, ref_low, ref_high, thresholds) -> Flag:
    thresholds = validate_thresholds(thresholds)
    code = test_code(name)
    if code is None or not isinstance(value, str) or not re.fullmatch(r"\d*\.?\d+", value.strip()):
        return Flag.unknown  # also "<0.01", text and "1_0"
    v = float(value)
    crit = thresholds.get(code)
    if crit is not None:
        if not isinstance(unit, str) or unit.strip() != crit.unit:  # g/L against g/dL would be silently wrong
            return Flag.unknown
        if (crit.low is not None and v <= crit.low) or (crit.high is not None and v >= crit.high):
            return Flag.critical
    bounds = [b for b in (ref_low, ref_high) if b is not None]
    if not bounds or not all(_num(b) for b in bounds) or (len(bounds) == 2 and ref_low > ref_high):
        return Flag.unknown
    if ref_low is not None and v < ref_low:
        return Flag.low
    if ref_high is not None and v > ref_high:
        return Flag.high
    return Flag.normal
