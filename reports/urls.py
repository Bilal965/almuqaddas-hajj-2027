from django.urls import path
from reports import views

app_name = 'reports'

urlpatterns = [
    path('', views.reports_hub_view, name='hub'),
    path('payment-register/excel/', views.export_payment_register_excel, name='payment_register_excel'),
    path('payment-register/pdf/', views.export_payment_register_pdf, name='payment_register_pdf'),
]
