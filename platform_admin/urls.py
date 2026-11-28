from django.urls import path
from platform_admin import views

app_name = 'platform_admin'

urlpatterns = [
    path('login/', views.platform_login_view, name='login'),
    path('logout/', views.platform_logout_view, name='logout'),
    path('', views.platform_dashboard_view, name='dashboard'),
    path('companies/', views.company_list_view, name='companies'),
    path('companies/new/', views.company_create_view, name='company_create'),
    path('companies/<int:pk>/', views.company_detail_view, name='company_detail'),
    path('companies/<int:pk>/edit/', views.company_edit_view, name='company_edit'),
    path('companies/<int:pk>/status/', views.company_status_action_view, name='company_status'),
    path('companies/<int:pk>/reset-admin-password/', views.company_reset_admin_password_view, name='company_reset_pw'),
    path('companies/<int:pk>/subscription/', views.company_update_subscription_view, name='company_subscription'),
    path('tenants/', views.tenant_management_view, name='tenants'),
    path('databases/', views.database_management_view, name='databases'),
    path('databases/<int:pk>/migrate/', views.database_migrate_tenant_view, name='database_migrate'),
    path('plans/', views.subscription_plan_list_view, name='plans'),
    path('plans/new/', views.subscription_plan_create_view, name='plan_create'),
    path('plans/<int:pk>/edit/', views.subscription_plan_edit_view, name='plan_edit'),
    path('billing/', views.billing_management_view, name='billing'),
    path('billing/invoice/<int:pk>/paid/', views.mark_invoice_paid_view, name='invoice_paid'),
    path('domains/', views.domain_management_view, name='domains'),
    path('domains/<int:pk>/toggle-verify/', views.domain_toggle_verify_view, name='domain_verify'),
    path('settings/', views.global_settings_view, name='global_settings'),
    path('audit-logs/', views.platform_audit_logs_view, name='audit_logs'),
    path('backups/', views.backup_management_view, name='backups'),
    path('backups/company/<int:company_id>/create/', views.trigger_backup_view, name='backup_create'),
    path('backups/<int:backup_id>/download/', views.download_backup_view, name='backup_download'),
    path('backups/<int:backup_id>/restore/', views.restore_backup_view, name='backup_restore'),
]
