import uuid
from decimal import Decimal
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.core.paginator import Paginator
from django.db.models import Q
from django.views.decorators.http import require_POST
from django.utils import timezone
from django.core.files.uploadedfile import UploadedFile
from django.core.files.base import ContentFile
from apps.accounts.access import requires_permission, allowed
from apps.audit.services import record
from apps.clients.models import Property
from apps.documents.models import EstimateDocument
from apps.settings_app.email_service import send_company_email
from apps.settings_app.models import CompanyProfile
from .models import Estimate, EstimateDelivery
from .forms import EstimateForm, EstimateLineFormSet
from .services import snapshot_pdf

@requires_permission('estimates.view')
def estimate_list(request):
    estimates=Estimate.objects.select_related('client','property')
    q=request.GET.get('q','').strip()
    if q:estimates=estimates.filter(Q(number__icontains=q)|Q(client__first_name__icontains=q)|Q(client__last_name__icontains=q)|Q(client__company_name__icontains=q))
    status=request.GET.get('status','')
    if status in dict(Estimate.STATUSES):estimates=estimates.filter(status=status)
    return render(request,'estimates/list.html',{'page':Paginator(estimates,20).get_page(request.GET.get('page')),'q':q,'status':status,'statuses':Estimate.STATUSES,'can_create':allowed(request.user,'estimates.create')})

@requires_permission('estimates.view')
def estimate_detail(request,pk):
    estimate=get_object_or_404(Estimate.objects.select_related('client','property'),pk=pk)
    return render(request,'estimates/detail.html',{'estimate':estimate,'items':estimate.lines.filter(kind='item'),'materials':estimate.lines.filter(kind='material'),'documents':estimate.documents.all(),'deliveries':estimate.deliveries.all()[:12],'can_edit':allowed(request.user,'estimates.edit'),'can_send':allowed(request.user,'estimates.send'),'can_download':allowed(request.user,'estimates.download'),'can_create_contract':allowed(request.user,'contracts.create')})

def estimate_edit(request,pk=None):
    code='estimates.edit' if pk else 'estimates.create'
    @requires_permission(code)
    def handle(request):
        estimate=get_object_or_404(Estimate,pk=pk) if pk else Estimate()
        if pk and estimate.status != 'draft':
            messages.error(request,'Only draft estimates may be edited. Create a revision workflow before modifying sent or accepted documents.')
            return redirect('estimate-detail',pk=pk)
        form=EstimateForm(request.POST or None,instance=estimate)
        lines=EstimateLineFormSet(request.POST or None,instance=estimate,prefix='lines')
        if request.method=='POST' and form.is_valid() and lines.is_valid():
            populated=[f for f in lines.forms if f.cleaned_data and not f.cleaned_data.get('DELETE') and f.cleaned_data.get('description')]
            if not populated:
                lines.non_form_errors # ensure template can render formset
                messages.error(request,'Add at least one item or material.')
            else:
                with transaction.atomic():
                    obj=form.save(commit=False)
                    if not obj.pk:
                        from .sequences import next_estimate_number
                        obj.number=next_estimate_number()
                        obj.created_by=request.user
                    obj.card_surcharge_percent = Decimal('3.00') if obj.payment_method == 'card' and obj.property.state != 'CT' else Decimal('0.00')
                    obj.save()
                    lines.instance=obj
                    lines.save()
                    record('estimates.updated' if pk else 'estimates.created',request=request,target=obj,summary=obj.number)
                messages.success(request,'Estimate saved.')
                return redirect('estimate-detail',pk=obj.pk)
        return render(request,'estimates/form.html',{'form':form,'lines':lines,'estimate':estimate if pk else None})
    return handle(request)

@requires_permission('estimates.create')
def client_properties(request):
    try: client_id=int(request.GET.get('client','0'))
    except ValueError:client_id=0
    return JsonResponse({'properties':[{'id':p.pk,'name':str(p),'state':p.state} for p in Property.objects.filter(client_id=client_id).order_by('pk')[:200]]})

@requires_permission('estimates.download')
def estimate_pdf(request,pk):
    estimate=get_object_or_404(Estimate,pk=pk)
    doc=snapshot_pdf(estimate,request.user)
    record('estimates.pdf_generated',request=request,target=estimate,summary=doc.original_name)
    from django.http import FileResponse
    return FileResponse(doc.file.open('rb'),as_attachment=True,filename=doc.original_name,content_type='application/pdf')

@require_POST
@requires_permission('estimates.send')
def estimate_send(request,pk):
    estimate=get_object_or_404(Estimate.objects.select_related('client'),pk=pk)
    recipient=estimate.client.email
    if not recipient:
        messages.error(request,'Add a client email address before sending.')
        return redirect('estimate-detail',pk=pk)
    if estimate.valid_until < timezone.localdate():
        messages.error(request,'This estimate has expired. Update its expiration while in draft.')
        return redirect('estimate-detail',pk=pk)
    if estimate.status not in ('draft','sent'):
        messages.error(request,'Only draft or previously sent estimates can be emailed.')
        return redirect('estimate-detail',pk=pk)
    if not estimate.lines.exists():
        messages.error(request,'An estimate needs items or materials before sending.')
        return redirect('estimate-detail',pk=pk)
    subject=f'Estimate {estimate.number} - Pro Legacy Corp'
    company=CompanyProfile.objects.first()
    company_name=company.name if company else 'Pro Legacy Corp'
    subject=f'Estimate {estimate.number} - {company_name}'
    delivery=None
    try:
        doc=snapshot_pdf(estimate,request.user)
        from django.core.mail import EmailMultiAlternatives, get_connection
        from django.template.loader import render_to_string
        from urllib.parse import urlparse
        from apps.settings_app.models import SMTPConfiguration
        from apps.settings_app.secrets import decrypt_secret
        from email.utils import formataddr
        smtp=SMTPConfiguration.objects.first()
        if not smtp or not smtp.is_enabled or not smtp.host or not smtp.from_email:
            raise RuntimeError('Company SMTP is not configured or enabled.')
        connection=get_connection(backend='django.core.mail.backends.smtp.EmailBackend',host=smtp.host,port=smtp.port,username=smtp.username,password=decrypt_secret(smtp.encrypted_password),use_tls=smtp.use_tls,use_ssl=smtp.use_ssl,timeout=20)
        sender=formataddr((smtp.from_name,smtp.from_email)) if smtp.from_name else smtp.from_email
        body = f'Hello {estimate.client.display_name},\n\nThank you for considering {company_name}. Attached is your estimate {estimate.number} for review.\nTotal: ${estimate.total:,.2f}\nPlease reply with any questions.'
        email = EmailMultiAlternatives(subject, body, sender, [recipient], connection=connection)
        domain = (company.website or '').strip() if company else ''
        website_url = ''
        if domain:
            candidate = domain if domain.startswith(('https://', 'http://')) else 'https://' + domain
            parsed = urlparse(candidate)
            if parsed.scheme in ('http', 'https') and parsed.hostname and not any(ch.isspace() for ch in candidate):
                website_url = candidate
        from .review_service import create_review_link
        from django.urls import reverse
        from django.core.mail import EmailMultiAlternatives
        from email.mime.image import MIMEImage
        from apps.estimates.review_service import token_digest
        review_record, review_token = create_review_link(estimate, doc, recipient)
        from django.conf import settings as django_settings
        import os
        public_base = os.environ.get('PLG_PUBLIC_BASE_URL', '').strip().rstrip('/')
        if public_base:
            from urllib.parse import urlparse as parse_public_url
            parsed_public = parse_public_url(public_base)
            if parsed_public.scheme not in ('https', 'http') or not parsed_public.netloc or parsed_public.username or parsed_public.password or parsed_public.path:
                raise ValueError('PLG_PUBLIC_BASE_URL must be an absolute origin (e.g. https://crm.example.com).')
            if not django_settings.DEBUG and parsed_public.scheme != 'https':
                raise ValueError('Production customer review links must use HTTPS.')
            review_url = public_base + reverse('estimate-public-review', args=[review_token])
        else:
            review_url = request.build_absolute_uri(reverse('estimate-public-review', args=[review_token]))
            if not django_settings.DEBUG and not request.is_secure():
                raise ValueError('Configure PLG_PUBLIC_BASE_URL with HTTPS before emailing customers.')
        logo_cid = None
        logo_message = None
        if company and company.logo:
            try:
                with company.logo.open('rb') as stream:
                    logo_bytes = stream.read(2 * 1024 * 1024 + 1)
                if len(logo_bytes) <= 2 * 1024 * 1024:
                    from PIL import Image
                    from io import BytesIO
                    out = BytesIO()
                    with Image.open(BytesIO(logo_bytes)) as image:
                        image.thumbnail((300, 180))
                        image.convert('RGB').save(out, 'PNG')
                    logo_message = MIMEImage(out.getvalue(), _subtype='png')
                    logo_cid = 'plg-logo'
                    logo_message.add_header('Content-ID', f'<{logo_cid}>')
                    logo_message.add_header('Content-Disposition', 'inline', filename='logo.png')
            except Exception:
                logo_cid = None
        html_body = render_to_string('emails/estimate_sent.html', {'company_name': company_name,
            'client_name': estimate.client.display_name, 'number': estimate.number,
            'total': estimate.total, 'valid_until': estimate.valid_until,
            'website_url': website_url, 'phone': company.phone if company else '',
            'review_url': review_url, 'logo_cid': logo_cid})
        if logo_message:
            email.mixed_subtype = 'related'
            email.attach(logo_message)
        email.attach_alternative(html_body, 'text/html')
        with doc.file.open('rb') as stream:email.attach(doc.original_name,stream.read(),'application/pdf')
        if email.send(fail_silently=False)!=1:raise RuntimeError('SMTP did not confirm message acceptance.')
    except Exception as exc:
        if 'review_record' in locals():
            review_record.delete()
        delivery=EstimateDelivery.objects.create(estimate=estimate,recipient=recipient,subject=subject,status='failed',error=str(exc)[:2000],sent_by=request.user)
        record('estimates.send_failed',request=request,target=estimate,summary=str(exc)[:250],success=False)
        messages.error(request,'Could not send estimate. Check SMTP configuration and delivery history.')
    else:
        with transaction.atomic():
            delivery=EstimateDelivery.objects.create(estimate=estimate,recipient=recipient,subject=subject,status='sent',sent_by=request.user)
            Estimate.objects.filter(pk=estimate.pk).update(status='sent')
            EstimateReviewLink.objects.filter(estimate=estimate, is_active=True).exclude(pk=review_record.pk).update(is_active=False)
            review_record.is_active = True
            review_record.save(update_fields=['is_active'])
            record('estimates.sent',request=request,target=estimate,summary=recipient)
        messages.success(request,'Estimate accepted by SMTP server. Final mailbox delivery is not guaranteed.')
    return redirect('estimate-detail',pk=pk)

@require_POST
@requires_permission('estimates.edit')
def estimate_file_upload(request, pk):
    """Only accept actual raster photographs; normalize to compressed JPEG."""
    from io import BytesIO
    from PIL import Image, ImageOps, UnidentifiedImageError
    from django.core.files.base import ContentFile

    estimate = get_object_or_404(Estimate, pk=pk)
    if estimate.status != 'draft':
        raise PermissionDenied('Photographs can be changed only while the estimate is a draft.')

    uploads = request.FILES.getlist('file')
    if not uploads or len(uploads) > 12:
        messages.error(request, 'Choose between 1 and 12 photos.')
        return redirect('estimate-detail', pk=pk)
    if any(file.size > 10 * 1024 * 1024 for file in uploads):
        messages.error(request, 'Each photo must be 10 MB or smaller.')
        return redirect('estimate-detail', pk=pk)

    processed = []
    for file in uploads:
        try:
            with Image.open(file) as raw:
                if raw.format not in ('JPEG', 'PNG', 'WEBP', 'GIF', 'BMP', 'TIFF'):
                    raise ValueError('Unsupported photo format')
                if raw.width * raw.height > 40_000_000:
                    raise ValueError('Photo dimensions too large')
                image = ImageOps.exif_transpose(raw)
                if getattr(image, 'is_animated', False):
                    image.seek(0)
                image = image.convert('RGB')
                image.thumbnail((2200, 2200))
                output = BytesIO()
                image.save(output, 'JPEG', quality=83, optimize=True)
                processed.append((file.name[:255], output.getvalue()))
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
            messages.error(request, 'One or more files are not supported photos. Use JPG, PNG, WEBP, GIF, BMP or TIFF.')
            return redirect('estimate-detail', pk=pk)

    created = []
    try:
        with transaction.atomic():
            for original, data in processed:
                name = f'work-photo-{uuid.uuid4().hex}.jpg'
                doc = EstimateDocument(estimate=estimate, kind='photo', original_name=original, uploaded_by=request.user)
                doc.file.save(name, ContentFile(data), save=False)
                doc.save()
                created.append(doc)
            record('estimates.photos_uploaded', request=request, target=estimate, summary=f'{len(created)} work photos')
    except Exception:
        for doc in created:
            if doc.file:
                doc.file.delete(save=False)
        raise
    messages.success(request, f'{len(created)} photo(s) uploaded successfully.')
    return redirect('estimate-detail', pk=pk)


# Public customer review: read-only access to the exact immutable emailed PDF.
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.http import FileResponse, Http404
from .review_service import customer_link, notify_company
from .models import EstimateReviewLink


def _review_link(token):
    link = customer_link(token)
    if not link.is_active or not link.pdf_document.file:
        raise Http404
    return link


@xframe_options_sameorigin
def public_estimate_pdf(request, token):
    link = _review_link(token)
    # The exact PDF emailed to this customer; never generate a new version here.
    response = FileResponse(link.pdf_document.file.open('rb'), content_type='application/pdf',
        headers={'Content-Disposition': 'inline; filename="estimate.pdf"',
                 'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})
    response['Referrer-Policy'] = 'no-referrer'
    return response


@xframe_options_sameorigin
def public_estimate_review(request, token):
    from django.core.cache import cache
    link = _review_link(token)
    locked_out = timezone.now() > link.expires_at and not link.decision
    if request.method == 'POST':
        # Protect the public endpoint against excessive submissions per token.
        throttle_key = 'plg_review_post_' + link.token_digest
        attempts = cache.get(throttle_key, 0)
        if attempts >= 12:
            return HttpResponse('Too many attempts. Contact the company.', status=429)
        cache.set(throttle_key, attempts + 1, timeout=3600)
        if locked_out or link.decision:
            return HttpResponse('This review link is no longer accepting responses.', status=409)
        action = request.POST.get('action')
        if action not in ('approve', 'changes'):
            return HttpResponse('Invalid action.', status=400)
        text = (request.POST.get('change_request') or '').strip()
        if action == 'changes' and (len(text) < 5 or len(text) > 3000):
            return render(request, 'estimates/public_review.html', {'review': link, 'token': token, 'error': 'Please describe your requested changes (5 to 3000 characters).'}, status=400)
        with transaction.atomic():
            item = EstimateReviewLink.objects.select_for_update().select_related('estimate').get(pk=link.pk)
            estimate = Estimate.objects.select_for_update().get(pk=item.estimate_id)
            if item.decision or not item.is_active or timezone.now() > item.expires_at or estimate.status not in ('sent','changes_requested'):
                return HttpResponse('This estimate cannot be reviewed now.', status=409)
            item.decision = 'approved' if action == 'approve' else 'changes'
            item.change_request = text if action == 'changes' else ''
            item.responded_at = timezone.now()
            item.save(update_fields=['decision','change_request','responded_at'])
            estimate.status = 'accepted' if action == 'approve' else 'changes_requested'
            estimate.save(update_fields=['status','updated_at'])
            if action == 'approve':
                from apps.invoices.models import Invoice
                invoice, invoice_created = Invoice.objects.get_or_create(
                    source_estimate=estimate,
                    defaults={
                        'number': f'INV-{timezone.localdate().year}-{estimate.pk:06d}',
                        'approved_pdf': item.pdf_document,
                        'client': estimate.client, 'property': estimate.property,
                        'amount': estimate.total, 'status': 'draft',
                        'source_approved_at': item.responded_at,
                        'title': estimate.title, 'scope': estimate.scope,
                        'date': estimate.date, 'valid_until': estimate.valid_until, 'terms': estimate.terms,
                        'discount_percent': estimate.discount_percent, 'tax_percent': estimate.tax_percent,
                        'discount_amount': estimate.discount_amount, 'tax_amount': estimate.tax_amount,
                        'card_surcharge_percent': estimate.card_surcharge_percent,
                        'payment_method': estimate.payment_method if estimate.payment_method in ('cash','check','card','financed') else 'other',
                    }
                )
                if invoice_created:
                    from apps.invoices.models import InvoiceLine
                    InvoiceLine.objects.bulk_create([InvoiceLine(invoice=invoice,kind=line.kind,description=line.description,
                        notes=line.notes,quantity=line.quantity,unit=line.unit,unit_price=line.unit_price,sort_order=line.sort_order)
                        for line in estimate.lines.all()])
            EstimateReviewLink.objects.filter(estimate=estimate, is_active=True).exclude(pk=item.pk).update(is_active=False)
            record('estimates.customer_approved' if action == 'approve' else 'estimates.customer_requested_changes',
                target=estimate, summary=f'Customer response for {estimate.number}', metadata={'review_id':item.pk,'decision':item.decision})
        try:
            notify_company(item)
        except Exception as exc:
            import logging
            logging.getLogger(__name__).exception('Company notification failed for estimate review %s', item.pk)
            EstimateReviewLink.objects.filter(pk=item.pk).update(notification_error=str(exc)[:2000])
        else:
            EstimateReviewLink.objects.filter(pk=item.pk).update(notification_sent_at=timezone.now(),notification_error='')
        return redirect('estimate-public-review', token=token)
    response = render(request, 'estimates/public_review.html', {'review': link, 'token': token, 'expired': locked_out})
    response['Cache-Control'] = 'private, no-store'
    response['Referrer-Policy'] = 'no-referrer'
    return response


@require_POST
@requires_permission('estimates.edit')
def estimate_reopen(request, pk):
    """After a customer requests changes, staff may prepare a new draft."""
    with transaction.atomic():
        estimate = get_object_or_404(Estimate.objects.select_for_update(), pk=pk)
        if estimate.status != 'changes_requested':
            raise PermissionDenied('Only estimates with requested changes may be reopened.')
        estimate.status = 'draft'
        estimate.save(update_fields=['status', 'updated_at'])
        EstimateReviewLink.objects.filter(estimate=estimate, is_active=True).update(is_active=False)
        record('estimates.reopened_for_revision', request=request, target=estimate, summary=estimate.number)
    messages.success(request, 'The estimate is now a draft. Update it and send a new version.')
    return redirect('estimate-edit', pk=pk)
