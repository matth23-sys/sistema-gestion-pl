import logging
import uuid
from django.contrib import messages
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from apps.accounts.access import requires_permission, allowed
from apps.settings_app.models import CompanyProfile
from apps.settings_app.email_service import send_company_email
from .forms import ReviewRequestForm
from .models import ReviewRequest
logger=logging.getLogger(__name__)

@requires_permission('reviews.view')
@require_http_methods(['GET','POST'])
def review_requests(request):
    can_send=allowed(request.user,'reviews.send') and allowed(request.user,'clients.view')
    if request.method=='POST' and not can_send: raise PermissionDenied()
    if can_send:
        token=signing.dumps({'user':request.user.pk,'key':str(uuid.uuid4())},salt='plg-review-request')
        form=ReviewRequestForm(request.POST if request.method=='POST' else None,request.FILES if request.method=='POST' else None,initial={'token':token})
        if request.method=='POST' and form.is_valid():
            data=form.cleaned_data
            try:
                signed=signing.loads(data['token'],salt='plg-review-request',max_age=1800)
                key=uuid.UUID(signed['key'])
                if signed['user']!=request.user.pk: raise ValueError()
                validate_email(data['client'].email)
            except (signing.BadSignature,ValueError,KeyError,TypeError,ValidationError):
                form.add_error(None,'Invalid or expired request. Refresh the page and verify the customer email.')
            else:
                row,created=ReviewRequest.objects.get_or_create(request_key=key,defaults={'client':data['client'],'sender':request.user,'recipient':data['client'].email,'subject':data['subject'],'photo_count':len(data['photos'])})
                if not created:
                    messages.warning(request,'This request was already submitted. Check its status before sending again.')
                    return redirect('review-requests')
                company=CompanyProfile.objects.order_by('pk').first()
                logo_cid='plg-review-logo@prolegacycorp.local' if company and company.logo else ''
                context={'company':company,'client':row.client,'message':data['message'],'review_url':data['review_url'],'logo_cid':logo_cid}
                html=render_to_string('reviews/email.html',context)
                plain=f"Hi {row.client.display_name},\n\n{data['message']}\n\nShare your honest feedback: {data['review_url']}\n\nPro Legacy Corp"
                attachments=[(f'project-photo-{i+1}.jpg',photo,'image/jpeg') for i,photo in enumerate(data['photos'])]
                try:
                    if send_company_email(row.subject,plain,[row.recipient],html_body=html,inline_logo_cid=logo_cid,attachments=attachments)!=1:
                        raise RuntimeError('SMTP did not accept message')
                except Exception as exc:
                    ReviewRequest.objects.filter(pk=row.pk).update(status='failed')
                    logger.warning('Review request delivery failed: %s',type(exc).__name__)
                    messages.error(request,'Email could not be sent. Check SMTP before retrying.')
                else:
                    ReviewRequest.objects.filter(pk=row.pk).update(status='sent',sent_at=timezone.now())
                    messages.success(request,'Review request accepted by the email server.')
                return redirect('review-requests')
    else: form=None
    page=Paginator(ReviewRequest.objects.select_related('client','sender'),25).get_page(request.GET.get('page'))
    return render(request,'reviews/index.html',{'form':form,'page':page})
