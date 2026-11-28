from django.urls import path
from packages import views

app_name = 'packages'

urlpatterns = [
    path('', views.package_list_view, name='list'),
    path('add/', views.package_create_view, name='create'),
    path('<int:pk>/edit/', views.package_edit_view, name='edit'),
    path('<int:pk>/toggle/', views.package_toggle_status_view, name='toggle'),
    path('api/<int:pk>/', views.package_detail_json, name='detail_json'),
]
