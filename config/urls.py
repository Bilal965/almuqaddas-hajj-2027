"""Root URL configuration for Al-Muqaddas Tours & Travels CRM."""
from django.contrib import admin
from django.urls import include, path
from hajis.views import dashboard_view

urlpatterns = [
    path('django-admin/', admin.site.urls),
    path('', dashboard_view, name='dashboard'),
    path('accounts/', include('accounts.urls')),
    path('hajis/', include('hajis.urls')),
    path('packages/', include('packages.urls')),
    path('bookings/', include('bookings.urls')),
    path('payments/', include('payments.urls')),
    path('documents/', include('documents.urls')),
    path('reports/', include('reports.urls')),
    path('audit/', include('audit.urls')),
]
