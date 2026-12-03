"""Step 5 of Task 7: all seed PDFs through the real Report Parser models, compared with the answer key.

Model calls only (project grestok-hack, location global). Credentials come from gcloud's active account and
are given to the client explicitly: Application Default Credentials are never used. Nothing is written
to Firestore or the bucket.   uv run python seed/accuracy.py
"""
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "shared"), str(ROOT / "services" / "report-parser")]

import report_parser as rp  # noqa: E402
from google.oauth2.credentials import Credentials  # noqa: E402
from seed.data import LAB, PDFS  # noqa: E402

PROJECT = "grestok-hack"


def main():
    token = subprocess.run(["gcloud", "auth", "print-access-token"], capture_output=True, text=True, check=True).stdout.strip()
    model = rp.adk_model(Credentials(token), PROJECT)
    print(f"run date {date.today()}  primary {rp.PRIMARY}  fallback {rp.FALLBACK}  image-only {rp.IMAGE_MODEL}")
    print(f"{'report':7}{'layout':12}{'model':24}{'tests':7}{'fields':9}{'flags':8}result")
    totals = [0, 0, 0, 0, 0]  # reports, passed, fields, fields ok, flags ok
    fired = unsafe = 0  # range/value cross-check fired; reports stored "parsed" with a wrong value or flag
    for p in PDFS:
        want = p["tests"]
        problems = []
        try:
            parsed, used, why, text = rp.parse_pdf(model, (ROOT / "seed/pdfs" / p["file"]).read_bytes())
        except Exception as e:
            parsed, used, why, text = None, "-", f"{e.__class__.__name__}: {str(e)[:200]}", None
        fields = ok = flags_ok = 0
        got, status, reason = [], "parse_failed", None
        if parsed:
            rep = rp.build_report(parsed, LAB, text)
            got, status, reason = rep["tests"], rep["status"], rep.get("reviewReason")
            fired += reason == "range check failed"
            if len(got) != len(want):
                problems.append(f"{len(got)} tests, expected {len(want)}")
        else:
            problems.append(why)
        for w in want:
            g = next((t for t in got if t["name"] == w["name"]), None)
            for k in ("name", "value", "unit", "refLow", "refHigh"):
                fields += 1
                gv = g[k] if g else None
                if g and gv == w[k]:
                    ok += 1
                else:
                    problems.append(f"{w['name']}.{k}: got {gv!r}, want {w[k]!r}")
            if g and g["flag"] == w["flag"]:
                flags_ok += 1
            else:
                problems.append(f"{w['name']}.flag: got {g and g['flag']!r}, want {w['flag']!r}")
        wrong = bool(problems)  # before the review reason is added: any wrong test, value, range or flag
        unsafe += wrong and status == "parsed"
        if reason:
            problems.append(f"review: {reason}")
        passed = not problems
        print(f"{p['file'][:-4]:7}{p['layout']:12}{used or '-':24}{len(got)}/{len(want):<5}{ok}/{fields:<7}{flags_ok}/{len(want):<6}{'PASS' if passed else 'FAIL'}  [{status}]{'  UNSAFE' if wrong and status == 'parsed' else ''}")
        for x in problems:
            print("   ", x)
        totals = [totals[0] + 1, totals[1] + passed, totals[2] + fields, totals[3] + ok, totals[4] + flags_ok]
    print(f"TOTAL reports {totals[1]}/{totals[0]}  fields {totals[3]}/{totals[2]}  flags {totals[4]}/{sum(len(p['tests']) for p in PDFS)}")
    print(f"range check fired {fired}  parsed-but-wrong {unsafe}")
    return totals[1] != totals[0]


if __name__ == "__main__":
    sys.exit(main())
