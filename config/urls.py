"""Root URL configuration routing Platform Super Admin (/platform/) and Tenant Portals."""
from django.contrib import admin
from django.urls import include, path
from hajis.views import dashboard_view

urlpatterns = [
    path('django-admin/', admin.site.urls),
    path('platform/', include('platform_admin.urls')),
    # Mobile & Integration Versioned REST API
    path('api/v1/', include('api.urls')),
    # Tenant Portal Routes
    path('', dashboard_view, name='dashboard'),
    path('accounts/', include('accounts.urls')),
    path('agents/', include('agents.urls')),
    path('hajis/import/', include('bulk_imports.urls')),
    path('hajis/', include('hajis.urls')),
    path('packages/', include('packages.urls')),
    path('bookings/', include('bookings.urls')),
    path('payments/', include('payments.urls')),
    path('documents/', include('documents.urls')),
    path('agreements/', include('agreements.urls')),
    path('reports/', include('reports.urls')),
    path('audit/', include('audit.urls')),
]
