# Mobile & Integration REST API v1

All mobile endpoints live under `/api/v1/` on the same Django CRM backend and resolve the target tenant strictly from the verified `HTTP_HOST` portal domain (`TenantResolutionMiddleware`).

## Authentication & Multi-Tenant JWT Isolation
- `GET /api/v1/auth/tenant-info/` — Public branding lookup (company name, logo URLs, MD3 primary/secondary colors, currency).
- `POST /api/v1/auth/login/` — Authenticates existing `CustomUser` via username or email, enforces login lockout, and returns `{ access, refresh, expires_in, user, tenant }`.
- `POST /api/v1/auth/refresh/` — Single-use refresh token rotation stored as SHA-256 hashes inside the tenant DB.
- `POST /api/v1/auth/logout/` — Revokes refresh token and deactivates device Expo push token.
- `GET / PATCH /api/v1/auth/me/` — Current user profile + full RBAC permission flags + tenant branding.
- `POST /api/v1/auth/password-change/` & `POST /api/v1/auth/password-reset/`.
- **Security Guarantee:** `TenantJWTAuthentication` verifies `payload.tenant_slug == request.tenant.slug` and `payload.tenant_id == request.tenant.pk`. A token issued on Company A is rejected (`401`) on Company B.

## Core Modules (`/api/v1/...`)
- **Dashboard:** `GET /dashboard/`
- **Hajis:** `GET, POST /hajis/`, `GET, PATCH, DELETE /hajis/<id>/` (PAN, Aadhaar, and Agent optional; `V2792612` & `VA792612` passport formats supported)
- **Travel Ops:** `/hajis/<id>/visas/`, `/hajis/<id>/tickets/`, `/hajis/<id>/insurance/` (plus `/visas/`, `/tickets/`, `/insurance/` list search)
- **Agents & Packages:** `/agents/`, `/agents/<id>/`, `/packages/`, `/packages/<id>/`
- **Payments & Receipts:** `/payments/`, `/payments/<id>/reverse/`, `/payments/<id>/receipt/pdf/`, `/payments/<id>/receipt/email/` (`Idempotency-Key` header prevents duplicate payments on retries)
- **Documents & OCR:** `/documents/`, `/documents/<id>/download/`, `/documents/<id>/ocr/status/`, `/documents/<id>/ocr/retry/`, `/documents/<id>/ocr/confirm/`
- **Model Agreements:** `/agreements/`, `/agreements/<id>/pdf/`, `/agreements/<id>/replace-pdf/`, `/agreements/<id>/share-email/`
- **Welcome Kit OTP:** `/welcome-kit/`, `/hajis/<id>/welcome-kit/`, `/hajis/<id>/welcome-kit/send-otp/`, `/hajis/<id>/welcome-kit/verify-otp/`, `/hajis/<id>/welcome-kit/exception/`
- **Bulk Import:** `/bulk-imports/`, `/bulk-imports/upload/`, `/bulk-imports/<id>/`, `/bulk-imports/<id>/remap/`, `/bulk-imports/<id>/confirm/`, `/bulk-imports/<id>/errors.csv/`
- **Reports:** `GET /reports/?type=daily|monthly|package|haji|pending|fully_paid|partially_paid|unpaid|reference|agents|welcome_kit|agreements&export=pdf|excel`
- **Notifications & Settings:** `/notifications/push-token/`, `/notifications/`, `/notifications/<id>/read/`, `/notifications/read-all/`, `/notifications/preferences/`, `/settings/`
