"""Generate purely synthetic sample documents (PDF, PNG, JPG) for FormGuard AI testing and demo.

All names, dates, certificate numbers, and income figures are synthetic academic test fixtures.
"""

from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "tests" / "sample_docs"


def create_pdf(path: Path, title: str, lines: list[str]) -> None:
    """Create a synthetic PDF document with crisp extractable text."""
    doc = pymupdf.open()
    page = doc.new_page()
    y = 72
    page.insert_text((72, y), title, fontsize=16)
    y += 36
    for line in lines:
        page.insert_text((72, y), line, fontsize=12)
        y += 22
    doc.save(str(path))
    doc.close()


def create_text_image(path: Path, title: str, lines: list[str], fmt: str = "PNG") -> None:
    """Create a synthetic document image (PNG/JPG) using Pillow."""
    img = Image.new("RGB", (900, 520), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([(20, 20), (880, 500)], outline=(11, 37, 69), width=3)
    draw.text((45, 45), title, fill=(11, 37, 69))
    y = 95
    for line in lines:
        draw.text((45, y), line, fill=(20, 20, 20))
        y += 32
    img.save(str(path), format=fmt)


def create_blank_scan(path: Path) -> None:
    """Create a deliberately blank/unreadable PNG scan for graceful failure testing."""
    img = Image.new("RGB", (400, 300), color=(240, 240, 240))
    img.save(str(path), format="PNG")


def generate_all(target_dir: Path = OUTPUT_DIR) -> list[Path]:
    """Generate the complete synthetic document set."""
    target_dir.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []

    app_form = target_dir / "synthetic_application_form.pdf"
    create_pdf(
        app_form,
        "STATE MERIT SCHOLARSHIP 2026 - APPLICATION FORM (SYNTHETIC)",
        [
            "Applicant Name: Aarav Sharma",
            "Application Date: 2026-02-15",
            "Scheme: State Merit Scholarship 2026",
            "Declared Annual Income: 180000",
        ],
    )
    files.append(app_form)

    income_match = target_dir / "synthetic_income_certificate_match.pdf"
    create_pdf(
        income_match,
        "OFFICE OF THE REVENUE OFFICER - INCOME CERTIFICATE (SYNTHETIC)",
        [
            "Certificate Number: INC-2026-88421",
            "Applicant Name: Aarav Sharma",
            "Issue Date: 10-02-2026",
            "Annual Income: INR 180,000",
        ],
    )
    files.append(income_match)

    income_mismatch = target_dir / "synthetic_income_certificate_mismatch.pdf"
    create_pdf(
        income_mismatch,
        "OFFICE OF THE REVENUE OFFICER - INCOME CERTIFICATE (SYNTHETIC)",
        [
            "Certificate Number: INC-2026-99102",
            "Applicant Name: Aarav S. Verma",
            "Issue Date: 2025-11-20",
            "Annual Income: INR 240,000",
        ],
    )
    files.append(income_mismatch)

    marksheet_png = target_dir / "synthetic_marksheet.png"
    create_text_image(
        marksheet_png,
        "STATE BOARD EXAMINATION MARKSHEET (SYNTHETIC)",
        [
            "Applicant Name: Aarav Sharma",
            "Roll Number: SB2026-4410",
            "Issue Date: 2026-02-10",
            "Percentage: 91.50%",
        ],
        fmt="PNG",
    )
    files.append(marksheet_png)

    photo_jpg = target_dir / "synthetic_passport_photo.jpg"
    img = Image.new("RGB", (300, 360), color=(230, 240, 255))
    draw = ImageDraw.Draw(img)
    draw.ellipse([(95, 70), (205, 180)], fill=(180, 200, 225), outline=(11, 37, 69), width=2)
    draw.rectangle([(70, 200), (230, 330)], fill=(19, 64, 116))
    img.save(str(photo_jpg), format="JPEG")
    files.append(photo_jpg)

    blank_png = target_dir / "synthetic_unreadable_scan.png"
    create_blank_scan(blank_png)
    files.append(blank_png)

    return files


if __name__ == "__main__":
    generated = generate_all()
    for p in generated:
        print(f"Generated: {p}")
