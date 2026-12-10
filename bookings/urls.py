from django.urls import path
from bookings import views

app_name = 'bookings'

urlpatterns = [
    path('haji/<int:haji_id>/add/', views.booking_create_view, name='create'),
    path('<int:pk>/edit/', views.booking_edit_view, name='edit'),
    path('<int:pk>/confirmation-pdf/', views.booking_confirmation_pdf_view, name='confirmation_pdf'),
    path('api/haji/<int:haji_id>/', views.haji_booking_info_json, name='haji_booking_json'),
]
