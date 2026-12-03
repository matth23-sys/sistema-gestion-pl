"""Authenticated personal profile and email-confirmed credential changes."""
import logging
import secrets
from datetime import timedelta
from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import HttpResponse, Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.crypto import salted_hmac, constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_GET
from apps.audit.services import record
from apps.settings_app.email_service import send_company_email
from .models import UserProfile, ProfileChallenge
from .image_uploads import normalized_jpeg

logger = logging.getLogger(__name__)
User = get_user_model()

class ProfileForm(forms.Form):
    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)
    avatar = forms.FileField(required=False, widget=forms.ClearableFileInput(attrs={'accept':'image/jpeg,image/png,image/webp'}))

    def clean_avatar(self):
        upload = self.cleaned_data.get('avatar')
        return normalized_jpeg(upload,max_px=384) if upload else None

class StartForm(forms.Form):
    purpose = forms.ChoiceField(choices=[('password','Change password'),('email','Change email')])
    current_password = forms.CharField(widget=forms.PasswordInput(attrs={'autocomplete':'current-password'}))
    new_email = forms.EmailField(required=False)

    def clean(self):
        data=super().clean()
        if data.get('purpose')=='email' and not data.get('new_email'):
            self.add_error('new_email','Enter the new email address.')
        return data

class ConfirmForm(forms.Form):
    code = forms.RegexField(regex=r'^\d{6}$', max_length=6, widget=forms.TextInput(attrs={'autocomplete':'one-time-code','inputmode':'numeric'}))
    new_email_code = forms.RegexField(regex=r'^\d{6}$', max_length=6, required=False, widget=forms.TextInput(attrs={'inputmode':'numeric'}))
    new_password = forms.CharField(required=False, widget=forms.PasswordInput(attrs={'autocomplete':'new-password'}))
    confirm_password = forms.CharField(required=False, widget=forms.PasswordInput(attrs={'autocomplete':'new-password'}))

def digest(salt, value):
    return salted_hmac('plg-profile-'+salt,value,algorithm='sha256').hexdigest()

def binding(request):
    return digest('session',request.session.session_key or '')

def otp_hash(nonce, code, label):
    return digest('otp-'+label,nonce+':'+code)

def create_code():
    return f'{secrets.randbelow(1_000_000):06d}'

@login_required
@never_cache
@require_http_methods(['GET','POST'])
def profile(request):
    user=request.user
    form=ProfileForm(request.POST if request.method=='POST' else None, request.FILES if request.method=='POST' else None,
                     initial={'first_name':user.first_name,'last_name':user.last_name})
    if request.method=='POST' and form.is_valid():
        with transaction.atomic():
            user.first_name=form.cleaned_data['first_name']
            user.last_name=form.cleaned_data['last_name']
            user.save(update_fields=['first_name','last_name','updated_at'])
            if form.cleaned_data['avatar'] is not None:
                UserProfile.objects.update_or_create(user=user,defaults={'avatar':form.cleaned_data['avatar']})
            record('users.profile_updated',request=request,target=user)
        messages.success(request,'Profile updated.')
        return redirect('my-profile')
    challenge=ProfileChallenge.objects.filter(user=user,consumed=False,expires_at__gt=timezone.now(),session_binding=binding(request)).first()
    return render(request,'accounts/profile.html',{'form':form,'start_form':StartForm(),'confirm_form':ConfirmForm(),'challenge':challenge})

@login_required
@require_GET
@never_cache
def profile_avatar(request):
    value=UserProfile.objects.filter(user=request.user).values_list('avatar',flat=True).first()
    if not value:
        # Static fallback (no user-controlled SVG markup).
        response=HttpResponse('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="32" fill="#102137"/><circle cx="32" cy="23" r="11" fill="#dfc590"/><path d="M12 56c0-23 40-23 40 0" fill="#dfc590"/></svg>',content_type='image/svg+xml')
    else:
        response=HttpResponse(bytes(value),content_type='image/jpeg')
    response['X-Content-Type-Options']='nosniff'
    return response

@login_required
@require_POST
@never_cache
def start_challenge(request):
    form=StartForm(request.POST)
    if not form.is_valid():
        messages.error(request,'Enter your current password and the required details.')
        return redirect('my-profile')
    now=timezone.now()
    # Lock the user even if the challenge row does not yet exist.
    with transaction.atomic():
        user=User.objects.select_for_update().get(pk=request.user.pk)
        if not user.check_password(form.cleaned_data['current_password']):
            record('auth.profile_challenge_denied',request=request,success=False)
            messages.error(request,'Could not verify the current password.')
            return redirect('my-profile')
        if not user.email:
            messages.error(request,'A registered email is required. Contact an administrator.')
            return redirect('my-profile')
        existing=ProfileChallenge.objects.filter(user=user).first()
        if existing and existing.created_at > now-timedelta(seconds=60):
            messages.error(request,'Wait 60 seconds before requesting another code.')
            return redirect('my-profile')
        purpose=form.cleaned_data['purpose']
        new_email=form.cleaned_data['new_email'].strip().lower() if purpose=='email' else ''
        if purpose=='email' and (new_email.casefold()==user.email.casefold() or User.objects.filter(email__iexact=new_email).exclude(pk=user.pk).exists()):
            messages.error(request,'Choose a different, available email address.')
            return redirect('my-profile')
        nonce=secrets.token_hex(32)
        old_code=create_code()
        new_code=create_code() if new_email else ''
        challenge,_=ProfileChallenge.objects.update_or_create(user=user,defaults={
            'purpose':purpose,'nonce':nonce,'session_binding':binding(request),'old_email':user.email,
            'new_email':new_email,'old_code_hash':otp_hash(nonce,old_code,'old'),
            'new_code_hash':otp_hash(nonce,new_code,'new') if new_code else '',
            'password_binding':digest('password',user.password),'created_at':now,'expires_at':now+timedelta(minutes=5),'attempts':0,'consumed':False})
    try:
        if send_company_email('Pro Legacy — Account verification',f'Your security code is {old_code}. It expires in 5 minutes. Do not share it.',[challenge.old_email]) != 1:
            raise RuntimeError('SMTP rejected verification')
        if new_code and send_company_email('Pro Legacy — Verify your new email',f'Your new email verification code is {new_code}. It expires in 5 minutes. Do not share it.',[challenge.new_email]) != 1:
            raise RuntimeError('SMTP rejected verification')
    except Exception as exc:
        ProfileChallenge.objects.filter(pk=challenge.pk,nonce=nonce).update(consumed=True)
        logger.warning('Profile verification mail failed: %s',type(exc).__name__)
        messages.error(request,'Verification email could not be sent. No account details changed.')
    else:
        messages.success(request,'Verification code sent to your registered email. Check the new mailbox as well if changing email.')
    return redirect('my-profile')

@login_required
@require_POST
@never_cache
def confirm_challenge(request):
    form=ConfirmForm(request.POST)
    if not form.is_valid():
        messages.error(request,'Enter the verification code and required fields.')
        return redirect('my-profile')
    data=form.cleaned_data
    changed_password=False
    try:
        with transaction.atomic():
            user=User.objects.select_for_update().get(pk=request.user.pk)
            ch=ProfileChallenge.objects.select_for_update().filter(user=user).first()
            if not ch or ch.consumed or ch.expires_at<=timezone.now() or ch.attempts>=5 or not constant_time_compare(ch.session_binding,binding(request)) or not constant_time_compare(ch.password_binding,digest('password',user.password)) or user.email!=ch.old_email:
                messages.error(request,'Verification expired or unavailable. Request a new code.')
                return redirect('my-profile')
            valid=constant_time_compare(ch.old_code_hash,otp_hash(ch.nonce,data['code'],'old'))
            if ch.purpose=='email':
                valid=constant_time_compare(ch.new_code_hash,otp_hash(ch.nonce,data['new_email_code'],'new')) and valid
            if not valid:
                ch.attempts+=1
                ch.consumed=ch.attempts>=5
                ch.save(update_fields=['attempts','consumed'])
                record('auth.profile_code_denied',request=request,success=False)
                messages.error(request,'Incorrect verification code.')
                return redirect('my-profile')
            if ch.purpose=='password':
                if data['new_password']!=data['confirm_password'] or not data['new_password']:
                    messages.error(request,'New passwords must match.')
                    return redirect('my-profile')
                try:
                    validate_password(data['new_password'],user)
                except ValidationError as exc:
                    for error in exc.messages: messages.error(request,error)
                    return redirect('my-profile')
                if user.check_password(data['new_password']):
                    messages.error(request,'Choose a different password.')
                    return redirect('my-profile')
                user.set_password(data['new_password'])
                user.save(update_fields=['password','updated_at'])
                changed_password=True
            else:
                if User.objects.filter(email__iexact=ch.new_email).exclude(pk=user.pk).exists():
                    messages.error(request,'This email is no longer available.')
                    return redirect('my-profile')
                user.email=ch.new_email
                user.save(update_fields=['email','updated_at'])
            ch.consumed=True
            ch.save(update_fields=['consumed'])
            record('auth.profile_'+ch.purpose+'_changed',request=request,target=user)
    except IntegrityError:
        messages.error(request,'The email could not be updated. Request another verification.')
        return redirect('my-profile')
    if changed_password:
        update_session_auth_hash(request,user)
    else:
        request.session.cycle_key()
    messages.success(request,'Account details verified and updated.')
    return redirect('my-profile')
