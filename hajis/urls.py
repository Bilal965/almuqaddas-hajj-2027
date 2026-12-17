from django.urls import path
from hajis import views

app_name = 'hajis'

urlpatterns = [
    path('', views.haji_list_view, name='list'),
    path('search-ajax/', views.haji_search_ajax, name='search_ajax'),
    path('api/validate-unique/', views.haji_validate_unique_ajax, name='validate_unique_ajax'),
    path('draft/save/', views.haji_save_draft_ajax, name='save_draft_ajax'),
    path('export/excel/', views.haji_export_excel_view, name='export_excel'),
    path('export/pdf/', views.haji_export_pdf_view, name='export_pdf'),
    path('new/', views.haji_create_view, name='create'),
    path('<int:pk>/', views.haji_detail_view, name='detail'),
    path('<int:pk>/edit/', views.haji_edit_view, name='edit'),
    path('<int:pk>/travel-update/', views.haji_travel_update_view, name='travel_update'),
    path('<int:pk>/checklist-update/', views.haji_checklist_update_view, name='checklist_update'),
    path('welcome-kit/reports/', views.welcome_kit_reports_view, name='welcome_kit_reports'),
    path('<int:pk>/welcome-kit/send-otp/', views.welcome_kit_send_otp_view, name='welcome_kit_send_otp'),
    path('<int:pk>/welcome-kit/verify-otp/', views.welcome_kit_verify_otp_view, name='welcome_kit_verify_otp'),
    path('<int:pk>/welcome-kit/exception/', views.welcome_kit_exception_view, name='welcome_kit_exception'),
    path('<int:pk>/print/', views.haji_print_view, name='print'),
    path('<int:pk>/pdf/', views.haji_profile_pdf_view, name='profile_pdf'),
    path('<int:pk>/registration-pdf/', views.haji_registration_pdf_view, name='registration_pdf'),
    path('<int:pk>/statement-pdf/', views.haji_statement_pdf_view, name='statement_pdf'),
    path('<int:pk>/outstanding-pdf/', views.haji_outstanding_pdf_view, name='outstanding_pdf'),
    path('<int:pk>/pdf-preview/<str:doc_kind>/', views.haji_pdf_preview_view, name='pdf_preview'),
    path('<int:pk>/delete/', views.haji_soft_delete_view, name='delete'),
]
