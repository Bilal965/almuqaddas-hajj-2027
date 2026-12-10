from django.urls import path
from payments import views

app_name = 'payments'

urlpatterns = [
    path('', views.payment_register_view, name='register'),
    path('print/', views.payment_register_print_view, name='register_print'),
    path('add/', views.payment_add_view, name='add'),
    path('<int:pk>/edit/', views.payment_edit_view, name='edit'),
    path('<int:pk>/reverse/', views.payment_reverse_view, name='reverse'),
    path('<int:pk>/receipt/', views.payment_receipt_view, name='receipt'),
    path('<int:pk>/receipt/pdf/', views.payment_receipt_pdf_view, name='receipt_pdf'),
    path('<int:pk>/receipt/preview/', views.payment_receipt_preview_view, name='receipt_preview'),
    path('<int:pk>/receipt/share-email/', views.payment_receipt_email_view, name='receipt_email'),
    path('<int:pk>/receipt/file/', views.payment_receipt_file_view, name='receipt_file'),
    path('<int:pk>/receipt/upload/', views.payment_receipt_upload_view, name='receipt_upload'),
]
