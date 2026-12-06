# FormGuard AI — Automated Test Report & Evidence

**Test Framework:** `pytest 9.2.0` on Python `3.13.6` (Windows)  
**Test Environment:** `APP_ENV=testing` (`sqlite:///:memory:` isolated database + `tmp_path` isolated upload folder)  
**CI Workflow:** [`.github/workflows/ci.yml`](../.github/workflows/ci.yml)

---

## Summary Result

- **Command:** `.\venv\Scripts\python.exe -m pytest -v`
- **Observed Result:** **22 passed in 75.33s** (0 failed, 0 skipped)

---

## Requirement-to-Test Mapping (22 Tests Across 6 Suites)

| Requirement Area | Test Function(s) | File | Outcome |
|---|---|---|---|
| **Schema & Seed Integrity** | `test_all_nine_tables_created`, `test_seed_is_idempotent` | `tests/test_phase1_auth_db.py` | PASS |
| **Authentication & Password Hashing** | `test_password_hashing_and_verification`, `test_registration_creates_applicant_and_blocks_duplicates`, `test_health_endpoints` | `tests/test_phase1_auth_db.py` | PASS |
| **Role-Based Access & Ownership** | `test_role_based_access_control`, `test_role_permissions_and_ownership_isolation` | `tests/test_phase1_auth_db.py`, `tests/test_phase2_workflows.py` | PASS |
| **Application & Admin Checklist CRUD** | `test_applicant_navigation_and_application_crud`, `test_admin_requirement_management_and_audit_trail` | `tests/test_phase2_workflows.py` | PASS |
| **Missing Documents** | `test_file_upload_security_and_validation_states` (`Missing required document: Marksheet`) | `tests/test_phase2_workflows.py` | PASS |
| **Invalid File Formats & Magic Bytes** | `test_file_upload_security_and_validation_states` (rejects spoofed `.pdf` & disallowed `.png`) | `tests/test_phase2_workflows.py` | PASS |
| **File Upload Restrictions (Size & Empty)** | `test_file_upload_size_limit_and_empty_file_rejected` (0-byte & >2 MB rejected) | `tests/test_phase6_comprehensive.py` | PASS |
| **OCR Extraction (PyMuPDF & Tesseract)** | `test_pymupdf_pdf_extraction_and_field_normalization`, `test_tesseract_image_ocr_extraction_and_confidence`, `test_unreadable_scan_and_uncertain_ocr_handled_gracefully` | `tests/test_phase3_ocr.py` | PASS |
| **Date Mismatch & Sanity** | `test_date_and_name_mismatch_detected_from_ocr`, `test_logical_date_sanity_and_rest_validation_endpoints`, `test_isolated_date_mismatch_and_isolated_name_mismatch` | `tests/test_phase3_ocr.py`, `tests/test_phase4_validation.py`, `tests/test_phase6_comprehensive.py` | PASS |
| **Name Mismatch & Uncertain OCR Policy** | `test_uncertain_ocr_produces_warning_not_auto_reject`, `test_isolated_date_mismatch_and_isolated_name_mismatch` | `tests/test_phase4_validation.py`, `tests/test_phase6_comprehensive.py` | PASS |
| **Successful Validation & Report Generation** | `test_end_to_end_successful_validation_and_report_generation` (JSON + printable HTML report) | `tests/test_phase6_comprehensive.py` | PASS |
| **RAG, n8n & MCP Permission Checks** | `test_rag_retrieval_citations_and_assistant_api`, `test_n8n_workflow_dispatch_fallback_webhook_and_callback`, `test_mcp_controlled_tools_permissions_and_openclaw_artifacts` | `tests/test_phase5_ai_integrations.py` | PASS |

---

## Notes on Host Environment & Mocks Used in Tests

- **Database Isolation:** Automated unit/integration tests run against `sqlite:///:memory:` (`TestingConfig`) so tests remain fast, repeatable, and do not mutate development MySQL data. Live MySQL connectivity is configured via `.env` (`mysql+pymysql://...`) and DDL is provided in `database/schema.sql`.
- **Tesseract Binary:** Because `tesseract.exe` was not installed on the local Windows test host, image OCR tests in `test_phase3_ocr.py` and `test_phase6_comprehensive.py` verify real Pillow preprocessing + `pytesseract` word/confidence parsing using a deterministic `image_to_data` stub, while `test_unreadable_scan_and_uncertain_ocr_handled_gracefully` verifies graceful fallback when the binary is absent. In GitHub Actions CI (`ubuntu-latest`), `tesseract-ocr` is installed via `apt-get`.
- **n8n & External LLM:** Tests verify both the local offline fallback mode and mocked HTTP webhook dispatch/authenticated callback (`POST /api/v1/integrations/n8n/callback`).
