# FormGuard AI — Automated Test Report & Evidence

**Test Framework:** `pytest 9.2.0` on Python `3.13.6` (Windows)  
**Test Environment:** `APP_ENV=testing` (`sqlite:///:memory:` isolated database + `tmp_path` isolated upload folder)  
**CI Workflow:** [`.github/workflows/ci.yml`](../.github/workflows/ci.yml)

---

## Summary Result

- **Command:** `.\venv\Scripts\python.exe -m pytest -v`
- **Observed Result:** **28 passed in 87.11s** (0 failed, 0 skipped)

---

## Requirement-to-Test Mapping (28 Tests Across 7 Suites)

| Requirement Area | Test Function(s) | File | Outcome |
|---|---|---|---|
| **Schema & Seed Integrity** | `test_all_nine_tables_created`, `test_seed_is_idempotent` | `tests/test_phase1_auth_db.py` | PASS |
| **Authentication & Password Hashing** | `test_password_hashing_and_verification`, `test_registration_creates_applicant_and_blocks_duplicates`, `test_health_endpoints` | `tests/test_phase1_auth_db.py` | PASS |
| **Role-Based Access & Ownership** | `test_role_based_access_control`, `test_role_permissions_and_ownership_isolation` | `tests/test_phase1_auth_db.py`, `tests/test_phase2_workflows.py` | PASS |
| **Application & Admin Checklist CRUD + Toggle** | `test_applicant_navigation_and_application_crud`, `test_admin_requirement_management_and_audit_trail`, `test_admin_toggle_requirement_and_csrf_enforcement` | `tests/test_phase2_workflows.py`, `tests/test_phase7_enhancements.py` | PASS |
| **Missing Documents** | `test_file_upload_security_and_validation_states`, `test_chatbot_application_context_ownership_and_missing_doc_explanation` | `tests/test_phase2_workflows.py`, `tests/test_phase7_enhancements.py` | PASS |
| **Invalid File Formats, Magic Bytes & Restrictions** | `test_file_upload_security_and_validation_states`, `test_file_upload_size_limit_and_empty_file_rejected` | `tests/test_phase2_workflows.py`, `tests/test_phase6_comprehensive.py` | PASS |
| **OCR Extraction, Low Confidence & Replace** | `test_pymupdf_pdf_extraction_and_field_normalization`, `test_tesseract_image_ocr_extraction_and_confidence`, `test_unreadable_scan_and_uncertain_ocr_handled_gracefully`, `test_replace_document_revalidation_pdf_report_and_low_confidence_ocr` | `tests/test_phase3_ocr.py`, `tests/test_phase7_enhancements.py` | PASS |
| **Date & Name Mismatch / Uncertain OCR Policy** | `test_date_and_name_mismatch_detected_from_ocr`, `test_uncertain_ocr_produces_warning_not_auto_reject`, `test_logical_date_sanity_and_rest_validation_endpoints`, `test_isolated_date_mismatch_and_isolated_name_mismatch` | `tests/test_phase3_ocr.py`, `tests/test_phase4_validation.py`, `tests/test_phase6_comprehensive.py` | PASS |
| **Successful Validation & PDF/JSON Reports** | `test_end_to_end_successful_validation_and_report_generation`, `test_replace_document_revalidation_pdf_report_and_low_confidence_ocr` | `tests/test_phase6_comprehensive.py`, `tests/test_phase7_enhancements.py` | PASS |
| **RAG, n8n & MCP Permission Checks** | `test_rag_retrieval_citations_and_assistant_api`, `test_n8n_workflow_dispatch_fallback_webhook_and_callback`, `test_mcp_controlled_tools_permissions_and_openclaw_artifacts` | `tests/test_phase5_ai_integrations.py` | PASS |
| **AI Chatbot Widget, Auth, Citations, Fallback & Branding** | `test_chatbot_widget_visibility_and_branding_independence`, `test_unauthorized_chatbot_api_access_rejected`, `test_chatbot_api_citations_empty_rejection_and_unknown_fallback`, `test_chatbot_application_context_ownership_and_missing_doc_explanation` | `tests/test_phase7_enhancements.py` | PASS |

---

## Notes on Host Environment & Mocks Used in Tests

- **Database Isolation:** Automated tests run against `sqlite:///:memory:` (`TestingConfig`) so tests remain fast, repeatable, and isolated. MySQL 8.0 DDL is provided in `database/schema.sql`.
- **Tesseract Binary:** Because `tesseract.exe` was not installed on the local Windows test host, image OCR tests verify Pillow preprocessing and `pytesseract` word/confidence parsing using a deterministic `image_to_data` stub, while `test_unreadable_scan_and_uncertain_ocr_handled_gracefully` verifies graceful fallback when the binary is absent. In GitHub Actions CI (`ubuntu-latest`) and `Dockerfile`, `tesseract-ocr` is installed natively.
- **n8n & External LLM:** Tests verify both the offline deterministic fallback mode and mocked webhook delivery/authenticated callback (`POST /api/v1/integrations/n8n/callback`).
