from django.urls import path
from . import views

app_name = 'agreements'

urlpatterns = [
    path('', views.agreement_list_view, name='list'),
    path('upload/', views.agreement_upload_view, name='upload'),
    path('email-history/', views.agreement_email_history_view, name='email_history'),
    path('reports/', views.agreement_reports_view, name='reports'),
    path('<int:pk>/', views.agreement_detail_view, name='detail'),
    path('<int:pk>/preview/', views.agreement_preview_view, name='preview'),
    path('<int:pk>/file/', views.agreement_file_view, name='file'),
    path('<int:pk>/summary-pdf/', views.agreement_summary_pdf_view, name='summary_pdf'),
    path('<int:pk>/extract-ocr/', views.agreement_extract_ocr_view, name='extract_ocr'),
    path('<int:pk>/edit/', views.agreement_edit_view, name='edit'),
    path('<int:pk>/replace-pdf/', views.agreement_replace_pdf_view, name='replace_pdf'),
    path('<int:pk>/share-email/', views.agreement_share_email_view, name='share_email'),
    path('<int:pk>/delete/', views.agreement_delete_view, name='delete'),
]
