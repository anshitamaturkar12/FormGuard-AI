"""Phase 6 comprehensive tests covering upload restrictions, isolated mismatches, and end-to-end PASS + reports."""

import io
from pathlib import Path

from app.extensions import db
from app.models import Application, DocumentType, ExtractedField, UploadedDocument
from app.services import ocr_service


def _login(client, email: str, password: str):
    return client.post("/auth/login", data={"email": email, "password": password}, follow_redirects=False)


def test_file_upload_size_limit_and_empty_file_rejected(client, app):
    """Upload engine must reject 0-byte empty files and files exceeding requirement max_size_mb."""
    assert _login(client, "applicant@formguard.local", "Applicant@12345").status_code == 302

    with app.app_context():
        seeded_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
        photo_dt = DocumentType.query.filter_by(code="photograph").first()
        app_id = seeded_app.id
        photo_dt_id = photo_dt.id

    # 1. Empty 0-byte JPEG rejected
    empty_resp = client.post(
        f"/applications/{app_id}/upload",
        data={f"file_{photo_dt_id}": (io.BytesIO(b""), "empty.jpg")},
        content_type="multipart/form-data",
    )
    assert empty_resp.status_code == 400
    assert b"empty (0 bytes)" in empty_resp.data

    # 2. Oversized > 2 MB JPEG rejected against Passport Photograph 2 MB requirement
    oversized_bytes = b"\xff\xd8\xff\xe0" + (b"0" * (2 * 1024 * 1024 + 512))
    big_resp = client.post(
        f"/applications/{app_id}/upload",
        data={f"file_{photo_dt_id}": (io.BytesIO(oversized_bytes), "too_big_photo.jpg")},
        content_type="multipart/form-data",
    )
    assert big_resp.status_code == 400
    assert b"exceeds the maximum allowed limit of 2 MB" in big_resp.data

    with app.app_context():
        assert UploadedDocument.query.filter_by(application_id=app_id).count() == 0


def test_isolated_date_mismatch_and_isolated_name_mismatch(client, app):
    """Verify date mismatch and name mismatch independently produce clear two-value evidence."""
    assert _login(client, "applicant@formguard.local", "Applicant@12345").status_code == 302

    sample_dir = Path("tests/sample_docs")
    income_pdf = (sample_dir / "synthetic_income_certificate_match.pdf").read_bytes()

    with app.app_context():
        seeded_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
        income_dt = DocumentType.query.filter_by(code="income_certificate").first()
        app_id = seeded_app.id
        income_dt_id = income_dt.id

    upload_res = client.post(
        f"/applications/{app_id}/upload",
        data={f"file_{income_dt_id}": (io.BytesIO(income_pdf), "income.pdf")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert upload_res.status_code == 200

    with app.app_context():
        doc = UploadedDocument.query.filter_by(application_id=app_id, document_type_id=income_dt_id).first()
        doc_id = doc.id
        # Case A: Isolated Date Mismatch (name matches, date differs)
        date_field = ExtractedField.query.filter_by(uploaded_document_id=doc_id, field_name="issue_date").first()
        date_field.field_value = "2026-01-05"
        db.session.commit()

    res_date = client.post(f"/api/v1/applications/{app_id}/validate")
    assert res_date.status_code == 200
    rules_a = {r["rule_code"]: r for r in res_date.get_json()["results"]}
    assert "DATE_MISMATCH" in rules_a
    assert rules_a["DATE_MISMATCH"]["status"] == "WARNING"
    assert "2026-02-10" in rules_a["DATE_MISMATCH"]["expected_value"]
    assert "2026-01-05" in rules_a["DATE_MISMATCH"]["actual_value"]
    assert "NAME_MISMATCH" not in rules_a

    # Case B: Isolated Name Mismatch (date restored to match, name differs)
    with app.app_context():
        date_field = ExtractedField.query.filter_by(uploaded_document_id=doc_id, field_name="issue_date").first()
        name_field = ExtractedField.query.filter_by(uploaded_document_id=doc_id, field_name="applicant_name").first()
        date_field.field_value = "2026-02-10"
        name_field.field_value = "Rohan Sharma"
        name_field.confidence_score = 0.95
        db.session.commit()

    res_name = client.post(f"/api/v1/applications/{app_id}/validate")
    assert res_name.status_code == 200
    rules_b = {r["rule_code"]: r for r in res_name.get_json()["results"]}
    assert "NAME_MISMATCH" in rules_b
    assert rules_b["NAME_MISMATCH"]["status"] == "ERROR"
    assert "Aarav Sharma" in rules_b["NAME_MISMATCH"]["expected_value"]
    assert "Rohan Sharma" in rules_b["NAME_MISMATCH"]["actual_value"]
    assert "DATE_MISMATCH" not in rules_b


def test_end_to_end_successful_validation_and_report_generation(client, app, monkeypatch):
    """Complete happy path: register -> create app -> upload 4 docs -> validate PASS -> JSON & HTML reports."""
    monkeypatch.setattr(ocr_service, "_resolve_tesseract_cmd", lambda cmd: "tesseract")
    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_data",
        lambda img, output_type=None: {
            "text": ["Applicant", "Name:", "Neha", "Kulkarni", "Roll", "Number:", "SB2026-9001", "Issue", "Date:", "2026-02-10"],
            "conf": ["94", "94", "94", "94", "94", "94", "94", "94", "94", "94"],
        },
    )

    # 1. Register & login new applicant
    reg = client.post(
        "/auth/register",
        data={
            "full_name": "Neha Kulkarni",
            "email": "neha@example.com",
            "password": "NehaPassword123",
            "confirm_password": "NehaPassword123",
        },
        follow_redirects=False,
    )
    assert reg.status_code == 302
    assert _login(client, "neha@example.com", "NehaPassword123").status_code == 302

    # 2. Create new application
    create_app_resp = client.post(
        "/applications/new",
        data={
            "scheme_name": "State Merit Scholarship 2026",
            "applicant_name_entered": "Neha Kulkarni",
            "applicant_dob_entered": "2005-03-18",
            "declared_income": "180000",
            "certificate_date_entered": "2026-02-10",
        },
        follow_redirects=False,
    )
    assert create_app_resp.status_code == 302

    with app.app_context():
        new_app = Application.query.filter_by(applicant_name_entered="Neha Kulkarni").first()
        app_id = new_app.id
        dt_map = {dt.code: dt.id for dt in DocumentType.query.all()}

    # 3. Upload 4 valid documents matching Neha Kulkarni
    import pymupdf

    def _make_pdf_bytes(lines: list[str]) -> bytes:
        doc = pymupdf.open()
        page = doc.new_page()
        y = 72
        for ln in lines:
            page.insert_text((72, y), ln, fontsize=12)
            y += 22
        data = doc.tobytes()
        doc.close()
        return data

    form_pdf = _make_pdf_bytes(["Applicant Name: Neha Kulkarni", "Application Date: 2026-02-15"])
    inc_pdf = _make_pdf_bytes(
        [
            "Applicant Name: Neha Kulkarni",
            "Certificate Number: INC-2026-7711",
            "Issue Date: 2026-02-10",
            "Annual Income: 180000",
        ]
    )
    sample_dir = Path("tests/sample_docs")
    marksheet_png = (sample_dir / "synthetic_marksheet.png").read_bytes()
    photo_jpg = (sample_dir / "synthetic_passport_photo.jpg").read_bytes()

    up = client.post(
        f"/applications/{app_id}/upload",
        data={
            f"file_{dt_map['application_form']}": (io.BytesIO(form_pdf), "neha_form.pdf"),
            f"file_{dt_map['income_certificate']}": (io.BytesIO(inc_pdf), "neha_income.pdf"),
            f"file_{dt_map['marksheet']}": (io.BytesIO(marksheet_png), "neha_marksheet.png"),
            f"file_{dt_map['photograph']}": (io.BytesIO(photo_jpg), "neha_photo.jpg"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert up.status_code == 200

    # 4. Run validation -> overall PASS
    val = client.post(f"/api/v1/applications/{app_id}/validate")
    assert val.status_code == 200
    vjson = val.get_json()
    assert vjson["validation"]["overall_status"] == "PASS"
    assert vjson["validation"]["counts"]["ERROR"] == 0
    assert vjson["validation"]["counts"]["WARNING"] == 0
    assert vjson["correction_checklist"] == []

    # 5. Verify both JSON & HTML report generation
    json_rep = client.get(f"/applications/{app_id}/report.json")
    assert json_rep.status_code == 200
    assert json_rep.get_json()["application"]["overall_validation_status"] == "PASS"

    html_rep = client.get(f"/applications/{app_id}/report")
    assert html_rep.status_code == 200
    assert b"Neha Kulkarni" in html_rep.data
    assert b"Authenticity Disclaimer" in html_rep.data
