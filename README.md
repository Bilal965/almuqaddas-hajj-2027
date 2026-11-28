# Multi-Tenant White-Label Haji Management SaaS CRM

Production-ready multi-company Django SaaS CRM with **database-per-tenant isolation**, structured address management, document verification & operational checklists, white-label branding, subscription plans, and a separate Platform Super Admin Console.

## Architecture Highlights
- **Master Database (`default`):** Stores `PlatformAdmin`, `Company`, `TenantDatabaseConfig` (Fernet-encrypted credentials), `TenantDomain` (subdomains & custom domains), `SubscriptionPlan`, `CompanySubscription`, `SubscriptionInvoice`, `GlobalPlatformSettings`, `PlatformAuditLog`, and `PlatformBackupRecord`.
- **Database-Per-Tenant Isolation:** Every company gets its own physical PostgreSQL database (`tenant_<slug>`) in production or isolated SQLite database (`tenant_dbs/tenant_<slug>.sqlite3`) in local development, routed dynamically by `config.database_routers.TenantDatabaseRouter` and `tenant_core.middleware.TenantResolutionMiddleware`.
- **Platform Super Admin Panel (`/platform/`):** Separate authentication (`PlatformAdmin` in Master DB), 12-section console for provisioning companies, managing tenant DBs/migrations, plans, billing, domains, audit logs, and per-tenant backups/restores.
- **Company Admin Panel (`/accounts/settings/`):** Full white-label branding (logos, favicon, colors, website), company details, invoice/receipt headers & footers, and system settings.
- **Haji CRM Modules:** Structured 8-field international address with country-aware PIN validation, Personal/Passport/Travel details with expiry alerts, Document Verification & Operational Checklist (Aadhaar Linked, PAN Linked, Vaccination + certificate, Welcome Kit), 7-card Profile UI, Payment Register, official PDF receipts, and Excel/PDF exports.

---

## Local Development Setup

```powershell
cd C:\Users\Admin\.gemini\antigravity\scratch\almuqaddas_crm
pip install -r requirements.txt
copy .env.example .env
python manage.py bootstrap_platform --platform-password "YourStrongPlatformPassword!" --company-admin-password "YourCompanyAdminPassword!"
python manage.py collectstatic --noinput
python manage.py runserver 127.0.0.1:8000
```

- **Al-Muqaddas Tenant Portal:** `http://127.0.0.1:8000/` or `http://almuqaddas.localhost:8000/`
- **Platform Super Admin Console:** `http://127.0.0.1:8000/platform/login/`

*(Provision additional agencies from `/platform/companies/new/` and access them at `http://<subdomain>.localhost:8000/`.)*

---

## Running Automated Tests

```powershell
python manage.py test -v 1
```

---

## Production Deployment (PostgreSQL + Gunicorn + Nginx + HTTPS)

1. Set `DJANGO_ENV=production`, `DJANGO_DEBUG=False`, a strong `DJANGO_SECRET_KEY`, and `TENANT_DB_ENCRYPTION_KEY` (valid Fernet key) in `.env`.
2. Configure `DB_ENGINE=postgresql` with a Master PostgreSQL user granted `CREATEDB` and `CREATEROLE` so `TenantProvisioningService` can automatically create `tenant_<slug>` databases and roles.
3. Configure wildcard subdomain DNS (`*.platformdomain.com`) and custom domain CNAMEs pointing to Nginx, passing `Host` and `X-Forwarded-Proto: https` headers to Gunicorn (`config.wsgi:application`).
4. Keep `media/private/` out of public Nginx static serving; all tenant documents and brand assets are served through Django views.
