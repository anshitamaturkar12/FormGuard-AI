"""Deterministic pre-submission validation engine for FormGuard AI.

Evaluates against admin-configured DocumentRequirement rules:
1. Application metadata completeness & logical date sanity (DOB vs today, cert date vs DOB).
2. Document checklist completeness (mandatory vs. optional documents).
3. Uploaded document format & size compliance.
4. Mandatory extracted field presence per document requirement.
5. Cross-document consistency (name, certificate date, annual income) with clear
   side-by-side evidence values.
6. Confidence-aware uncertain OCR handling (flags WARNING for manual review;
   never auto-rejects an application based on uncertain OCR).

Never claims to verify legal document authenticity or certify genuineness.
"""

import json
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from app.extensions import db
from app.models import (
    Application,
    DocumentRequirement,
    Notification,
    UploadedDocument,
    ValidationResult,
)

LOW_CONFIDENCE_THRESHOLD = 0.70


def _norm(value: str | None) -> str:
    """Normalize text for case-insensitive whitespace-collapsed comparison."""
    return " ".join((value or "").strip().lower().split())


def _parse_decimal_safe(raw_val: str | None) -> Decimal | None:
    """Parse numeric currency string cleanly."""
    if not raw_val:
        return None
    cleaned = raw_val.replace(",", "").strip()
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _parse_iso_date_safe(raw_val: str | None) -> date | None:
    """Parse ISO YYYY-MM-DD date string safely."""
    if not raw_val:
        return None
    try:
        return date.fromisoformat(raw_val.strip())
    except ValueError:
        return None


def build_correction_checklist(results: list[ValidationResult]) -> list[dict]:
    """Build a prioritized correction checklist from ERROR and WARNING validation results."""
    ordered = sorted(
        (r for r in results if r.status in ("ERROR", "WARNING")),
        key=lambda r: (0 if r.status == "ERROR" else 1, r.id or 0),
    )
    checklist: list[dict] = []
    for r in ordered:
        fix_target = "form" if (r.rule_code.startswith("FORM_") or r.rule_code in ("DATE_MISMATCH", "NAME_MISMATCH", "INCOME_MISMATCH")) else "upload"
        if r.uploaded_document_id and r.rule_code.startswith(("MISSING_FIELD_", "UNCERTAIN_OCR_", "OCR_REVIEW_")):
            fix_target = "ocr_review"
        checklist.append(
            {
                "id": r.id,
                "rule_code": r.rule_code,
                "category": r.category,
                "severity": r.status,
                "message": r.message,
                "expected_value": r.expected_value,
                "actual_value": r.actual_value,
                "guidance": r.guidance,
                "uploaded_document_id": r.uploaded_document_id,
                "fix_target": fix_target,
            }
        )
    return checklist


def run_application_validation(application: Application, triggered_by_user_id: int | None = None) -> dict:
    """Execute deterministic validation checks for an application and persist results."""
    ValidationResult.query.filter_by(application_id=application.id).delete()

    results: list[ValidationResult] = []
    today = date.today()
    requirements = (
        DocumentRequirement.query.filter_by(scheme_name=application.scheme_name, is_enabled=True)
        .order_by(DocumentRequirement.is_mandatory.desc(), DocumentRequirement.id.asc())
        .all()
    )
    uploaded_docs = UploadedDocument.query.filter_by(application_id=application.id).all()
    docs_by_type: dict[int, list[UploadedDocument]] = {}
    for doc in uploaded_docs:
        docs_by_type.setdefault(doc.document_type_id, []).append(doc)

    # -------------------------------------------------------------------------
    # 1. Application Form Metadata & Logical Date Checks
    # -------------------------------------------------------------------------
    if application.applicant_name_entered and len(application.applicant_name_entered.strip()) >= 2:
        results.append(
            ValidationResult(
                application_id=application.id,
                rule_code="FORM_NAME_PRESENT",
                category="Application Metadata",
                status="PASS",
                message="Applicant name is entered on the application form.",
                expected_value="Non-empty applicant name",
                actual_value=f"Form: {application.applicant_name_entered}",
                guidance="No action required.",
            )
        )
    else:
        results.append(
            ValidationResult(
                application_id=application.id,
                rule_code="FORM_NAME_MISSING",
                category="Application Metadata",
                status="ERROR",
                message="Applicant name is missing on the application form.",
                expected_value="Full legal name",
                actual_value="Missing",
                guidance="Edit your application and enter your full name matching your supporting documents.",
            )
        )

    if application.applicant_dob_entered is None:
        results.append(
            ValidationResult(
                application_id=application.id,
                rule_code="FORM_DOB_MISSING",
                category="Application Metadata",
                status="WARNING",
                message="Date of birth is not entered on the application form.",
                expected_value="YYYY-MM-DD",
                actual_value="Not provided",
                guidance="Add your date of birth in Edit Application for complete cross-document verification.",
            )
        )
    elif application.applicant_dob_entered >= today:
        results.append(
            ValidationResult(
                application_id=application.id,
                rule_code="FORM_DOB_INVALID_FUTURE",
                category="Application Metadata",
                status="ERROR",
                message="Date of birth cannot be today or in the future.",
                expected_value=f"< {today.isoformat()}",
                actual_value=f"Form DOB: {application.applicant_dob_entered.isoformat()}",
                guidance="Correct the date of birth on your application form.",
            )
        )
    else:
        results.append(
            ValidationResult(
                application_id=application.id,
                rule_code="FORM_DOB_PRESENT",
                category="Application Metadata",
                status="PASS",
                message="Date of birth is valid on the application form.",
                expected_value=f"Date before {today.isoformat()}",
                actual_value=f"Form DOB: {application.applicant_dob_entered.isoformat()}",
                guidance="No action required.",
            )
        )

    if application.certificate_date_entered is None:
        results.append(
            ValidationResult(
                application_id=application.id,
                rule_code="FORM_CERT_DATE_MISSING",
                category="Application Metadata",
                status="WARNING",
                message="Income/supporting certificate date is not entered on the form.",
                expected_value="Certificate issue date (YYYY-MM-DD)",
                actual_value="Not provided",
                guidance="Enter the certificate issue date so FormGuard AI can cross-check it against your uploaded certificate.",
            )
        )
    else:
        if application.certificate_date_entered > today:
            results.append(
                ValidationResult(
                    application_id=application.id,
                    rule_code="FORM_CERT_DATE_FUTURE",
                    category="Application Metadata",
                    status="WARNING",
                    message="Entered certificate date is in the future — flagged for manual review.",
                    expected_value=f"<= {today.isoformat()}",
                    actual_value=f"Form Certificate Date: {application.certificate_date_entered.isoformat()}",
                    guidance="Verify that the entered certificate date is not a typo.",
                )
            )
        if application.applicant_dob_entered and application.certificate_date_entered < application.applicant_dob_entered:
            results.append(
                ValidationResult(
                    application_id=application.id,
                    rule_code="FORM_CERT_DATE_BEFORE_DOB",
                    category="Date Consistency",
                    status="ERROR",
                    message="Certificate issue date is earlier than applicant date of birth.",
                    expected_value=f"Certificate Date >= DOB ({application.applicant_dob_entered.isoformat()})",
                    actual_value=f"Certificate Date: {application.certificate_date_entered.isoformat()}",
                    guidance="Check both Date of Birth and Certificate Date on the application form.",
                )
            )

    # -------------------------------------------------------------------------
    # 2. Admin-Configured Document Requirements, Format, OCR & Consistency
    # -------------------------------------------------------------------------
    if not requirements:
        results.append(
            ValidationResult(
                application_id=application.id,
                rule_code="NO_REQUIREMENTS_CONFIGURED",
                category="Checklist Configuration",
                status="WARNING",
                message=f"No document checklist rules are configured for scheme '{application.scheme_name}'.",
                expected_value="Admin-configured document checklist",
                actual_value="0 rules",
                guidance="Contact an administrator to configure required documents for this scheme.",
            )
        )

    # Track names/dates across multiple uploaded documents to catch inter-document conflicts
    seen_doc_names: list[tuple[str, str, UploadedDocument]] = []

    for req in requirements:
        doc_type = req.document_type
        matched_docs = docs_by_type.get(req.document_type_id, [])

        if not matched_docs:
            if req.is_mandatory:
                results.append(
                    ValidationResult(
                        application_id=application.id,
                        rule_code=f"MISSING_DOC_{doc_type.code.upper()}",
                        category="Document Completeness",
                        status="ERROR",
                        message=f"Missing required document: {doc_type.name}",
                        expected_value=f"{doc_type.name} ({req.allowed_formats.upper()}, <= {req.max_size_mb} MB)",
                        actual_value="Not uploaded",
                        guidance=req.guidance_text or f"Upload your {doc_type.name} before submitting.",
                    )
                )
            else:
                results.append(
                    ValidationResult(
                        application_id=application.id,
                        rule_code=f"OPTIONAL_DOC_{doc_type.code.upper()}",
                        category="Document Completeness",
                        status="WARNING",
                        message=f"Optional document not uploaded: {doc_type.name}",
                        expected_value=f"Optional ({req.allowed_formats.upper()})",
                        actual_value="Not uploaded",
                        guidance=req.guidance_text or f"Upload {doc_type.name} if applicable to your application.",
                    )
                )
            continue

        allowed_exts = {e.strip().lower() for e in req.allowed_formats.split(",") if e.strip()}
        max_bytes = req.max_size_mb * 1024 * 1024
        required_fields = json.loads(req.required_fields_json or "[]")

        for doc in matched_docs:
            ext_ok = doc.file_extension.lower() in allowed_exts
            size_ok = 0 < doc.file_size_bytes <= max_bytes

            if not ext_ok:
                results.append(
                    ValidationResult(
                        application_id=application.id,
                        uploaded_document_id=doc.id,
                        rule_code=f"INVALID_FORMAT_{doc_type.code.upper()}",
                        category="Format Validation",
                        status="ERROR",
                        message=f"Invalid file format for {doc_type.name}: .{doc.file_extension.upper()}",
                        expected_value=f"Allowed: {req.allowed_formats.upper()}",
                        actual_value=f"Uploaded: .{doc.file_extension.upper()} ({doc.original_filename})",
                        guidance=f"Remove '{doc.original_filename}' and upload a file in {req.allowed_formats.upper()} format.",
                    )
                )
            elif not size_ok:
                results.append(
                    ValidationResult(
                        application_id=application.id,
                        uploaded_document_id=doc.id,
                        rule_code=f"INVALID_SIZE_{doc_type.code.upper()}",
                        category="Format Validation",
                        status="ERROR",
                        message=f"File size limit exceeded for {doc_type.name}.",
                        expected_value=f"<= {req.max_size_mb} MB",
                        actual_value=f"{doc.file_size_bytes / (1024 * 1024):.2f} MB ({doc.original_filename})",
                        guidance=f"Compress or re-scan '{doc.original_filename}' to under {req.max_size_mb} MB.",
                    )
                )
            else:
                results.append(
                    ValidationResult(
                        application_id=application.id,
                        uploaded_document_id=doc.id,
                        rule_code=f"DOC_UPLOADED_{doc_type.code.upper()}",
                        category="Document Completeness",
                        status="PASS",
                        message=f"{doc_type.name} uploaded in valid {doc.file_extension.upper()} format.",
                        expected_value=f"{req.allowed_formats.upper()} (<= {req.max_size_mb} MB)",
                        actual_value=f"{doc.original_filename} ({doc.file_size_bytes / 1024:.1f} KB)",
                        guidance="Document meets file format and size requirements.",
                    )
                )

            fields_by_name = {f.field_name: f for f in doc.extracted_fields.all()}
            has_manual_override = any(f.is_manually_corrected for f in fields_by_name.values())

            # Never auto-reject on unreadable scan / unavailable OCR binary
            if doc.ocr_status in ("failed", "unavailable") and required_fields and not has_manual_override:
                results.append(
                    ValidationResult(
                        application_id=application.id,
                        uploaded_document_id=doc.id,
                        rule_code=f"OCR_REVIEW_REQUIRED_{doc_type.code.upper()}",
                        category="OCR Readability",
                        status="WARNING",
                        message=f"OCR could not read text cleanly from {doc_type.name} — flagged for manual review.",
                        expected_value="Readable text for required fields",
                        actual_value=f"OCR status: {doc.ocr_status}",
                        guidance="Open OCR Review & Correction for this document to verify or enter fields manually, or upload a clearer scan.",
                    )
                )

            # Check mandatory configured fields for this document requirement
            for req_field in required_fields:
                ef = fields_by_name.get(req_field)
                if not ef or not (ef.field_value or "").strip():
                    results.append(
                        ValidationResult(
                            application_id=application.id,
                            uploaded_document_id=doc.id,
                            rule_code=f"MISSING_FIELD_{req_field.upper()}",
                            category="Mandatory Field Check",
                            status="WARNING",
                            message=f"Required field '{req_field}' is missing or unreadable in {doc_type.name}.",
                            expected_value=f"Required field: {req_field}",
                            actual_value="Missing / blank",
                            guidance=f"Open OCR Review for {doc_type.name} and verify or manually enter '{req_field}'.",
                        )
                    )
                elif (not ef.is_manually_corrected) and ef.confidence_score < LOW_CONFIDENCE_THRESHOLD:
                    results.append(
                        ValidationResult(
                            application_id=application.id,
                            uploaded_document_id=doc.id,
                            rule_code=f"UNCERTAIN_OCR_{req_field.upper()}",
                            category="OCR Confidence Review",
                            status="WARNING",
                            message=f"Low OCR confidence ({int(ef.confidence_score * 100)}%) for '{req_field}' in {doc_type.name} — manual review recommended.",
                            expected_value="Confidence >= 70% or manual confirmation",
                            actual_value=f"{ef.field_value} ({int(ef.confidence_score * 100)}%)",
                            guidance="Confirm or correct this extracted value in OCR Review; uncertain OCR never causes automatic rejection.",
                        )
                    )

            # Cross-document consistency checks with clear two-value evidence
            for field in fields_by_name.values():
                if not field.field_value:
                    continue

                if field.field_name == "applicant_name":
                    seen_doc_names.append((doc_type.name, field.field_value, doc))
                    is_uncertain = (not field.is_manually_corrected) and field.confidence_score < LOW_CONFIDENCE_THRESHOLD
                    if _norm(field.field_value) != _norm(application.applicant_name_entered):
                        results.append(
                            ValidationResult(
                                application_id=application.id,
                                uploaded_document_id=doc.id,
                                rule_code="NAME_MISMATCH",
                                category="Cross-Document Consistency",
                                status="WARNING" if is_uncertain else "ERROR",
                                message=(
                                    f"Name mismatch between application form and {doc_type.name}"
                                    + (" (uncertain OCR — flagged for manual review)." if is_uncertain else ".")
                                ),
                                expected_value=f"Form Name: {application.applicant_name_entered}",
                                actual_value=f"{doc_type.name}: {field.field_value}",
                                guidance="Compare the entered form name with the document spelling, and fix either the form or OCR value.",
                            )
                        )
                    else:
                        results.append(
                            ValidationResult(
                                application_id=application.id,
                                uploaded_document_id=doc.id,
                                rule_code=f"NAME_MATCHED_{doc_type.code.upper()}",
                                category="Cross-Document Consistency",
                                status="PASS",
                                message=f"Applicant name in {doc_type.name} matches the application form.",
                                expected_value=f"Form Name: {application.applicant_name_entered}",
                                actual_value=f"{doc_type.name}: {field.field_value}",
                                guidance="No action required.",
                            )
                        )

                elif field.field_name in ("issue_date", "certificate_date"):
                    extracted_date = _parse_iso_date_safe(field.field_value)
                    if extracted_date and application.applicant_dob_entered and extracted_date < application.applicant_dob_entered:
                        results.append(
                            ValidationResult(
                                application_id=application.id,
                                uploaded_document_id=doc.id,
                                rule_code="DOC_DATE_BEFORE_DOB",
                                category="Date Consistency",
                                status="ERROR",
                                message=f"Extracted date in {doc_type.name} is earlier than applicant date of birth.",
                                expected_value=f">= DOB ({application.applicant_dob_entered.isoformat()})",
                                actual_value=f"{doc_type.name} Date: {extracted_date.isoformat()}",
                                guidance="Verify the document date in OCR Review and your application DOB.",
                            )
                        )

                    if application.certificate_date_entered:
                        expected_date = application.certificate_date_entered.isoformat()
                        actual_date = field.field_value.strip()
                        if actual_date != expected_date:
                            results.append(
                                ValidationResult(
                                    application_id=application.id,
                                    uploaded_document_id=doc.id,
                                    rule_code="DATE_MISMATCH",
                                    category="Date Consistency",
                                    status="WARNING",
                                    message=f"Certificate date differs between form and {doc_type.name} — flagged for manual review.",
                                    expected_value=f"Form Certificate Date: {expected_date}",
                                    actual_value=f"{doc_type.name} Date: {actual_date}",
                                    guidance="Compare the two dates and update whichever value contains an error before submitting.",
                                )
                            )
                        else:
                            results.append(
                                ValidationResult(
                                    application_id=application.id,
                                    uploaded_document_id=doc.id,
                                    rule_code=f"DATE_MATCHED_{doc_type.code.upper()}",
                                    category="Date Consistency",
                                    status="PASS",
                                    message=f"Certificate date in {doc_type.name} matches the application form.",
                                    expected_value=f"Form Certificate Date: {expected_date}",
                                    actual_value=f"{doc_type.name} Date: {actual_date}",
                                    guidance="No action required.",
                                )
                            )

                elif field.field_name == "annual_income" and application.declared_income is not None:
                    extracted_inc = _parse_decimal_safe(field.field_value)
                    if extracted_inc is not None:
                        if extracted_inc != application.declared_income:
                            results.append(
                                ValidationResult(
                                    application_id=application.id,
                                    uploaded_document_id=doc.id,
                                    rule_code="INCOME_MISMATCH",
                                    category="Cross-Document Consistency",
                                    status="WARNING",
                                    message=f"Annual income in {doc_type.name} differs from declared income — flagged for review.",
                                    expected_value=f"Form Income: {application.declared_income}",
                                    actual_value=f"{doc_type.name}: {extracted_inc}",
                                    guidance="Ensure declared annual income on your form matches your income certificate.",
                                )
                            )
                        else:
                            results.append(
                                ValidationResult(
                                    application_id=application.id,
                                    uploaded_document_id=doc.id,
                                    rule_code=f"INCOME_MATCHED_{doc_type.code.upper()}",
                                    category="Cross-Document Consistency",
                                    status="PASS",
                                    message=f"Annual income in {doc_type.name} matches declared income.",
                                    expected_value=f"Form Income: {application.declared_income}",
                                    actual_value=f"{doc_type.name}: {extracted_inc}",
                                    guidance="No action required.",
                                )
                            )

    # Inter-document name consistency check across uploaded documents
    if len(seen_doc_names) >= 2:
        base_doc_name, base_val, _ = seen_doc_names[0]
        for other_doc_name, other_val, other_doc in seen_doc_names[1:]:
            if _norm(base_val) != _norm(other_val):
                results.append(
                    ValidationResult(
                        application_id=application.id,
                        uploaded_document_id=other_doc.id,
                        rule_code="CROSS_DOC_NAME_CONFLICT",
                        category="Cross-Document Consistency",
                        status="WARNING",
                        message=f"Extracted name differs between {base_doc_name} and {other_doc_name}.",
                        expected_value=f"{base_doc_name}: {base_val}",
                        actual_value=f"{other_doc_name}: {other_val}",
                        guidance="Verify that both supporting documents carry consistent applicant name spelling.",
                    )
                )

    for res in results:
        db.session.add(res)

    error_count = sum(1 for r in results if r.status == "ERROR")
    warning_count = sum(1 for r in results if r.status == "WARNING")
    pass_count = sum(1 for r in results if r.status == "PASS")

    if error_count > 0:
        overall_status = "ERROR"
        app_status = "needs_correction"
    elif warning_count > 0:
        overall_status = "WARNING"
        app_status = "needs_correction"
    else:
        overall_status = "PASS"
        app_status = "ready_for_submission"

    application.overall_validation_status = overall_status
    application.status = app_status
    application.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)

    db.session.add(
        Notification(
            user_id=triggered_by_user_id or application.applicant_id,
            application_id=application.id,
            title=f"Validation {overall_status}: {application.reference_code}",
            message=f"Checks complete — {pass_count} PASS, {warning_count} WARNING, {error_count} ERROR.",
            channel="in_app",
        )
    )
    db.session.commit()

    return {
        "overall_status": overall_status,
        "application_status": app_status,
        "counts": {"PASS": pass_count, "WARNING": warning_count, "ERROR": error_count},
        "total_checks": len(results),
        "checklist_count": error_count + warning_count,
    }


def execute_validation_and_integrations(
    application: Application,
    triggered_by_user_id: int | None = None,
    ai_provider: str = "fallback",
    ai_api_key: str = "",
    ai_model: str = "",
    n8n_webhook_url: str = "",
) -> dict:
    """Run deterministic validation, enrich findings with grounded RAG explanations, and dispatch n8n webhook."""
    from app.services.n8n_service import trigger_validation_workflow
    from app.services.rag_service import explain_validation_finding

    summary = run_application_validation(application, triggered_by_user_id=triggered_by_user_id)
    results = ValidationResult.query.filter_by(application_id=application.id).order_by(ValidationResult.id.asc()).all()

    rag_mode = "not_needed"
    for finding in results:
        if finding.status in ("ERROR", "WARNING"):
            rag_out = explain_validation_finding(
                finding=finding,
                scheme_name=application.scheme_name,
                ai_provider=ai_provider,
                ai_api_key=ai_api_key,
                ai_model=ai_model,
            )
            finding.ai_explanation = rag_out["explanation"]
            rag_mode = rag_out["mode"]
    db.session.commit()

    n8n_dispatch = trigger_validation_workflow(
        application=application,
        validation_summary=summary,
        webhook_url=n8n_webhook_url,
        triggered_by_user_id=triggered_by_user_id,
    )
    summary["rag_mode"] = rag_mode
    summary["n8n_dispatch"] = {
        "mode": n8n_dispatch["mode"],
        "delivered": n8n_dispatch["delivered"],
    }
    return summary
