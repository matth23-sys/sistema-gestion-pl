from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path, include
from config.views import dashboard, health_check, company_brand_logo
from apps.accounts.forms import CorporateLoginForm

def admin_access(request):
    return bool(request.user.is_authenticated and request.user.is_active and request.user.is_superuser)


admin.site.has_permission = admin_access

urlpatterns = [
    path('', dashboard, name='dashboard'),
    path('brand/logo/', company_brand_logo, name='company-brand-logo'),
    path('login/', auth_views.LoginView.as_view(template_name='accounts/login.html', authentication_form=CorporateLoginForm, redirect_authenticated_user=True), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('manage/', include('apps.accounts.urls')),
    path('clients/', include('apps.clients.urls')),
    path('estimates/', include('apps.estimates.urls')),
    path('contracts/', include('apps.contracts.urls')),
    path('billing/', include('apps.billing.urls')),
    path('invoices/', include('apps.invoices.urls')),
    path('documents/', include('apps.documents.urls')),
    path('manage/settings/', include('apps.settings_app.urls')),
    path('manage/activity/', include('apps.audit.urls')),
    path('health/', health_check, name='health-check'),
    path('admin/', admin.site.urls),
]
handler403 = 'config.errors.permission_denied'
handler404 = 'config.errors.not_found'
handler500 = 'config.errors.server_error'
