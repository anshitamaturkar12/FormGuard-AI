# FormGuard AI — Project Limitations & Scope Boundaries

1. **No Legal Authenticity Verification:**  
   FormGuard AI verifies completeness, file formats, size caps, and cross-document field consistency before submission. It **does not** verify cryptographic signatures, government QR codes, watermarks, or whether an uploaded document is legally genuine.

2. **OCR Dependency on Scan Quality & Host Binary:**  
   - Digital PDFs extract cleanly via **PyMuPDF** with no external binary.  
   - Scanned PDFs, JPGs, and PNGs require **Tesseract OCR** (`tesseract.exe` on Windows or `tesseract-ocr` in Linux/Docker). If Tesseract is absent or scans are blurry, FormGuard AI marks OCR status `unavailable`/`failed` and relies on manual entry/review rather than guessing or rejecting.

3. **Regex-Based Field Extraction Layouts:**  
   Structured field extraction (`applicant_name`, `issue_date`, `certificate_number`, `annual_income`, `roll_number`) uses curated regex patterns suited for labeled forms and certificates. Unlabeled or heavily tabular layouts may require manual correction in the **OCR Review** screen.

4. **External Service Fallbacks:**  
   External LLM phrasing (`AI_PROVIDER=openai`), **n8n** workflow execution (`N8N_WEBHOOK_URL`), and **OpenClaw** agent usage require their respective credentials or running services. When unconfigured, FormGuard AI uses its transparent local fallback (`deterministic_rag_fallback` / `local_fallback`).

5. **Single-Node Storage & Session Scaling:**  
   Uploaded files are stored on the local filesystem (`uploads/`) rather than distributed object storage (S3/Blob), and chatbot conversation history is kept in the signed Flask session (`session["chatbot_history"]`). For multi-instance horizontal scaling, moving uploads to object storage and chat history to Redis/MySQL is recommended.
