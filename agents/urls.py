from django.urls import path
from agents import views

app_name = 'agents'

urlpatterns = [
    path('', views.agent_list_view, name='list'),
    path('add/', views.agent_create_view, name='create'),
    path('reports/', views.agent_reports_view, name='reports'),
    path('<int:pk>/', views.agent_detail_view, name='detail'),
    path('<int:pk>/edit/', views.agent_edit_view, name='edit'),
    path('<int:pk>/toggle/', views.agent_toggle_status_view, name='toggle'),
    path('api/<int:pk>/', views.agent_info_json, name='info_json'),
]
