"""OCR extraction and configurable field parsing service.

Supports:
- Digital PDF text extraction via PyMuPDF (fitz)
- Scanned PDF page rasterization + Tesseract OCR fallback
- Image preprocessing (Pillow) + Tesseract OCR (pytesseract) with per-word confidence
- Graceful handling of unreadable/corrupt scans or unavailable Tesseract binary
"""

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

import pymupdf
import pytesseract
from PIL import Image, ImageOps, UnidentifiedImageError
from pytesseract import Output, TesseractError, TesseractNotFoundError

from app.extensions import db
from app.models import DocumentRequirement, ExtractedField, UploadedDocument

DATE_FORMATS = (
    "%Y-%m-%d",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%Y/%m/%d",
    "%d.%m.%Y",
    "%d %b %Y",
    "%d %B %Y",
    "%b %d, %Y",
    "%B %d, %Y",
)

FIELD_PATTERNS: dict[str, list[re.Pattern]] = {
    "applicant_name": [
        re.compile(
            r"(?:Applicant\s*Name|Student\s*Name|Candidate\s*Name|Full\s*Name|Name)\s*[:\-]\s*"
            r"([A-Za-z][A-Za-z .'\-]{1,80}?)"
            r"(?=\s*(?:\r?\n|$|(?:Roll|Issue|Application|Certificate|Cert\.?|Annual|Family|Income|Scheme|Percentage|CGPA|Marks|Date)\b))",
            re.IGNORECASE,
        ),
    ],
    "issue_date": [
        re.compile(r"(?:Issue\s*Date|Certificate\s*Date|Date\s*of\s*Issue|Issued\s*On)\s*[:\-]\s*([0-9]{2,4}[-/.][0-9]{1,2}[-/.][0-9]{2,4}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})", re.IGNORECASE),
    ],
    "application_date": [
        re.compile(r"(?:Application\s*Date|Submission\s*Date|Date)\s*[:\-]\s*([0-9]{2,4}[-/.][0-9]{1,2}[-/.][0-9]{2,4}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})", re.IGNORECASE),
    ],
    "certificate_number": [
        re.compile(r"(?:Certificate\s*(?:Number|No\.?)|Cert\.?\s*No\.?|Reference\s*No\.?)\s*[:\-]\s*([A-Za-z0-9/\-]{4,40})", re.IGNORECASE),
    ],
    "annual_income": [
        re.compile(r"(?:Annual\s*(?:Family\s*)?Income|Family\s*Income|Income)\s*[:\-]\s*(?:INR|Rs\.?|₹)?\s*([0-9][0-9,]*(?:\.\d{1,2})?)", re.IGNORECASE),
    ],
    "roll_number": [
        re.compile(r"(?:Roll\s*(?:Number|No\.?)|Registration\s*No\.?|Seat\s*No\.?)\s*[:\-]\s*([A-Za-z0-9/\-]{3,30})", re.IGNORECASE),
    ],
    "percentage": [
        re.compile(r"(?:Percentage|CGPA|Marks|Score)\s*[:\-]\s*([0-9]{1,3}(?:\.\d{1,2})?\s*%?)", re.IGNORECASE),
    ],
}


def normalize_date_string(raw_date: str) -> str:
    """Attempt to normalize an extracted date string into ISO YYYY-MM-DD format."""
    cleaned = " ".join(raw_date.strip().split())
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date().isoformat()
        except ValueError:
            continue
    return cleaned


def _resolve_tesseract_cmd(configured_cmd: str | None) -> str | None:
    """Locate an existing tesseract executable path if available."""
    if configured_cmd and Path(configured_cmd).is_file():
        return configured_cmd
    which_path = shutil.which("tesseract")
    if which_path:
        return which_path
    return None


def _run_tesseract_on_image(img: Image.Image, tesseract_cmd: str | None) -> tuple[str, float, str | None]:
    """Preprocess a Pillow image and run Tesseract OCR with per-word confidence."""
    resolved = _resolve_tesseract_cmd(tesseract_cmd)
    if not resolved:
        return "", 0.0, "Tesseract OCR executable not found on host; configure TESSERACT_CMD or enter fields manually."

    pytesseract.pytesseract.tesseract_cmd = resolved
    gray = ImageOps.grayscale(img)
    enhanced = ImageOps.autocontrast(gray)
    if enhanced.width < 900:
        scale = 2
        enhanced = enhanced.resize((enhanced.width * scale, enhanced.height * scale), Image.Resampling.LANCZOS)

    try:
        data = pytesseract.image_to_data(enhanced, output_type=Output.DICT)
    except (TesseractNotFoundError, TesseractError, OSError) as exc:
        return "", 0.0, f"OCR engine error: {exc}"

    lines: dict[tuple[int, int, int], list[str]] = {}
    confidences: list[float] = []
    block_nums = data.get("block_num", [])
    par_nums = data.get("par_num", [])
    line_nums = data.get("line_num", [])
    n_boxes = len(data.get("text", []))
    for i in range(n_boxes):
        word = (data["text"][i] or "").strip()
        conf_raw = data["conf"][i]
        try:
            conf_val = float(conf_raw)
        except (TypeError, ValueError):
            conf_val = -1.0
        if word:
            b = block_nums[i] if i < len(block_nums) else 0
            p = par_nums[i] if i < len(par_nums) else 0
            l_num = line_nums[i] if i < len(line_nums) else 0
            lines.setdefault((b, p, l_num), []).append(word)
            if conf_val >= 0:
                confidences.append(min(max(conf_val / 100.0, 0.0), 1.0))

    raw_text = "\n".join(" ".join(words) for _, words in sorted(lines.items())).strip()
    avg_conf = round(sum(confidences) / len(confidences), 3) if confidences else 0.0
    if not raw_text:
        return "", 0.0, "No readable text could be detected in the uploaded image."
    return raw_text, avg_conf, None


def extract_text_from_document(file_path: str, file_ext: str, tesseract_cmd: str | None = None) -> dict:
    """Extract raw text and confidence score from a PDF, JPG, or PNG file."""
    ext = file_ext.lower()
    path = Path(file_path)
    if not path.is_file():
        return {"status": "failed", "raw_text": "", "confidence": 0.0, "error": "Stored file not found on disk."}

    if ext == "pdf":
        try:
            with pymupdf.open(str(path)) as pdf_doc:
                if pdf_doc.page_count == 0:
                    return {"status": "failed", "raw_text": "", "confidence": 0.0, "error": "PDF contains zero pages."}
                text_chunks = [page.get_text("text").strip() for page in pdf_doc]
                combined_text = "\n".join(chunk for chunk in text_chunks if chunk).strip()
                if len(combined_text) >= 15:
                    return {
                        "status": "completed",
                        "raw_text": combined_text,
                        "confidence": 0.95,
                        "error": None,
                    }

                # Scanned PDF fallback: rasterize pages and run Tesseract OCR
                ocr_texts: list[str] = []
                ocr_confs: list[float] = []
                last_err: str | None = None
                for page in pdf_doc:
                    pix = page.get_pixmap(dpi=200)
                    mode = "RGBA" if pix.alpha else "RGB"
                    img = Image.frombytes(mode, [pix.width, pix.height], pix.samples)
                    page_text, page_conf, err = _run_tesseract_on_image(img, tesseract_cmd)
                    if page_text:
                        ocr_texts.append(page_text)
                        ocr_confs.append(page_conf)
                    if err:
                        last_err = err

                if ocr_texts:
                    avg = round(sum(ocr_confs) / len(ocr_confs), 3)
                    return {"status": "completed", "raw_text": "\n".join(ocr_texts), "confidence": avg, "error": None}
                status = "unavailable" if last_err and "not found" in last_err.lower() else "failed"
                return {"status": status, "raw_text": "", "confidence": 0.0, "error": last_err or "Scanned PDF contained no readable text."}
        except Exception as exc:
            return {"status": "failed", "raw_text": "", "confidence": 0.0, "error": f"Unreadable PDF file: {exc}"}

    # Image files (JPG / JPEG / PNG)
    try:
        with Image.open(str(path)) as verify_img:
            verify_img.verify()
        with Image.open(str(path)) as img:
            raw_text, conf, err = _run_tesseract_on_image(img, tesseract_cmd)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        return {"status": "failed", "raw_text": "", "confidence": 0.0, "error": f"Corrupt or unreadable image scan: {exc}"}

    if err:
        status = "unavailable" if "not found" in err.lower() else "failed"
        return {"status": status, "raw_text": raw_text, "confidence": conf, "error": err}

    return {"status": "completed", "raw_text": raw_text, "confidence": conf, "error": None}


def parse_fields_from_text(
    raw_text: str,
    configured_fields: list[str],
    base_confidence: float,
) -> list[dict]:
    """Extract configured and standard fields from raw OCR/PDF text."""
    results: list[dict] = []
    target_fields = list(dict.fromkeys(configured_fields))

    # Include any standard fields discovered even if not explicitly listed
    for standard_key in ("applicant_name", "issue_date", "application_date", "certificate_number", "annual_income", "roll_number"):
        if standard_key not in target_fields:
            # Only add extra fields if they actually match in text
            patterns = FIELD_PATTERNS.get(standard_key, [])
            for pat in patterns:
                if pat.search(raw_text or ""):
                    target_fields.append(standard_key)
                    break

    for field_name in target_fields:
        patterns = FIELD_PATTERNS.get(field_name, [])
        if not patterns:
            # Generic label fallback for custom admin-configured fields (e.g. caste_category -> Caste Category:)
            human_label = re.escape(field_name.replace("_", " "))
            patterns = [re.compile(rf"{human_label}\s*[:\-]\s*([^\n\r,;]+)", re.IGNORECASE)]

        extracted_val: str | None = None
        for pat in patterns:
            match = pat.search(raw_text or "")
            if match:
                extracted_val = match.group(1).strip()
                break

        if extracted_val is not None:
            if "date" in field_name:
                extracted_val = normalize_date_string(extracted_val)
            elif field_name == "annual_income":
                extracted_val = extracted_val.replace(",", "")

            results.append(
                {
                    "field_name": field_name,
                    "field_value": extracted_val,
                    "confidence_score": round(base_confidence, 3),
                }
            )
        else:
            results.append(
                {
                    "field_name": field_name,
                    "field_value": None,
                    "confidence_score": 0.0,
                }
            )

    return results


def process_document_ocr(uploaded_doc: UploadedDocument, tesseract_cmd: str | None = None) -> dict:
    """Run OCR/PDF extraction for an UploadedDocument and persist ExtractedField rows.

    Preserves manually corrected fields unless overwritten by explicit re-run only for uncorrected fields.
    """
    application = uploaded_doc.application
    req = DocumentRequirement.query.filter_by(
        scheme_name=application.scheme_name,
        document_type_id=uploaded_doc.document_type_id,
    ).first()
    configured_fields: list[str] = json.loads(req.required_fields_json or "[]") if req else []

    extraction = extract_text_from_document(
        uploaded_doc.file_path,
        uploaded_doc.file_extension,
        tesseract_cmd=tesseract_cmd,
    )

    uploaded_doc.ocr_status = extraction["status"]
    if extraction["raw_text"]:
        uploaded_doc.ocr_raw_text = extraction["raw_text"]
    elif extraction["error"]:
        uploaded_doc.ocr_raw_text = f"[OCR Notice] {extraction['error']}"

    # Keep track of existing manually corrected fields so re-running OCR doesn't erase user edits
    existing_fields = {f.field_name: f for f in uploaded_doc.extracted_fields.all()}
    parsed = parse_fields_from_text(
        extraction["raw_text"],
        configured_fields,
        extraction["confidence"],
    )

    for item in parsed:
        fname = item["field_name"]
        existing = existing_fields.get(fname)
        if existing and existing.is_manually_corrected:
            continue
        if existing:
            existing.field_value = item["field_value"]
            existing.confidence_score = item["confidence_score"]
        else:
            db.session.add(
                ExtractedField(
                    uploaded_document_id=uploaded_doc.id,
                    field_name=fname,
                    field_value=item["field_value"],
                    confidence_score=item["confidence_score"],
                    is_manually_corrected=False,
                )
            )

    db.session.commit()
    return {
        "document_id": uploaded_doc.id,
        "ocr_status": uploaded_doc.ocr_status,
        "confidence": extraction["confidence"],
        "error": extraction["error"],
        "fields_count": len(parsed),
    }
