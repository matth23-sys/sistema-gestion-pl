import hashlib
import logging
import os
import secrets
from datetime import datetime, time, timedelta
from decimal import Decimal
from urllib.parse import urlparse

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, HttpResponse
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import ensure_csrf_cookie

from apps.documents.models import EstimateDocument
from apps.accounts.access import requires_permission, allowed
from apps.audit.services import record
from apps.settings_app.models import CompanyProfile
from apps.estimates.pricing import quote
from .models import Invoice, InvoiceDelivery, InvoiceDocument, InvoiceReviewLink
from .forms import InvoiceForm, InvoiceLines
from .services import build_pdf, snapshot_pdf

logger = logging.getLogger(__name__)


def _link_digest(raw):
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


@requires_permission('estimates.view')
def invoice_list(request):
    invoices = Invoice.objects.select_related('client','property','source_estimate')
    q = request.GET.get('q','').strip()
    status = request.GET.get('status','').strip()
    if q:
        invoices = invoices.filter(Q(number__icontains=q) | Q(client__first_name__icontains=q) |
            Q(client__last_name__icontains=q) | Q(client__company_name__icontains=q))
    if status in dict(Invoice.STATUSES):
        invoices = invoices.filter(status=status)
    return render(request,'invoices/list.html',{
        'page': Paginator(invoices,20).get_page(request.GET.get('page')),
        'q':q,'status':status,'statuses':Invoice.STATUSES,
        'can_contract':allowed(request.user,'contracts.create'),
        'can_create':allowed(request.user,'estimates.create')})


@requires_permission('estimates.view')
def invoice_detail(request,pk):
    invoice=get_object_or_404(Invoice.objects.select_related('source_estimate','client','property'),pk=pk)
    own_lines=list(invoice.lines.all())
    lines=own_lines if own_lines or not invoice.source_estimate_id else list(invoice.source_estimate.lines.all())
    subtotal=sum((l.amount if hasattr(l,'amount') else l.total for l in lines),Decimal('0.00'))
    linked_contract=invoice.source_contract if invoice.source_contract_id else invoice.contracts.order_by('-pk').first()
    can_edit=(allowed(request.user,'estimates.edit') and invoice.status=='draft'
              and (not invoice.source_estimate_id or invoice.review_links.filter(decision='changes').exists())
              and linked_contract is None)
    edit_reason=''
    if not can_edit:
        if linked_contract:
            edit_reason='This Invoice is linked to a Contract and cannot be changed.'
        elif invoice.status=='sent':
            edit_reason='Awaiting customer approval. Changes require a customer change request.'
        elif invoice.status=='accepted':
            edit_reason='Approved Invoices are locked to protect the customer-approved PDF.'
        elif invoice.source_estimate_id and invoice.status=='draft':
            edit_reason='An Invoice created from an accepted Estimate can be edited after a customer change request.'
        elif invoice.status!='draft' and invoice.status!='changes_requested':
            edit_reason='This Invoice is not an editable draft.'
    return render(request,'invoices/detail.html',{
        'invoice':invoice,'linked_contract':linked_contract,'edit_reason':edit_reason,'lines':lines,'can_contract':allowed(request.user,'contracts.create') and linked_contract is None,
        'display_subtotal':subtotal,'display_discount':invoice.discount_amount,'display_tax':invoice.tax_amount,
        'estimate_photos':EstimateDocument.objects.filter(estimate_id=invoice.source_estimate_id,kind='photo') if invoice.source_estimate_id else [],
        'manual_photos':invoice.photos.all() if not invoice.source_estimate_id else [],
        'can_edit':can_edit,
        'can_preview':allowed(request.user,'estimates.view'),
        'can_reopen':allowed(request.user,'estimates.edit') and invoice.status=='changes_requested' and (not invoice.source_estimate_id or invoice.review_links.filter(decision='changes').exists()) and not invoice.contracts.exists(),
        'can_send':allowed(request.user,'estimates.send') and invoice.status in ('draft','sent') and not invoice.contracts.exists(),
        'deliveries':invoice.deliveries.all()[:12], 'reviews':invoice.review_links.all()[:10],
    })


def invoice_edit(request,pk=None):
    @requires_permission('estimates.edit' if pk else 'estimates.create')
    def handler(request):
        invoice=get_object_or_404(Invoice,pk=pk) if pk else Invoice()
        if pk and (invoice.status!='draft' or invoice.contracts.exists() or invoice.source_contract_id or (invoice.source_estimate_id and not invoice.review_links.filter(decision='changes').exists())):
            messages.error(request,'Only eligible drafts without contracts can be edited. An Estimate-origin invoice must first receive a customer change request.')
            return redirect('invoice-readonly-detail',pk=pk)
        form=InvoiceForm(request.POST or None,instance=invoice)
        lines=InvoiceLines(request.POST or None,instance=invoice,prefix='lines')
        if request.method=='POST' and form.is_valid() and lines.is_valid():
            entered=[x for x in lines.forms if x.cleaned_data and not x.cleaned_data.get('DELETE') and x.cleaned_data.get('description')]
            if not entered:
                messages.error(request,'Add at least one item or material. Check that the description is filled and the row has not been deleted.')
            else:
                with transaction.atomic():
                    obj=form.save(commit=False)
                    if not obj.pk:
                        obj.number='INV-'+timezone.now().strftime('%Y%m%d')+'-'+secrets.token_hex(5).upper()
                    if obj.amount is None:
                        obj.amount=Decimal('0.00')
                    # Older invoices retain their original totals until edited as a draft.
                    obj.card_surcharge_percent=Decimal('3.00') if obj.payment_method=='card' and obj.property.state!='CT' else Decimal('0.00')
                    obj.save()
                    lines.instance=obj
                    lines.save()
                    subtotal=sum((l.amount for l in obj.lines.all()),Decimal('0.00'))
                    totals=quote(subtotal,obj.discount_percent,obj.tax_percent,obj.payment_method,obj.property.state,obj.card_surcharge_percent)
                    obj.discount_amount=totals['discount']
                    obj.tax_amount=totals['tax']
                    obj.amount=totals['total']
                    obj.save(update_fields=['amount','discount_amount','tax_amount','card_surcharge_percent','updated_at'])
                    record('invoices.manual_saved',request=request,target=obj,summary=obj.number)
                messages.success(request,'Invoice saved.')
                return redirect('invoice-readonly-detail',pk=obj.pk)
        return render(request,'invoices/form.html',{'form':form,'lines':lines,'invoice':invoice if pk else None})
    return handler(request)


@requires_permission('estimates.view')
def invoice_pdf(request,pk):
    invoice=get_object_or_404(Invoice,pk=pk)
    document=invoice.pdf_versions.first() if invoice.status != 'draft' else None
    if document:
        file=document.file.open('rb')
    else:
        from io import BytesIO
        file=BytesIO(build_pdf(invoice))
    response=FileResponse(file,content_type='application/pdf',as_attachment=request.GET.get('download')=='1',filename=f'{invoice.number}.pdf')
    response['Cache-Control']='private, no-store'
    response['X-Content-Type-Options']='nosniff'
    return response


def _public_base(request):
    configured=os.environ.get('PLG_PUBLIC_BASE_URL','').strip().rstrip('/')
    if configured:
        p=urlparse(configured)
        if p.scheme not in ('http','https') or not p.netloc or p.username or p.password or p.path or p.query or p.fragment:
            raise ValueError('PLG_PUBLIC_BASE_URL must be a valid http(s) origin.')
        if not settings.DEBUG and p.scheme!='https':
            raise ValueError('A HTTPS public origin is required in production.')
        return configured
    if not settings.DEBUG and not request.is_secure():
        raise ValueError('Configure PLG_PUBLIC_BASE_URL with HTTPS before sending.')
    return request.build_absolute_uri('/').rstrip('/')


@require_POST
@requires_permission('estimates.send')
def invoice_send(request,pk):
    invoice=get_object_or_404(Invoice.objects.select_related('client','property'),pk=pk)
    if invoice.status not in ('draft','sent') or invoice.contracts.exists():
        messages.error(request,'This invoice cannot be sent in its current state.')
        return redirect('invoice-readonly-detail',pk=pk)
    recipient=invoice.client.email
    if not recipient:
        messages.error(request,'Add a customer email address first.')
        return redirect('invoice-readonly-detail',pk=pk)
    if invoice.valid_until and invoice.valid_until < timezone.localdate():
        messages.error(request,'The invoice due/validity date must not be in the past.')
        return redirect('invoice-readonly-detail',pk=pk)
    source_lines = invoice.lines.all() if invoice.lines.exists() or not invoice.source_estimate_id else invoice.source_estimate.lines.all()
    if not source_lines.exists():
        messages.error(request,'The invoice must contain at least one line.')
        return redirect('invoice-readonly-detail',pk=pk)
    subtotal = sum((row.amount if hasattr(row, 'amount') else row.total for row in source_lines), Decimal('0.00'))
    expected = quote(subtotal, invoice.discount_percent, invoice.tax_percent,
                     invoice.payment_method, invoice.property.state, invoice.card_surcharge_percent)
    if (invoice.source_contract_id and invoice.amount != invoice.source_contract.total) or (
            not invoice.source_contract_id and abs(expected['total'] - invoice.amount) > Decimal('0.01')):
        messages.error(request, 'Invoice totals are inconsistent with the line items or surcharge policy. Review the draft before sending.')
        return redirect('invoice-readonly-detail',pk=pk)
    company=CompanyProfile.objects.first()
    company_name=company.name if company and company.name else 'Pro Legacy Corp'
    subject=f'Invoice {invoice.number} - {company_name}'
    raw_token=secrets.token_urlsafe(36)
    record_link=None
    try:
        from django.core.mail import EmailMultiAlternatives
        from apps.estimates.review_service import smtp_connection
        sender_connection,sender=smtp_connection()
        url=_public_base(request)+reverse('invoice-public-review',args=[raw_token])
        pdf=snapshot_pdf(invoice)
        until=invoice.valid_until if invoice.valid_until and invoice.valid_until>=timezone.localdate() else timezone.localdate()+timedelta(days=14)
        record_link=InvoiceReviewLink.objects.create(
            invoice=invoice,document=pdf,token_digest=_link_digest(raw_token),recipient_email=recipient,
            expires_at=timezone.make_aware(datetime.combine(until,time.max)),is_active=False)
        body=(f'Hello {invoice.client.display_name},\n\nYour invoice {invoice.number} is attached.\n'
              f'Total: ${invoice.amount:,.2f}\n\nReview and approve it securely:\n{url}\n\n'
              'If any details need changing, use the Request changes option.')
        from django.template.loader import render_to_string
        from email.mime.image import MIMEImage
        from io import BytesIO
        from PIL import Image, ImageOps
        from urllib.parse import urlparse as parse_website
        website_url = ''
        website = (company.website or '').strip() if company else ''
        if website:
            candidate = website if website.startswith(('https://', 'http://')) else 'https://' + website
            try:
                parsed = parse_website(candidate)
                if parsed.scheme in ('http', 'https') and parsed.hostname and not parsed.username and not parsed.password and not any(char.isspace() for char in candidate):
                    website_url = candidate
            except ValueError:
                pass
        logo_message = None
        logo_cid = None
        if company and company.logo:
            try:
                with company.logo.open('rb') as logo_source:
                    logo_data = logo_source.read(2 * 1024 * 1024 + 1)
                if len(logo_data) <= 2 * 1024 * 1024:
                    output = BytesIO()
                    with Image.open(BytesIO(logo_data)) as original:
                        logo = ImageOps.exif_transpose(original).convert('RGB')
                        logo.thumbnail((300, 180))
                        logo.save(output, 'PNG')
                    logo_message = MIMEImage(output.getvalue(), _subtype='png')
                    logo_cid = 'plg-invoice-logo'
                    logo_message.add_header('Content-ID', f'<{logo_cid}>')
                    logo_message.add_header('Content-Disposition', 'inline', filename='logo.png')
            except (OSError, ValueError):
                logger.warning('Invoice email logo is unavailable; sending without inline image.')
        html_body = render_to_string('emails/invoice_sent.html', {
            'company_name': company_name,
            'client_name': invoice.client.display_name,
            'number': invoice.number,
            'total': invoice.amount,
            'valid_until': invoice.valid_until,
            'website_url': website_url,
            'phone': company.phone if company else '',
            'review_url': url,
            'logo_cid': logo_cid,
        })
        message=EmailMultiAlternatives(subject,body,sender,[recipient],connection=sender_connection)
        message.attach_alternative(html_body, 'text/html')
        if logo_message:
            message.mixed_subtype = 'related'
            message.attach(logo_message)
        with pdf.file.open('rb') as pdf_stream:
            message.attach(pdf.file.name.split('/')[-1],pdf_stream.read(),'application/pdf')
        if message.send(fail_silently=False)!=1:
            raise RuntimeError('SMTP did not accept the invoice.')
    except Exception as exc:
        logger.exception('Invoice delivery failed for %s',invoice.pk)
        if record_link:
            record_link.delete()
        InvoiceDelivery.objects.create(invoice=invoice,recipient=recipient,status='failed',error=str(exc)[:2000],sent_by=request.user)
        record('invoices.send_failed',request=request,target=invoice,summary='SMTP send failed',success=False)
        messages.error(request,'Invoice could not be sent; check SMTP Settings and delivery history.')
    else:
        with transaction.atomic():
            Invoice.objects.filter(pk=invoice.pk).update(status='sent')
            InvoiceReviewLink.objects.filter(invoice=invoice,is_active=True).exclude(pk=record_link.pk).update(is_active=False)
            record_link.is_active=True
            record_link.save(update_fields=['is_active'])
            InvoiceDelivery.objects.create(invoice=invoice,recipient=recipient,status='sent',sent_by=request.user)
            record('invoices.sent',request=request,target=invoice,summary=recipient)
        messages.success(request,'Invoice accepted by the SMTP server; the customer can review and approve it.')
    return redirect('invoice-readonly-detail',pk=pk)


def _review(token):
    return get_object_or_404(InvoiceReviewLink.objects.select_related('invoice','invoice__client','document'),token_digest=_link_digest(token))


def invoice_public_pdf(request,token):
    link=_review(token)
    if (not link.is_active and not link.decision) or timezone.now()>link.expires_at and not link.decision:
        return HttpResponse('This invoice link has expired.',status=410)
    response=FileResponse(link.document.file.open('rb'),content_type='application/pdf')
    response['Cache-Control']='private, no-store'
    response['Referrer-Policy']='no-referrer'
    response['X-Content-Type-Options']='nosniff'
    return response


@ensure_csrf_cookie
def invoice_public_review(request,token):
    link=_review(token)
    expired=timezone.now()>link.expires_at and not link.decision
    if request.method=='POST':
        key='plg_invoice_reviewer_'+link.token_digest
        if cache.get(key,0)>=12:
            return HttpResponse('Too many attempts.',status=429)
        try:
            cache.incr(key)
        except ValueError:
            cache.add(key,1,timeout=3600)
        choice=request.POST.get('action')
        details=(request.POST.get('change_request') or '').strip()
        if choice not in ('approve','changes') or choice=='changes' and not (5<=len(details)<=3000):
            return render(request,'invoices/public_review.html',{'review':link,'token':token,'expired':expired,'error':'Select an option and describe requested changes (5–3000 characters).'},status=400)
        with transaction.atomic():
            row=InvoiceReviewLink.objects.select_for_update().get(pk=link.pk)
            inv=Invoice.objects.select_for_update().get(pk=row.invoice_id)
            if row.decision or not row.is_active or timezone.now()>row.expires_at or inv.status!='sent':
                return HttpResponse('This invoice no longer accepts responses.',status=409)
            row.decision='approved' if choice=='approve' else 'changes'
            row.change_request=details if choice=='changes' else ''
            row.responded_at=timezone.now()
            row.save(update_fields=['decision','change_request','responded_at'])
            inv.status='accepted' if choice=='approve' else 'changes_requested'
            inv.save(update_fields=['status','updated_at'])
            InvoiceReviewLink.objects.filter(invoice=inv,is_active=True).exclude(pk=row.pk).update(is_active=False)
            record('invoices.customer_approved' if choice=='approve' else 'invoices.customer_requested_changes',request=request,target=inv,summary=inv.number,metadata={'review_id':row.pk,'decision':row.decision})
        # Notification is best-effort. The customer's decision is committed first.
        try:
            from apps.estimates.review_service import smtp_connection
            from django.core.mail import EmailMessage
            connection,sender=smtp_connection()
            company=CompanyProfile.objects.first()
            destination=(company.email if company else None) or sender
            subject=f'Invoice {inv.number} - Customer {row.get_decision_display()}'
            EmailMessage(subject,f'Customer: {inv.client.display_name}\nInvoice: {inv.number}\n{details}',sender,[destination],connection=connection).send(fail_silently=False)
        except Exception:
            logger.exception('Company invoice review notification failed: %s',link.pk)
        return redirect('invoice-public-review',token=token)
    response=render(request,'invoices/public_review.html',{'review':link,'token':token,'expired':expired})
    response['Cache-Control']='private, no-store'
    response['Referrer-Policy']='same-origin'
    return response


@require_POST
@requires_permission('estimates.edit')
def invoice_reopen(request,pk):
    with transaction.atomic():
        obj=get_object_or_404(Invoice.objects.select_for_update(),pk=pk,status='changes_requested')
        if obj.contracts.exists():
            messages.error(request,'Invoices with contracts cannot be reopened.')
            return redirect('invoice-readonly-detail',pk=pk)
        obj.status='draft'
        obj.save(update_fields=['status','updated_at'])
        InvoiceReviewLink.objects.filter(invoice=obj,is_active=True).update(is_active=False)
        record('invoices.reopened',request=request,target=obj,summary=obj.number)
    messages.success(request,'Invoice reopened for requested changes. Update it and send a new PDF version.')
    return redirect('invoice-edit',pk=pk)


@requires_permission('estimates.view')
def invoice_photo_thumbnail(request,pk,photo_id):
    invoice=get_object_or_404(Invoice,pk=pk,source_estimate__isnull=False)
    image=get_object_or_404(EstimateDocument,pk=photo_id,estimate=invoice.source_estimate,kind='photo')
    response=FileResponse(image.file.open('rb'),content_type='image/jpeg')
    response['Cache-Control']='private, no-store'
    response['X-Content-Type-Options']='nosniff'
    return response

@requires_permission('estimates.view')
def invoice_manual_photo(request, pk, photo_id):
    from .models import InvoicePhoto
    photo = get_object_or_404(InvoicePhoto, pk=photo_id, invoice_id=pk)
    response = FileResponse(photo.file.open('rb'), content_type='image/jpeg')
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


from django.views.decorators.http import require_POST
from django.core.files.base import ContentFile


@require_POST
@requires_permission('estimates.edit')
def invoice_photo_upload(request, pk):
    """A manual Invoice's photos never modify an approved Estimate."""
    from .models import InvoicePhoto
    from PIL import Image, ImageOps
    from io import BytesIO
    invoice = get_object_or_404(Invoice, pk=pk, source_estimate__isnull=True, status='draft')
    if invoice.contracts.exists():
        messages.error(request, 'This Invoice already has a Contract; edit photographs on the Contract instead.')
        return redirect('invoice-readonly-detail', pk=pk)
    files = request.FILES.getlist('photos')
    if not files or len(files) > 12 or invoice.photos.count() + len(files) > 12:
        messages.error(request, 'Choose 1–12 photos; a maximum of 12 is allowed per invoice.')
        return redirect('invoice-readonly-detail', pk=pk)
    processed = []
    try:
        for file in files:
            if not file.size or file.size > 10 * 1024 * 1024:
                raise ValueError('Each photo must be smaller than 10 MB.')
            with Image.open(file) as original:
                if original.format not in ('JPEG', 'PNG', 'WEBP', 'GIF', 'BMP', 'TIFF'):
                    raise ValueError('Unsupported photo type.')
                if original.width * original.height > 40_000_000:
                    raise ValueError('Photo dimensions are too large.')
                image = ImageOps.exif_transpose(original).convert('RGB')
                image.thumbnail((2200, 2200))
                buffer = BytesIO()
                image.save(buffer, 'JPEG', quality=83, optimize=True)
                processed.append((file.name[:255], buffer.getvalue()))
    except Exception:
        messages.error(request, 'Invalid image. Use JPG, PNG, WEBP, GIF, BMP or TIFF under 10 MB.')
        return redirect('invoice-readonly-detail', pk=pk)
    for filename, image in processed:
        photo = InvoicePhoto(invoice=invoice, original_name=filename)
        photo.file.save('invoice-photo.jpg', ContentFile(image), save=True)
    record('invoices.photos_uploaded', request=request, target=invoice, summary=f'{len(processed)} photo(s)')
    messages.success(request, f'{len(processed)} invoice photo(s) uploaded.')
    return redirect('invoice-readonly-detail', pk=pk)


@require_POST
@requires_permission('estimates.edit')
def invoice_photo_delete(request, pk, photo_id):
    from .models import InvoicePhoto
    invoice = get_object_or_404(Invoice, pk=pk, source_estimate__isnull=True, status='draft')
    if invoice.contracts.exists():
        messages.error(request, 'This Invoice already has a Contract; edit photographs on the Contract instead.')
        return redirect('invoice-readonly-detail', pk=pk)
    photo = get_object_or_404(InvoicePhoto, pk=photo_id, invoice=invoice)
    # A prior Contract keeps its separately copied photograph.
    photo.delete()
    record('invoices.photo_deleted', request=request, target=invoice, summary=f'Photo {photo_id}')
    return redirect('invoice-readonly-detail', pk=pk)
