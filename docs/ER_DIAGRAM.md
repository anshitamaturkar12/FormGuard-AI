# FormGuard AI — Entity-Relationship (ER) Diagram

All 9 normalized tables defined in [`app/models.py`](../app/models.py) and [`database/schema.sql`](../database/schema.sql) use `InnoDB` and `utf8mb4` with foreign keys and query indexes.

```mermaid
erDiagram
    USERS {
        int id PK
        varchar full_name
        varchar email UK
        varchar password_hash
        varchar role
        varchar phone
        boolean is_active_account
        datetime created_at
        datetime updated_at
    }

    APPLICATIONS {
        int id PK
        varchar reference_code UK
        int applicant_id FK
        varchar scheme_name
        varchar applicant_name_entered
        date applicant_dob_entered
        decimal declared_income
        date certificate_date_entered
        varchar status
        varchar overall_validation_status
        text notes
        datetime created_at
        datetime updated_at
    }

    DOCUMENT_TYPES {
        int id PK
        varchar code UK
        varchar name
        text description
        boolean is_active
        datetime created_at
    }

    DOCUMENT_REQUIREMENTS {
        int id PK
        varchar scheme_name
        int document_type_id FK
        boolean is_mandatory
        varchar allowed_formats
        int max_size_mb
        text required_fields_json
        text guidance_text
        datetime created_at
        datetime updated_at
    }

    UPLOADED_DOCUMENTS {
        int id PK
        int application_id FK
        int document_type_id FK
        varchar original_filename
        varchar stored_filename UK
        varchar file_path
        varchar mime_type
        varchar file_extension
        int file_size_bytes
        varchar sha256_hash
        varchar ocr_status
        text ocr_raw_text
        datetime uploaded_at
    }

    EXTRACTED_FIELDS {
        int id PK
        int uploaded_document_id FK
        varchar field_name
        varchar field_value
        float confidence_score
        boolean is_manually_corrected
        int corrected_by_user_id FK
        datetime corrected_at
        datetime created_at
    }

    VALIDATION_RESULTS {
        int id PK
        int application_id FK
        int uploaded_document_id FK
        varchar rule_code
        varchar category
        varchar status
        varchar message
        varchar expected_value
        varchar actual_value
        text guidance
        text ai_explanation
        datetime created_at
    }

    AUDIT_LOGS {
        int id PK
        int user_id FK
        varchar action
        varchar entity_type
        varchar entity_id
        text details_json
        varchar ip_address
        datetime created_at
    }

    NOTIFICATIONS {
        int id PK
        int user_id FK
        int application_id FK
        varchar title
        text message
        varchar channel
        boolean is_read
        datetime created_at
    }

    USERS ||--o{ APPLICATIONS : "submits"
    USERS ||--o{ AUDIT_LOGS : "triggers"
    USERS ||--o{ NOTIFICATIONS : "receives"
    USERS ||--o{ EXTRACTED_FIELDS : "corrects"
    DOCUMENT_TYPES ||--o{ DOCUMENT_REQUIREMENTS : "configured_in"
    DOCUMENT_TYPES ||--o{ UPLOADED_DOCUMENTS : "categorizes"
    APPLICATIONS ||--o{ UPLOADED_DOCUMENTS : "contains"
    APPLICATIONS ||--o{ VALIDATION_RESULTS : "evaluated_by"
    APPLICATIONS ||--o{ NOTIFICATIONS : "generates"
    UPLOADED_DOCUMENTS ||--o{ EXTRACTED_FIELDS : "yields"
    UPLOADED_DOCUMENTS ||--o{ VALIDATION_RESULTS : "referenced_by"
```
