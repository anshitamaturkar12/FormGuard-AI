"""PDF validation report generator using PyMuPDF."""

import textwrap

import pymupdf

from app.models import Application, UploadedDocument, ValidationResult


def build_validation_report_pdf(
    application: Application,
    docs: list[UploadedDocument],
    results: list[ValidationResult],
) -> bytes:
    """Generate a clean downloadable PDF pre-submission verification report."""
    pdf = pymupdf.open()
    page = pdf.new_page()
    margin_x = 48
    y = 52
    line_height = 15

    def _write_line(text: str, fontsize: int = 10, bold: bool = False) -> None:
        nonlocal page, y
        if y > 770:
            page = pdf.new_page()
            y = 52
        fontname = "helv" if not bold else "hebo"
        page.insert_text((margin_x, y), text, fontsize=fontsize, fontname=fontname)
        y += line_height if fontsize <= 11 else line_height + 4

    def _write_wrapped(text: str, prefix: str = "", fontsize: int = 9) -> None:
        wrapped = textwrap.wrap(text, width=88) or [""]
        for idx, chunk in enumerate(wrapped):
            lead = prefix if idx == 0 else (" " * len(prefix))
            _write_line(f"{lead}{chunk}", fontsize=fontsize)

    _write_line("FormGuard AI - Pre-Submission Verification Report", fontsize=15, bold=True)
    _write_line("Smart Document Verification & Application Assistance", fontsize=10)
    y += 6

    _write_line(f"Reference Code: {application.reference_code}", fontsize=10, bold=True)
    _write_line(f"Scheme: {application.scheme_name}")
    _write_line(f"Applicant Name: {application.applicant_name_entered}")
    _write_line(f"Overall Validation Status: {application.overall_validation_status} | Workflow Status: {application.status}")
    y += 6

    pass_c = sum(1 for r in results if r.status == "PASS")
    warn_c = sum(1 for r in results if r.status == "WARNING")
    err_c = sum(1 for r in results if r.status == "ERROR")
    _write_line(f"Summary Counts: PASS={pass_c} | WARNING={warn_c} | ERROR={err_c}", fontsize=10, bold=True)
    y += 8

    _write_line(f"Uploaded Documents ({len(docs)})", fontsize=12, bold=True)
    if not docs:
        _write_line("  No documents uploaded.")
    for d in docs:
        _write_line(
            f"  - {d.document_type.name}: {d.original_filename} "
            f"({d.file_extension.upper()}, {d.file_size_bytes / 1024:.1f} KB, OCR: {d.ocr_status})"
        )
    y += 8

    _write_line(f"Validation Checks ({len(results)})", fontsize=12, bold=True)
    if not results:
        _write_line("  Validation has not been executed yet.")
    for r in results:
        _write_wrapped(f"[{r.status}] {r.rule_code}: {r.message}", prefix="  ", fontsize=9)
        if r.expected_value or r.actual_value:
            _write_wrapped(
                f"Expected: {r.expected_value or '-'} | Observed: {r.actual_value or '-'}",
                prefix="      ",
                fontsize=8,
            )
        if r.guidance:
            _write_wrapped(f"Action: {r.guidance}", prefix="      ", fontsize=8)
    y += 10

    _write_wrapped(
        "Scope & Authenticity Disclaimer: FormGuard AI verifies completeness, file format compliance, "
        "and cross-document consistency prior to submission. It does not verify legal document authenticity "
        "or certify that any uploaded document is genuine.",
        fontsize=8,
    )

    data = pdf.tobytes()
    pdf.close()
    return data
