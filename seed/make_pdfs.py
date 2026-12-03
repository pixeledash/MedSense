"""Write the 15 synthetic lab reports to seed/pdfs/. Run: uv run --group seed python -m seed.make_pdfs"""
import datetime
import random
import sys
from pathlib import Path

from fpdf import FPDF
from PIL import Image, ImageChops, ImageDraw, ImageFont

from seed.data import LAB, PATIENTS, PDFS, ref_text

OUT = Path(__file__).parent / "pdfs"
SEED = 42
BANNER = "SYNTHETIC DATA - NOT A REAL REPORT"


class Report(FPDF):
    def header(self):
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(200, 0, 0)
        self.cell(0, 6, BANNER, align="C", new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0)


def _head(pdf, p, rid):
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 8, LAB["name"], new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 5, f"Patient: {p['name']}    Phone: {p['phone']}    Report no: {rid}    Date: 2026-11-20",
             new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)


def _table(pdf, tests):
    w = (70, 35, 30, 55)
    pdf.set_font("Helvetica", "B", 10)
    for h, x in zip(("Test", "Result", "Unit", "Reference range"), w):
        pdf.cell(x, 8, h, border=1)
    pdf.ln()
    pdf.set_font("Helvetica", "", 10)
    for t in tests:
        for c, x in zip((t["name"], t["value"], t["unit"], ref_text(t)), w):
            pdf.cell(x, 8, c, border=1)
        pdf.ln()


def _two_column(pdf, tests):
    y0 = pdf.get_y()
    for i, t in enumerate(tests):
        x, y = 10 + 95 * (i % 2), y0 + 28 * (i // 2)
        pdf.set_xy(x, y)
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(90, 6, t["name"])
        pdf.set_font("Helvetica", "", 10)
        pdf.set_xy(x, y + 7)
        pdf.cell(90, 6, f"Result: {t['value']} {t['unit']}".rstrip())
        pdf.set_xy(x, y + 13)
        pdf.cell(90, 6, f"Reference: {ref_text(t) or 'n/a'}")


def _list(pdf, tests):
    pdf.set_font("Helvetica", "", 11)
    for t in tests:
        line = f"{t['name']}: {t['value']} {t['unit']}".rstrip()
        pdf.cell(0, 8, line + (f"   (ref {ref_text(t)})" if ref_text(t) else ""), new_x="LMARGIN", new_y="NEXT")


def _text_pdf(r, p, path):
    pdf = Report()
    pdf.set_creation_date(datetime.datetime(2026, 11, 20, tzinfo=datetime.timezone.utc))
    n = 6 if r.get("pages") == 2 else len(r["tests"])
    draw = {"table": _table, "two-column": _two_column, "list": _list}[r["layout"]]
    for i in range(0, len(r["tests"]), n):
        pdf.add_page()
        _head(pdf, p, r["file"][:3].upper())
        draw(pdf, r["tests"][i:i + n])
    pdf.output(str(path))


def _scan_pdf(r, p, path):
    w, h = 1240, 1754  # A4 at 150 dpi
    img = Image.new("L", (w, h), 255)
    d = ImageDraw.Draw(img)
    f, fb = ImageFont.load_default(30), ImageFont.load_default(36)
    d.text((80, 60), BANNER, font=fb, fill=0)
    d.text((80, 140), LAB["name"], font=fb, fill=0)
    d.text((80, 200), f"Patient: {p['name']}   Phone: {p['phone']}   Date: 2026-11-20", font=f, fill=0)
    xs = (80, 520, 760, 940)
    y = 300
    for row in [("Test", "Result", "Unit", "Reference range")] + [(t["name"], t["value"], t["unit"], ref_text(t)) for t in r["tests"]]:
        for x, c in zip(xs, row):
            d.text((x, y), c, font=f, fill=0)
        y += 60
        d.line((80, y - 12, w - 80, y - 12), fill=120, width=2)
    img = img.rotate(1.5, resample=Image.BICUBIC, expand=False, fillcolor=255)
    noise = Image.frombytes("L", (w, h), random.Random(SEED).randbytes(w * h))
    img = ImageChops.multiply(img, Image.blend(Image.new("L", (w, h), 255), noise, 0.12))
    when = "D:20261120000000Z"  # fixed, so the file is reproducible
    img.save(path, "PDF", resolution=150, creationDate=when, modDate=when)


def main(out=OUT):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    people = {p["id"]: p for p in PATIENTS}
    for r in PDFS:
        (_scan_pdf if r["layout"] == "scan" else _text_pdf)(r, people[r["patient"]], out / r["file"])


if __name__ == "__main__":
    main(*sys.argv[1:])
