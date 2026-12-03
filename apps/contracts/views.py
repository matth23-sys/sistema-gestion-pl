import logging
import secrets
from datetime import timedelta, datetime, time
from decimal import Decimal
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q, Value
from django.db.models.functions import Concat
from django.http import FileResponse, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.urls import reverse
from django.core.files.base import ContentFile
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.utils.html import escape
from apps.invoices.models import Invoice
from apps.documents.models import EstimateDocument
from .models import ContractPhoto
from django.views.decorators.http import require_POST
from django.core.cache import cache
from django.template.loader import render_to_string
from apps.accounts.access import allowed, requires_permission
from apps.audit.services import record
from apps.estimates.models import Estimate
from .models import Contract, ContractLine, ContractVersion, ContractReviewLink
from .numbering import allocate_contract_number
from .forms import ContractForm, ContractLines, ContractSendForm, DEFAULT_CONTRACT_MESSAGE
from . import services
from .pricing import price_breakdown, billing_input_errors, test_card_surcharge_enabled, TEST_CARD_NOTICE, has_test_card_surcharge
from .state_terms import CARD_NOTICE
from apps.estimates.pricing import money

logger=logging.getLogger(__name__)

@requires_permission('contracts.view')
def contract_list(request):
    qs=Contract.objects.select_related('client','property').order_by('number','pk')
    q=request.GET.get('q','').strip()
    if q:
        qs=qs.annotate(client_full_name=Concat('client__first_name',Value(' '),'client__last_name')).filter(
            Q(number__icontains=q)|Q(title__icontains=q)|Q(client_full_name__icontains=q)|
            Q(client__first_name__icontains=q)|Q(client__last_name__icontains=q)|Q(client__company_name__icontains=q))
    status=request.GET.get('status','').strip()
    if status in dict(Contract.STATUSES):qs=qs.filter(status=status)
    from django.core.paginator import Paginator
    return render(request,'contracts/list.html',{'page':Paginator(qs,20).get_page(request.GET.get('page')),'q':q,'status':status,'statuses':Contract.STATUSES,'can_create':allowed(request.user,'contracts.create')})

@require_POST
@requires_permission('contracts.edit')
def contract_cancel(request, pk):
    """Mark an eligible Contract void without deleting versions, invoices or money."""
    from apps.billing.models import BillingAccount, BillingPayment
    reason = (request.POST.get('reason') or '').strip()
    if len(reason) < 5 or len(reason) > 1500:
        messages.error(request, 'Provide a cancellation reason (5–1500 characters).')
        return redirect('contract-detail', pk=pk)
    with transaction.atomic():
        contract = get_object_or_404(Contract.objects.select_for_update(), pk=pk)
        if contract.status == 'void':
            messages.warning(request, 'This Contract has already been cancelled.')
        elif contract.source_invoice_id or Invoice.objects.filter(source_contract=contract).exists():
            messages.error(request, 'Cannot cancel: an Invoice is linked to this Contract.')
        elif BillingAccount.objects.filter(contract=contract, payments__status='confirmed').exists():
            messages.error(request, 'Cannot cancel: confirmed payments require financial reconciliation.')
        else:
            if BillingPayment.objects.filter(account__contract=contract,method='stripe',status='pending').exists():
                messages.error(request,'Cancellation blocked: pending Stripe attempts must be reconciled before the Contract is voided.')
                return redirect('contract-detail',pk=pk)
            previous = contract.status
            contract.status='void'
            contract.save(update_fields=['status','updated_at'])
            ContractReviewLink.objects.filter(contract_version__contract=contract,is_active=True).update(is_active=False)
            record('contracts.cancelled',request=request,target=contract,summary=reason,
                   metadata={'previous_status':previous,'reason':reason})
            messages.success(request, 'Contract cancelled. Its signed PDFs and audit history remain available.')
    return redirect('contract-detail', pk=pk)


@requires_permission('contracts.view')
def contract_detail(request,pk):
    obj=get_object_or_404(Contract.objects.select_related('client','property','source_estimate','source_invoice'),pk=pk)
    return render(request,'contracts/detail.html',{'contract':obj,'versions':obj.versions.all(), 'links':ContractReviewLink.objects.filter(contract_version__contract=obj).order_by('-created_at')[:20], 'can_edit':allowed(request.user,'contracts.edit'),'can_send':allowed(request.user,'contracts.send'),'can_download':allowed(request.user,'contracts.download'), 'can_create':allowed(request.user,'contracts.create'), 'can_billing':allowed(request.user,'billing.view'), 'can_create_billing':allowed(request.user,'billing.register_payment'), 'can_invoice':allowed(request.user,'invoices.create')})

def contract_edit(request,pk=None):
    @requires_permission('contracts.edit' if pk else 'contracts.create')
    def handle(request):
        obj=get_object_or_404(Contract,pk=pk) if pk else Contract()
        if pk and obj.status!='draft':
            messages.error(request,'Only draft contracts may be edited.')
            return redirect('contract-detail',pk=pk)
        sandbox_fee = test_card_surcharge_enabled()
        form=ContractForm(request.POST or None,instance=obj)
        lines=ContractLines(request.POST or None,instance=obj,prefix='lines')
        if request.method=='POST' and form.is_valid() and lines.is_valid():
            active=[f for f in lines.forms if f.cleaned_data and not f.cleaned_data.get('DELETE') and f.cleaned_data.get('description')]
            if not active:
                messages.error(request,'Add at least one item or material.')
            else:
                # Calculate the authoritative total from the submitted formset BEFORE
                # inserting/updating anything. A signed Contract will later create
                # two Billing installments; an oversized deposit must never persist.
                subtotal = sum((money(row.cleaned_data['quantity'] * row.cleaned_data['unit_price'])
                    for row in active), Decimal('0.00'))
                discount_percent = form.cleaned_data.get('discount_percent') or Decimal('0')
                tax_percent = form.cleaned_data.get('tax_percent') or Decimal('0')
                discount = money(subtotal * discount_percent / Decimal('100'))
                taxable_base = max(Decimal('0'), subtotal - discount)
                tax = money(taxable_base * tax_percent / Decimal('100'))
                calculated = price_breakdown(subtotal, discount, tax, None,
                    form.cleaned_data['payment_method'], form.cleaned_data['property'].state, test_surcharge=sandbox_fee)
                agreed_total = calculated['total']
                errors = billing_input_errors(agreed_total, form.cleaned_data['deposit_amount'],
                    form.cleaned_data['completion_date'], earliest_date=timezone.localdate(),
                    start_date=form.cleaned_data.get('start_date'))
                for field, error in errors.items():
                    form.add_error(field, error)
                if not errors:
                    with transaction.atomic():
                        contract = form.save(commit=False)
                        contract.total_override = None
                        if not contract.pk:
                            contract.number = allocate_contract_number()
                            contract.created_by = request.user
                        contract.subtotal = subtotal
                        contract.discount_amount = discount
                        contract.tax_amount = tax
                        contract.total = agreed_total
                        contract.card_fee_notice = TEST_CARD_NOTICE if calculated['card_fee'] > 0 else (CARD_NOTICE if contract.payment_method == 'card' else '')
                        contract.save()
                        lines.instance = contract
                        lines.save()
                        record('contracts.updated' if pk else 'contracts.created',
                            request=request, target=contract, summary=contract.number)
                    messages.success(request,'Contract saved as draft.')
                    return redirect('contract-send-preview',pk=contract.pk)
        return render(request,'contracts/form.html',{'form':form,'lines':lines,'contract':obj if pk else None, 'photos':obj.photos.all() if pk else [], 'invoice_photos':(EstimateDocument.objects.filter(estimate_id=obj.source_invoice.source_estimate_id,kind='photo').exclude(pk__in=obj.photos.filter(source_document__isnull=False).values('source_document_id')) if pk and obj.source_invoice_id and obj.source_invoice.source_estimate_id else []), 'source_invoice':obj.source_invoice if pk else None, 'test_card_surcharge':sandbox_fee, 'property_states':{str(x.pk):x.state for x in form.fields['property'].queryset}, 'state_label':obj.property.get_state_display() if pk else '', 'state_legal':__import__('apps.contracts.state_terms',fromlist=['STATE_TERMS']).STATE_TERMS.get(obj.property.state,'') if pk else ''})
    return handle(request)

@require_POST
@requires_permission('estimates.create')
def contract_from_estimate(request, estimate_id):
    # Legacy URL name retained for older templates; it now ONLY creates/opens
    # the Invoice Draft. A Contract can be created only at the Invoice step.
    from apps.invoices.models import InvoiceLine
    with transaction.atomic():
        estimate = get_object_or_404(Estimate.objects.select_for_update(),pk=estimate_id,status='accepted')
        invoice, created = Invoice.objects.get_or_create(
            source_estimate=estimate,
            defaults={
                'number':f'INV-{timezone.localdate().year}-{estimate.pk:06d}',
                'client':estimate.client, 'property':estimate.property,
                'amount':estimate.total,'status':'draft','source_approved_at':timezone.now(),
                'title':estimate.title,'scope':estimate.scope,
                'date':estimate.date,'valid_until':estimate.valid_until,'terms':estimate.terms,
                'discount_amount':estimate.discount_amount,'tax_amount':estimate.tax_amount,
                'discount_percent':estimate.discount_percent,'tax_percent':estimate.tax_percent,
                'card_surcharge_percent':estimate.card_surcharge_percent,
                'payment_method':estimate.payment_method if estimate.payment_method in ('cash','check','card','financed') else 'other',
            },
        )
        if created:
            InvoiceLine.objects.bulk_create([
                InvoiceLine(invoice=invoice, kind=row.kind,description=row.description,notes=row.notes,
                    quantity=row.quantity,unit=row.unit,unit_price=row.unit_price,sort_order=row.sort_order)
                for row in estimate.lines.all()
            ])
            record('invoices.from_accepted_estimate',request=request,target=invoice,summary=estimate.number)
    return redirect('invoice-readonly-detail',pk=invoice.pk)

@requires_permission('contracts.send')
def contract_send_preview(request,pk):
    obj=get_object_or_404(Contract.objects.select_related('client','property','source_invoice'),pk=pk)
    if obj.status not in ('draft','sent'):
        messages.error(request,'Only unsigned contract drafts may be sent.')
        return redirect('contract-detail',pk=pk)
    form=ContractSendForm(initial={'recipients':obj.client.email,'subject':'Contract Review & Approval','message':DEFAULT_CONTRACT_MESSAGE,'state_addendum':obj.state_addendum})
    return render(request,'contracts/send_preview.html',{'contract':obj,'form':form})

@require_POST
@requires_permission('contracts.send')
def contract_send(request,pk):
    form=ContractSendForm(request.POST)
    obj=get_object_or_404(Contract.objects.select_related('client','property','source_invoice'),pk=pk)
    if not form.is_valid():
        return render(request,'contracts/send_preview.html',{'contract':obj,'form':form},status=400)
    if not form.cleaned_data.get('notices_confirmed'):
        form.add_error('notices_confirmed','Confirm that legally required cancellation forms and any mandatory documents accompany this contract before sending.')
        return render(request,'contracts/send_preview.html',{'contract':obj,'form':form},status=400)
    if obj.status not in ('draft','sent'):
        messages.error(request,'Only draft or unsigned contracts may be delivered.')
        return redirect('contract-detail',pk=pk)
    if not obj.lines.exists():
        messages.error(request,'Please add at least one item or material before sending.')
        return redirect('contract-edit',pk=pk)
    if has_test_card_surcharge(obj) and not test_card_surcharge_enabled():
        messages.error(request,'Sandbox surcharge contracts cannot be sent outside Stripe Test. Create a new compliant contract.')
        return redirect('contract-detail',pk=pk)
    current_price=price_breakdown(obj.subtotal,obj.discount_amount,obj.tax_amount,obj.total_override,obj.payment_method,obj.property.state, test_surcharge=has_test_card_surcharge(obj))
    if obj.total != current_price['total']:
        messages.error(request,'Contract prices or deposit need to be recalculated. Edit and save the contract again before sending.')
        return redirect('contract-edit',pk=pk)
    errors = billing_input_errors(obj.total, obj.deposit_amount, obj.completion_date,
        earliest_date=timezone.localdate(), start_date=obj.start_date)
    if errors:
        form.add_error(None, ' '.join(errors.values()) + ' Review the contract before sending.')
        return render(request,'contracts/send_preview.html',{'contract':obj,'form':form},status=400)
    proposed_notice=form.cleaned_data['state_addendum'].strip()
    if obj.status=='sent' and proposed_notice != obj.state_addendum.strip():
        form.add_error('state_addendum','This contract version has already been sent. State notices cannot change during a resend; create a new draft version.')
        return render(request,'contracts/send_preview.html',{'contract':obj,'form':form},status=400)
    if not obj.issued_on or not obj.expires_on or obj.expires_on<timezone.localdate():
        messages.error(request,'Choose valid issue and expiration dates.')
        return redirect('contract-edit',pk=pk)
    expiry=timezone.make_aware(datetime.combine(obj.expires_on,time.max),timezone.get_current_timezone())
    if expiry<=timezone.now():
        messages.error(request,'Contract expiration must be in the future.')
        return redirect('contract-edit',pk=pk)
    # Fail safely before producing PDFs, versions or sending email.
    # A public HTTPS origin is mandatory for live customer signing links.
    try:
        base=services.public_origin(request)
    except ValueError:
        form.add_error(None, 'A public HTTPS signing URL is required. Configure PLG_PUBLIC_BASE_URL with your HTTPS domain before sending. Do not use localhost for customer links.')
        return render(request, 'contracts/send_preview.html', {'contract':obj,'form':form},status=400)
    with transaction.atomic():
        obj=Contract.objects.select_for_update().get(pk=obj.pk)
        if obj.status=='draft' and obj.state_addendum != proposed_notice:
            obj.state_addendum=proposed_notice
            obj.save(update_fields=['state_addendum','updated_at'])
        version=obj.versions.order_by('-number').first() if obj.status=='sent' else None
        if not version:version=services.create_version(obj)
        # Each address has its own single-use review link.
        with version.pdf.open('rb') as fh:pdf=fh.read()
        completed=[]
        failed=[]
        for recipient in form.cleaned_data['recipients']:
            token=secrets.token_urlsafe(40)
            link=ContractReviewLink.objects.create(contract_version=version,token_digest=services.token_hash(token),recipient_email=recipient,expires_at=expiry,is_active=False)
            url=base+reverse('contract-public-review',kwargs={'token':token})
            company=services.CompanyProfile.objects.first()
            html=render_to_string('emails/contract_sent.html',{'contract':obj,'url':url,'message':form.cleaned_data['message'],'company':company,'recipient':recipient,'logo_cid':'plg-contract-logo' if company and company.logo else ''})
            body=f"{form.cleaned_data['message']}\n\nReview and sign online: {url}"
            try:
                services.send_notice(obj,recipient,form.cleaned_data['subject'],body,html,event='contract_sent',attachment=(f'{obj.number}-v{version.number}.pdf',pdf))
            except Exception as exc:
                logger.exception('Contract delivery failed for contract %s',obj.pk)
                link.delete()
                failed.append(recipient)
                continue
            link.is_active=True;link.save(update_fields=['is_active'])
            completed.append(recipient)
        if completed:
            ContractReviewLink.objects.filter(contract_version__contract=obj,is_active=True).exclude(contract_version=version).update(is_active=False)
            obj.status='sent';obj.save(update_fields=['status','updated_at'])
            record('contracts.sent',request=request,target=obj,summary=f'Version {version.number}, emails accepted by SMTP: {len(completed)}',metadata={'version':version.number,'recipients':completed,'failed':failed})
    if completed:messages.success(request,f'SMTP accepted {len(completed)} contract email(s). Delivery to inbox is not guaranteed.')
    if failed:messages.error(request,f'Could not send to {len(failed)} recipient(s): '+', '.join(failed))
    return redirect('contract-detail',pk=pk)

@requires_permission('contracts.download')
def contract_preview_pdf(request,pk):
    obj=get_object_or_404(Contract,pk=pk)
    if obj.status=='draft':
        pdf=services.make_pdf(services.build_snapshot(obj))
        response=HttpResponse(pdf,content_type='application/pdf')
    else:
        version=obj.versions.order_by('-number').first()
        if not version:return HttpResponse('No contract PDF is available.',status=404)
        response=FileResponse(version.pdf.open('rb'),content_type='application/pdf')
    response['Content-Disposition']='inline; filename="contract-preview.pdf"'
    response['X-Frame-Options']='SAMEORIGIN'
    response['Cache-Control']='private, no-store'
    return response

@require_POST
@requires_permission('contracts.edit')
def contract_photo_upload(request,pk):
    obj=get_object_or_404(Contract,pk=pk,status='draft')
    files=request.FILES.getlist('photos')
    if len(files)>12 or obj.photos.count()+len(files)>12:
        messages.error(request,'Maximum 12 contract photographs.')
        return redirect('contract-edit',pk=pk)
    from PIL import Image,ImageOps
    from io import BytesIO
    for upload in files:
        if upload.size>10*1024*1024 or upload.size==0:
            messages.error(request,'Photo must be smaller than 10 MB.')
            continue
        try:
            with Image.open(upload) as image:
                image.verify()
            upload.seek(0)
            with Image.open(upload) as image:
                if image.format not in ('JPEG','PNG','WEBP','GIF','BMP','TIFF'):raise ValueError('Unsupported format')
                converted=ImageOps.exif_transpose(image).convert('RGB')
                converted.thumbnail((2200,2200))
                out=BytesIO();converted.save(out,format='JPEG',quality=83,optimize=True)
        except Exception:
            messages.error(request,f'Invalid image: {upload.name[:80]}')
            continue
        photo=ContractPhoto(contract=obj,original_name=upload.name[:255]);photo.file.save('photo.jpg',ContentFile(out.getvalue()),save=True)
    return redirect('contract-edit',pk=pk)

@require_POST
@requires_permission('contracts.edit')
def contract_photo_import(request,pk):
    obj=get_object_or_404(Contract.objects.select_related('source_invoice'),pk=pk,status='draft')
    if not obj.source_invoice_id:return HttpResponseBadRequest('No source invoice.')
    estimate_id=obj.source_invoice.source_estimate_id
    selected=request.POST.getlist('photo_ids')
    if not selected or len(selected)>12 or not all(x.isdigit() for x in selected):
        messages.error(request,'Select one or more valid photos (maximum 12).')
        return redirect('contract-edit',pk=pk)
    if not estimate_id or len(set(selected)) != len(selected):
        messages.error(request,'Only photos from the source Estimate can be imported.')
        return redirect('contract-edit',pk=pk)
    photos=list(EstimateDocument.objects.filter(pk__in=selected,estimate_id=estimate_id,kind='photo'))
    if len(photos)!=len(selected):
        messages.error(request,'Selected photographs do not belong to the source Invoice.')
        return redirect('contract-edit',pk=pk)
    already_imported=set(obj.photos.filter(source_document_id__in=selected).values_list('source_document_id',flat=True))
    missing=[source for source in photos if source.pk not in already_imported]
    if obj.photos.count()+len(missing)>12:
        messages.error(request,'Maximum 12 contract photographs.')
        return redirect('contract-edit',pk=pk)
    for source in missing:
        ContractPhoto.objects.get_or_create(contract=obj,source_document=source,defaults={'original_name':source.original_name})
    return redirect('contract-edit',pk=pk)

@require_POST
@requires_permission('contracts.edit')
def contract_photo_delete(request,pk,photo_id):
    obj=get_object_or_404(Contract,pk=pk,status='draft')
    photo=get_object_or_404(ContractPhoto,pk=photo_id,contract=obj)
    # Do not delete an invoice/estimate source file.
    photo.delete()
    return redirect('contract-edit',pk=pk)

@requires_permission('contracts.view')
def contract_photo_view(request,pk,photo_id):
    photo=get_object_or_404(ContractPhoto.objects.select_related('source_document'),pk=photo_id,contract_id=pk)
    target=photo.file if photo.file else photo.source_document.file
    response=FileResponse(target.open('rb'),content_type='image/jpeg')
    response['Cache-Control']='private, no-store';response['X-Content-Type-Options']='nosniff'
    return response

@requires_permission('contracts.download')
def contract_pdf(request,pk,version_id):
    version=get_object_or_404(ContractVersion,pk=version_id,contract_id=pk)
    target=version.signed_pdf if version.signed_pdf else version.pdf
    record('contracts.pdf_viewed',request=request,target=version.contract,metadata={'version_id':version.pk})
    return FileResponse(target.open('rb'),content_type='application/pdf',as_attachment=True,filename=f'{version.contract.number}-v{version.number}.pdf')

def _link(token):
    if not token or len(token)>180:return None
    return ContractReviewLink.objects.select_related('contract_version__contract__client').filter(token_digest=services.token_hash(token)).first()

def contract_public_pdf(request,token):
    if request.method!='GET':return HttpResponse(status=405)
    link=_link(token)
    if not link or (not link.is_active and not link.decision) or timezone.now()>link.expires_at:
        return HttpResponse('Unavailable',status=404)
    version=link.contract_version
    target=version.signed_pdf if link.decision=='signed' and version.signed_pdf else version.pdf
    response=FileResponse(target.open('rb'),content_type='application/pdf')
    response['Cache-Control']='private, no-store';response['Referrer-Policy']='same-origin';response['X-Frame-Options']='SAMEORIGIN'
    return response

def contract_public_review(request,token):
    link=_link(token)
    if not link:return HttpResponse('Invalid signing link.',status=404)
    expired=timezone.now()>link.expires_at or (not link.is_active and not link.decision)
    if request.method=='POST':
        if expired or link.decision:return HttpResponse('This contract link is no longer accepting responses.',status=409)
        key='plg_contract_attempts_'+link.token_digest
        attempts=cache.get(key,0)
        if attempts>=12:return HttpResponse('Too many attempts.',status=429)
        cache.set(key,attempts+1,3600)
        action=request.POST.get('action')
        note=(request.POST.get('change_request') or '').strip()
        if action not in ('sign','changes') or (action=='changes' and not 5<=len(note)<=3000):
            return render(request,'contracts/public_review.html',{'link':link,'token':token,'error':'Provide valid changes (5–3000 characters).'},status=400)
        if action=='sign':
            signer=(request.POST.get('signer_name') or '').strip()[:200]
            email=(request.POST.get('signer_email') or '').strip().lower()
            consent=request.POST.get('consent')=='on'
            if not signer or email!=link.recipient_email.lower() or not consent:
                return render(request,'contracts/public_review.html',{'link':link,'token':token,'error':'Signer name, matching email and consent are required.'},status=400)
            try:signature=services.normalize_signature(request.POST.get('signature_image') or '')
            except Exception:return render(request,'contracts/public_review.html',{'link':link,'token':token,'error':'Please provide a valid signature.'},status=400)
            if not signature:return render(request,'contracts/public_review.html',{'link':link,'token':token,'error':'Please draw your signature.'},status=400)
        with transaction.atomic():
            lock=get_object_or_404(ContractReviewLink.objects.select_for_update().select_related('contract_version__contract'),pk=link.pk)
            version=ContractVersion.objects.select_for_update().get(pk=lock.contract_version_id)
            contract=Contract.objects.select_for_update().get(pk=version.contract_id)
            if lock.decision or not lock.is_active or timezone.now()>lock.expires_at or contract.status!='sent' or contract.versions.order_by('-number').first().pk !=version.pk:
                return HttpResponse('The signing window is closed.',status=409)
            if action=='sign':
                errors = billing_input_errors(contract.total, contract.deposit_amount, contract.completion_date,
                    earliest_date=timezone.localdate(), start_date=contract.start_date)
                if errors:
                    return render(request,'contracts/public_review.html',{'link':lock,'token':token,
                        'error':'The payment schedule needs review. Please contact our office for an updated contract.'},status=409)
                services.sign_version(version,signer_name=signer,signer_email=email,signature_image=signature,request=request)
                lock.decision='signed';contract.status='signed'
            else:
                lock.decision='changes';lock.change_request=note;contract.status='changes_requested'
            lock.responded_at=timezone.now();lock.is_active=False
            lock.save(update_fields=['decision','change_request','responded_at','is_active'])
            contract.save(update_fields=['status','updated_at'])
            ContractReviewLink.objects.filter(contract_version__contract=contract,is_active=True).exclude(pk=lock.pk).update(is_active=False)
            record('contracts.signed' if action=='sign' else 'contracts.changes_requested',target=contract,
                summary=f'Customer response {lock.decision}',metadata={'version':version.number,'review_id':lock.pk,'ip':services.extract_ip(request),'agent':request.META.get('HTTP_USER_AGENT','')[:200]})
        try:services.notify_company(lock)
        except Exception:logger.exception('Company notification failed for contract %s',contract.pk)
        if action=='sign':
            try:
                with version.signed_pdf.open('rb') as f:pdf=f.read()
                company=services.CompanyProfile.objects.first()
                html=render_to_string('emails/contract_signed_confirmation.html',{
                    'company_name':'Pro Legacy Corp',
                    'client_name':contract.client.display_name,
                    'contract_number':contract.number,
                    'signed_date':version.accepted_at,
                    'logo_cid':'plg-contract-logo' if company and company.logo else '',
                })
                services.send_notice(contract,link.recipient_email,
                    f'Signed Agreement {contract.number} - Pro Legacy Corp',
                    f'Thank you, {contract.client.display_name}. Your signed agreement {contract.number} is attached.',
                    html,event='signed_copy',attachment=(f'{contract.number}-signed.pdf',pdf))
            except Exception:logger.exception('Customer signed-copy notification failed for contract %s',contract.pk)
        return redirect('contract-public-review',token=token)
    response=render(request,'contracts/public_review.html',{'link':link,'token':token,'expired':expired})
    response['Cache-Control']='private, no-store';response['Referrer-Policy']='same-origin';response['X-Frame-Options']='SAMEORIGIN'
    return response

@require_POST
@requires_permission('contracts.edit')
def contract_reopen(request,pk):
    with transaction.atomic():
        obj=get_object_or_404(Contract.objects.select_for_update(),pk=pk)
        if obj.status!='changes_requested':
            messages.error(request,'Only contracts awaiting changes may be reopened.')
            return redirect('contract-detail',pk=pk)
        obj.status='draft';obj.save(update_fields=['status','updated_at'])
        ContractReviewLink.objects.filter(contract_version__contract=obj,is_active=True).update(is_active=False)
        record('contracts.reopened',request=request,target=obj,summary='Revision draft started')
    return redirect('contract-edit',pk=pk)
