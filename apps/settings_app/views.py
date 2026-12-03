import os
from django.conf import settings
from django.contrib import messages
from django.core.mail import EmailMessage, get_connection
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from apps.accounts.access import requires_permission, allowed
from apps.audit.services import record
from .models import CompanyProfile, StateProfile, PaymentConfiguration, SMTPConfiguration
from .forms import CompanyProfileForm, StateProfileForm, PaymentConfigurationForm, SMTPConfigurationForm, SMTPTestForm
from .email_service import send_company_email
from django.core.exceptions import ImproperlyConfigured


def singleton(model):
    obj = model.objects.order_by('pk').first()
    return obj or model()


@requires_permission('settings.view')
def settings_home(request):
    return render(request, 'settings_app/home.html', {
        'company': singleton(CompanyProfile),
        'states': StateProfile.objects.order_by('state'),
        'payment': singleton(PaymentConfiguration),
        'smtp': singleton(SMTPConfiguration),
        'stripe_key_present': bool(singleton(PaymentConfiguration).encrypted_api_key),
        'stripe_webhook_present': bool(singleton(PaymentConfiguration).encrypted_webhook_secret),
        'smtp_password_present': bool(singleton(SMTPConfiguration).encrypted_password),
        'smtp_test_form': SMTPTestForm(initial={'destination_email': request.user.email}),
    })


@requires_permission('settings.edit')
def edit_settings(request, section, state=None):
    form_map = {
        'company': (CompanyProfile, CompanyProfileForm),
        'stripe': (PaymentConfiguration, PaymentConfigurationForm),
        'smtp': (SMTPConfiguration, SMTPConfigurationForm),
    }
    if section == 'stripe' and not allowed(request.user, 'settings.manage_stripe'):
        raise PermissionDenied('Stripe configuration requires a separate permission.')
    if section == 'state':
        if state not in ('NY', 'NJ', 'CT'):
            raise Http404()
        obj = StateProfile.objects.filter(state=state).first() or StateProfile(state=state)
        form_class = StateProfileForm
    elif section in form_map:
        model, form_class = form_map[section]
        obj = singleton(model)
    else:
        raise Http404()
    form = form_class(request.POST or None, request.FILES or None, instance=obj)
    if section == 'state':
        form.fields['state'].disabled = True
    if request.method == 'POST' and form.is_valid():
        try:
            saved = form.save()
        except ImproperlyConfigured as exc:
            form.add_error(None, str(exc))
            saved = None
        if saved is not None:
            record('settings.update', request=request, target=saved, summary=f'Updated {section} configuration')
            messages.success(request, 'Settings saved.')
            return redirect('settings-home')
    template = 'settings_app/provider_form.html' if section in ('smtp', 'stripe') else 'admin_core/form.html'
    return render(request, template, {'form': form, 'heading': f'Edit {section.upper() if section == "smtp" else section.title()} Settings', 'return_url': 'settings-home', 'section': section, 'has_password': bool(getattr(obj, 'encrypted_password', '')), 'has_api_key': bool(getattr(obj, 'encrypted_api_key', '')), 'has_webhook': bool(getattr(obj, 'encrypted_webhook_secret', ''))})


@require_POST
@requires_permission('settings.edit')
def smtp_test(request):
    form = SMTPTestForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'Enter a valid destination email.')
        return redirect('settings-home')
    try:
        send_company_email('Pro Legacy SMTP test',
            'This is a test email from Pro Legacy Corp Management System.',
            [form.cleaned_data['destination_email']])
    except Exception:
        record('settings.smtp_test', request=request, success=False,
               summary='SMTP test failed')
        messages.error(request, 'SMTP test failed. Check configuration and restricted server logs.')
    else:
        record('settings.smtp_test', request=request,
               summary='SMTP test succeeded')
        messages.success(request, 'Test email submitted successfully.')
    return redirect('settings-home')


@requires_permission('settings.view')
def private_settings_file(request, kind, pk):
    if kind == 'company-logo':
        file_field = get_object_or_404(CompanyProfile, pk=pk).logo
    elif kind == 'company-signature':
        file_field = get_object_or_404(CompanyProfile, pk=pk).signature
    elif kind == 'state-license':
        file_field = get_object_or_404(StateProfile, pk=pk).license_document
    else:
        raise Http404()
    if not file_field:
        raise Http404()
    try:
        # FileResponse closes the underlying handle after streaming.
        return FileResponse(file_field.open('rb'), as_attachment=True)
    except (FileNotFoundError, OSError, ValueError):
        raise Http404()
