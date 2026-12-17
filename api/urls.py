"""Versioned Mobile & Integration REST API routes (/api/v1/...)."""
from django.urls import path
from . import views_auth, views_core, views_finance_docs, views_ops

app_name = 'api'

urlpatterns = [
    # Authentication & Tenant Resolution
    path('auth/tenant-info/', views_auth.tenant_info_api, name='tenant_info'),
    path('auth/login/', views_auth.login_api, name='login'),
    path('auth/refresh/', views_auth.refresh_api, name='refresh'),
    path('auth/logout/', views_auth.logout_api, name='logout'),
    path('auth/me/', views_auth.me_api, name='me'),
    path('auth/password-change/', views_auth.password_change_api, name='password_change'),
    path('auth/password-reset/', views_auth.password_reset_api, name='password_reset'),

    # Dashboard
    path('dashboard/', views_core.dashboard_api, name='dashboard'),

    # Hajis & Operational Travel Records
    path('hajis/', views_core.haji_list_create_api, name='haji_list_create'),
    path('hajis/<int:pk>/', views_core.haji_detail_api, name='haji_detail'),
    path('hajis/<int:haji_id>/visas/', views_core.haji_visas_api, name='haji_visas'),
    path('visas/', views_core.haji_visas_api, name='visa_list'),
    path('visas/<int:pk>/', views_core.visa_detail_api, name='visa_detail'),
    path('hajis/<int:haji_id>/tickets/', views_core.haji_tickets_api, name='haji_tickets'),
    path('tickets/', views_core.haji_tickets_api, name='ticket_list'),
    path('tickets/<int:pk>/', views_core.ticket_detail_api, name='ticket_detail'),
    path('hajis/<int:haji_id>/insurance/', views_core.haji_insurance_api, name='haji_insurance'),
    path('insurance/', views_core.haji_insurance_api, name='insurance_list'),
    path('insurance/<int:pk>/', views_core.insurance_detail_api, name='insurance_detail'),

    # Agents & Packages
    path('agents/', views_core.agent_list_create_api, name='agent_list_create'),
    path('agents/<int:pk>/', views_core.agent_detail_api, name='agent_detail'),
    path('packages/', views_core.package_list_create_api, name='package_list_create'),
    path('packages/<int:pk>/', views_core.package_detail_api, name='package_detail'),

    # Payments & Receipts
    path('payments/', views_finance_docs.payment_list_create_api, name='payment_list_create'),
    path('payments/<int:pk>/', views_finance_docs.payment_detail_api, name='payment_detail'),
    path('payments/<int:pk>/reverse/', views_finance_docs.payment_reverse_api, name='payment_reverse'),
    path('payments/<int:pk>/receipt/pdf/', views_finance_docs.payment_receipt_pdf_api, name='payment_receipt_pdf'),
    path('payments/<int:pk>/receipt/email/', views_finance_docs.payment_receipt_email_api, name='payment_receipt_email'),

    # Documents & OCR Extraction
    path('documents/', views_finance_docs.document_list_create_api, name='document_list_create'),
    path('documents/<int:pk>/', views_finance_docs.document_detail_api, name='document_detail'),
    path('documents/<int:pk>/download/', views_finance_docs.document_download_api, name='document_download'),
    path('documents/<int:pk>/ocr/status/', views_finance_docs.document_ocr_status_api, name='document_ocr_status'),
    path('documents/<int:pk>/ocr/retry/', views_finance_docs.document_ocr_retry_api, name='document_ocr_retry'),
    path('documents/<int:pk>/ocr/confirm/', views_finance_docs.document_ocr_confirm_api, name='document_ocr_confirm'),

    # Model Agreements
    path('agreements/', views_finance_docs.agreement_list_create_api, name='agreement_list_create'),
    path('agreements/<int:pk>/', views_finance_docs.agreement_detail_api, name='agreement_detail'),
    path('agreements/<int:pk>/pdf/', views_finance_docs.agreement_pdf_api, name='agreement_pdf'),
    path('agreements/<int:pk>/replace-pdf/', views_finance_docs.agreement_replace_pdf_api, name='agreement_replace_pdf'),
    path('agreements/<int:pk>/share-email/', views_finance_docs.agreement_share_email_api, name='agreement_share_email'),

    # Welcome Kit Real-Time OTP
    path('welcome-kit/', views_ops.welcome_kit_list_api, name='welcome_kit_list'),
    path('hajis/<int:haji_id>/welcome-kit/', views_ops.haji_welcome_kit_status_api, name='haji_welcome_kit_status'),
    path('hajis/<int:haji_id>/welcome-kit/send-otp/', views_ops.welcome_kit_send_otp_api, name='welcome_kit_send_otp'),
    path('hajis/<int:haji_id>/welcome-kit/verify-otp/', views_ops.welcome_kit_verify_otp_api, name='welcome_kit_verify_otp'),
    path('hajis/<int:haji_id>/welcome-kit/exception/', views_ops.welcome_kit_exception_api, name='welcome_kit_exception'),

    # Bulk Excel / CSV Import
    path('bulk-imports/', views_ops.bulk_import_list_api, name='bulk_import_list'),
    path('bulk-imports/upload/', views_ops.bulk_import_upload_api, name='bulk_import_upload'),
    path('bulk-imports/<int:pk>/', views_ops.bulk_import_detail_api, name='bulk_import_detail'),
    path('bulk-imports/<int:pk>/remap/', views_ops.bulk_import_remap_api, name='bulk_import_remap'),
    path('bulk-imports/<int:pk>/confirm/', views_ops.bulk_import_confirm_api, name='bulk_import_confirm'),
    path('bulk-imports/<int:pk>/errors.csv/', views_ops.bulk_import_errors_csv_api, name='bulk_import_errors_csv'),

    # Reports
    path('reports/', views_ops.reports_api, name='reports'),

    # Notifications & Settings
    path('notifications/push-token/', views_ops.register_push_token_api, name='push_token'),
    path('notifications/', views_ops.notification_list_api, name='notification_list'),
    path('notifications/<int:pk>/read/', views_ops.notification_mark_read_api, name='notification_read'),
    path('notifications/read-all/', views_ops.notification_mark_read_api, name='notification_read_all'),
    path('notifications/preferences/', views_ops.notification_preferences_api, name='notification_preferences'),
    path('settings/', views_ops.company_settings_api, name='company_settings'),
]
