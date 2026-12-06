# FormGuard AI — Setup, Database & Deployment Guide

## 1. Windows Local Installation & Execution

### Prerequisites
- **Python 3.13+**
- **MySQL Server 8.0** (optional for quick SQLite fallback, required for full MySQL grading setup)
- **Tesseract OCR for Windows** (optional for PDFs via PyMuPDF; required for live JPG/PNG/scanned PDF OCR) — install to `C:\Program Files\Tesseract-OCR\tesseract.exe`.

### Step-by-Step Windows PowerShell Commands

```powershell
cd C:\Users\HP\Desktop\FormGuard-AI

# 1. Create and activate virtual environment
python -m venv venv
.\venv\Scripts\Activate.ps1

# 2. Install Python dependencies
pip install -r requirements.txt

# 3. Configure environment variables
Copy-Item .env.example .env
# Edit .env to set SECRET_KEY, MySQL DATABASE_URL, MCP_API_TOKEN, etc.

# 4. Initialize and seed the database
python -m flask --app run.py init-db
python -m flask --app run.py seed-db
python -m flask --app run.py db-check

# 5. Generate synthetic test documents
python scripts/generate_sample_docs.py

# 6. Run automated tests
python -m pytest -v

# 7. Start the Flask web application
python run.py
```

Open `http://127.0.0.1:5000` in your browser.

---

## 2. MySQL 8.0 Setup

1. Ensure the MySQL 8.0 service is running on `127.0.0.1:3306`.
2. Create the database schema using MySQL Workbench or `mysql` CLI:
   ```sql
   SOURCE C:/Users/HP/Desktop/FormGuard-AI/database/schema.sql;
   ```
   Or create the empty database `CREATE DATABASE formguard_ai CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;` and let `flask --app run.py init-db` create all 9 tables.
3. Set `DATABASE_URL` in `.env`:
   ```env
   DATABASE_URL=mysql+pymysql://root:YOUR_PASSWORD@127.0.0.1:3306/formguard_ai?charset=utf8mb4
   ```
4. Seed initial data:
   ```powershell
   python -m flask --app run.py seed-db
   ```

---

## 3. Docker & Docker Compose Deployment

Run the full multi-container stack (**Flask + MySQL 8.0 + n8n**):

```powershell
docker compose up --build -d
```

- Flask Web App: `http://localhost:5000`
- n8n Automation UI: `http://localhost:5678` (import `integrations/n8n/formguard_validation_workflow.json`)
- MySQL 8.0: `localhost:3306`

To stop containers:
```powershell
docker compose down
```

---

## 4. n8n & OpenClaw Configuration

- **n8n:** Import `integrations/n8n/formguard_validation_workflow.json`, activate the workflow, and set `N8N_WEBHOOK_URL=http://localhost:5678/webhook/formguard-validation-complete` in `.env`. If blank or unreachable, FormGuard AI safely records `N8N_FALLBACK_RECORDED` in `audit_logs`.
- **OpenClaw (MCP Client):** Configure OpenClaw with `integrations/openclaw/openclaw.mcp.json` and ensure `MCP_API_TOKEN` matches `.env`.
