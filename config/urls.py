from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path, include
from config.views import dashboard, health_check, company_brand_logo, appointments
from apps.reviews.views import review_requests
from apps.accounts.forms import CorporateLoginForm
from apps.accounts import profile_views

def admin_access(request):
    return bool(request.user.is_authenticated and request.user.is_active and request.user.is_superuser)


admin.site.has_permission = admin_access

urlpatterns = [
    path('', dashboard, name='dashboard'),
    path('brand/logo/', company_brand_logo, name='company-brand-logo'),
    path('profile/', profile_views.profile, name='my-profile'),
    path('reviews/', review_requests, name='review-requests'),
    path('appointments/', appointments, name='appointments'),
    path('profile/avatar/', profile_views.profile_avatar, name='profile-avatar'),
    path('profile/verify/start/', profile_views.start_challenge, name='profile-start'),
    path('profile/verify/confirm/', profile_views.confirm_challenge, name='profile-confirm'),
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
