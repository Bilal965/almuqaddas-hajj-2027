from django.urls import path
from documents import views

app_name = 'documents'

urlpatterns = [
    path('photo/<int:haji_id>/', views.serve_haji_photo_view, name='haji_photo'),
    path('file/<int:doc_id>/', views.serve_document_view, name='serve_document'),
    path('upload/<int:haji_id>/', views.upload_document_view, name='upload_document'),
    path('delete/<int:doc_id>/', views.delete_document_view, name='delete_document'),
]
