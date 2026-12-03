from django.urls import path
from . import views

app_name = 'bulk_imports'

urlpatterns = [
    path('', views.import_upload_view, name='upload'),
    path('template/xlsx/', views.download_sample_xlsx_view, name='template_xlsx'),
    path('template/csv/', views.download_sample_csv_view, name='template_csv'),
    path('<int:batch_id>/preview/', views.import_preview_view, name='preview'),
    path('<int:batch_id>/status/', views.import_status_api_view, name='status_api'),
    path('<int:batch_id>/error-report/', views.download_error_report_view, name='error_report'),
    path('history/', views.import_history_view, name='history'),
    path('history/<int:batch_id>/', views.import_batch_detail_view, name='detail'),
]
