from django.urls import path
from documents import views

app_name = 'documents'

urlpatterns = [
    path('photo/<int:haji_id>/', views.serve_haji_photo_view, name='haji_photo'),
    path('file/<int:doc_id>/', views.serve_document_view, name='serve_document'),
    path('upload/<int:haji_id>/', views.upload_document_view, name='upload_document'),
    path('delete/<int:doc_id>/', views.delete_document_view, name='delete_document'),
    path('ocr/center/', views.ocr_center_view, name='ocr_center'),
    path('ocr/history/', views.ocr_history_view, name='ocr_history'),
    path('ocr/upload/', views.ocr_upload_view, name='ocr_upload'),
    path('ocr/<int:doc_id>/review/', views.ocr_review_view, name='ocr_review'),
    path('ocr/<int:doc_id>/status/', views.ocr_status_view, name='ocr_status'),
    path('ocr/<int:doc_id>/retry/', views.ocr_retry_view, name='ocr_retry'),
    path('ocr/<int:doc_id>/verify/', views.ocr_verify_view, name='ocr_verify'),
]
