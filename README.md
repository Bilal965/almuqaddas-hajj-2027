# Al-Muqaddas Tours & Travels — Haji Management CRM

Production-ready Django CRM for managing Haji registrations, private identity & passport documents, travel packages, negotiated booking agreements, payment registers, official acknowledgement receipts, financial reports, and audit logs.

## Key Features
- **Authentication & Role-Based Access Control**: Super Admin, Manager, Booking Staff, and Accounts Staff with backend-enforced permissions, email/username login, login rate limiting & lockout, remember-me sessions, password change, and password reset.
- **Executive Dashboard**: Real-time database-backed 8 KPI cards, Chart.js analytics (monthly collections & payment status breakdown), debounced AJAX search, multi-criteria filters, and Card / Compact Table views.
- **Haji Registration & Complete Profile**: Auto-incrementing serial numbers (`HM-0001`), personal & identity details (Passport, PAN, Aadhaar), initial package booking, soft delete, print-ready profile sheet, and private document vault.
- **Payment Management & Register**: Exact register columns (`SR NO`, `NAME`, `SURNAME`, `PAYMENT`, `DATE OF TRANSACTION`, `REFERENCE NO`, `AMOUNT`, `PACKAGE`, `SHARING`, `RATE`), auto-populated Haji/Package details, duplicate UTR validation, atomic balance recalculation (`DecimalField`), audit-tracked edits, controlled reversals with mandatory reason, printable HTML receipts, and ReportLab PDF acknowledgements.
- **Financial Reports & Exports**: Daily, Monthly, Package-wise, Haji-wise, Pending, Fully Paid, Partially Paid, Unpaid, and Transaction Reference reports with Excel (`.xlsx`), PDF (`.pdf`), and Print support.
- **Security**: Private media storage served only through authenticated, role-checked views; MIME + magic-byte upload verification; CSRF & XSS protection; immutable `AuditLog`; `.env` secret management.

---

## Local Development Setup

1. **Navigate to project directory**:
   ```bash
   cd almuqaddas_crm
   ```

2. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment variables**:
   ```bash
   copy .env.example .env
   ```
   For local SQLite development, defaults work out of the box (`DB_ENGINE=sqlite`, `DJANGO_DEBUG=True`).

4. **Apply database migrations**:
   ```bash
   python manage.py migrate
   ```

5. **Create Super Admin user**:
   ```bash
   python manage.py createsuperuser
   ```
   *(Tip: In Django admin or User Management, ensure your superuser has `role = SUPER_ADMIN` — superusers automatically receive full Super Admin access.)*

6. **(Optional) Seed demo data for testing**:
   ```bash
   python manage.py seed_demo_data
   ```

7. **Run the development server**:
   ```bash
   python manage.py runserver
   ```
   Open `http://127.0.0.1:8000/`.

---

## Running Automated Tests

```bash
python manage.py test
```

---

## Production Deployment Guide (PostgreSQL + Gunicorn + Nginx + HTTPS)

1. **Environment Variables (`.env`)**:
   - Set `DJANGO_DEBUG=False`
   - Generate a strong 50+ character `DJANGO_SECRET_KEY`
   - Set `DJANGO_ALLOWED_HOSTS=crm.yourdomain.com`
   - Set `DJANGO_CSRF_TRUSTED_ORIGINS=https://crm.yourdomain.com`
   - Configure PostgreSQL:
     ```env
     DB_ENGINE=postgresql
     DB_NAME=almuqaddas_crm
     DB_USER=almuqaddas_user
     DB_PASSWORD=strong_postgres_password
     DB_HOST=127.0.0.1
     DB_PORT=5432
     ```
   - Configure SMTP email settings for Forgot Password emails.

2. **Collect Static Files & Migrate**:
   ```bash
   python manage.py migrate
   python manage.py collectstatic --noinput
   ```
   Static assets are served efficiently via WhiteNoise (`CompressedManifestStaticFilesStorage`).

3. **Private Media Storage**:
   - Uploaded photos, passports, Aadhaar copies, and payment receipts reside inside `media/private/`.
   - **Do NOT configure Nginx/Apache to serve `media/private/` directly.** All file previews and downloads are authorized by Django views in `documents/views.py` and `payments/views.py`.

4. **Run Gunicorn**:
   ```bash
   gunicorn config.wsgi:application --bind 127.0.0.1:8000 --workers 3
   ```
   Proxy HTTPS traffic from Nginx to `127.0.0.1:8000` with `X-Forwarded-Proto https` header set.

---

## Database Backup & Restore

- **In-App Backup (Super Admin)**: Navigate to **Settings -> Database Backups** to download a portable JSON backup or SQLite snapshot.
- **PostgreSQL CLI Backup**:
  ```bash
  pg_dump -U almuqaddas_user -h 127.0.0.1 -F c almuqaddas_crm > backup_$(date +%Y%m%d).dump
  ```
- **PostgreSQL CLI Restore**:
  ```bash
  pg_restore -U almuqaddas_user -h 127.0.0.1 -d almuqaddas_crm --clean backup_YYYYMMDD.dump
  ```
- **Also back up `media/private/`** regularly so uploaded documents and receipts are preserved alongside the database.
