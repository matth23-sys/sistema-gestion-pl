from django.contrib.auth.decorators import login_required
from django.db import connection
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone


@login_required
def dashboard(request):
    from apps.accounts.access import allowed
    from apps.clients.models import Client
    from apps.estimates.models import Estimate
    from apps.invoices.models import Invoice
    from apps.contracts.models import Contract
    from apps.billing.models import BillingAccount, BillingPayment, BillingRefund, BillingInstallment
    from apps.reviews.models import ReviewRequest
    from django.db.models import Count, Sum, OuterRef, Subquery, Value, DecimalField, F
    from django.db.models.functions import Coalesce, Greatest, TruncDate
    from decimal import Decimal
    from datetime import timedelta
    user = request.user
    today = timezone.localdate()
    context = {'today': today, 'cards': [], 'pipelines': []}
    def card(label, value, detail, url, money=False):
        context['cards'].append({'label':label,'value':value,'detail':detail,'url':url,'money':money})
    def pipeline(label, model):
        counts = dict(model.objects.order_by().values_list('status').annotate(n=Count('pk')))
        total = sum(counts.values())
        context['pipelines'].append({'title': label, 'total':total, 'rows': [
            {'label':text,'count':counts.get(key,0),'pct':round(counts.get(key,0)*100/max(total,1),1)}
            for key,text in model.STATUSES]})
    if allowed(user,'clients.view'):
        card('Active clients', Client.objects.filter(is_active=True).count(), 'Customer portfolio','client-list')
    if allowed(user,'estimates.view'):
        card('Open estimates', Estimate.objects.filter(status__in=['draft','sent','changes_requested']).count(), 'Drafts and active proposals','estimate-list')
        pipeline('Estimates',Estimate)
        card('Invoices',Invoice.objects.exclude(status='void').count(),'Commercial documents, not receivables','invoice-readonly-list')
        pipeline('Invoices',Invoice)
    if allowed(user,'contracts.view'):
        card('Signed contracts',Contract.objects.filter(status='signed').count(),'Executed agreements','contract-list')
        pipeline('Contracts',Contract)
        context['recent_contracts']=Contract.objects.select_related('client').order_by('-created_at')[:5]
    if allowed(user,'billing.view') and allowed(user,'billing.view_financial_information'):
        decimal = DecimalField(max_digits=18,decimal_places=2)
        zero=Value(Decimal('0.00'),output_field=decimal)
        # Correlated subqueries avoid multiplying payment and refund rows in joined totals.
        paid=BillingPayment.objects.filter(account_id=OuterRef('pk'),status='confirmed').order_by().values('account_id').annotate(v=Sum('amount')).values('v')
        refunds=BillingRefund.objects.filter(payment__account_id=OuterRef('pk'),status='succeeded').order_by().values('payment__account_id').annotate(v=Sum('amount')).values('v')
        accounts=BillingAccount.objects.annotate(paid=Coalesce(Subquery(paid,output_field=decimal),zero),refunded=Coalesce(Subquery(refunds,output_field=decimal),zero)).annotate(outstanding=Greatest(zero,F('agreed_total')-F('paid')+F('refunded')))
        # Aggregate result aliases must differ from the queryset annotations.
        # Reusing paid/refunded/outstanding can omit the inner SQL projections.
        sums=accounts.aggregate(
            total_paid=Sum('paid'),
            total_refunded=Sum('refunded'),
            total_outstanding=Sum('outstanding'),
        )
        net=(sums['total_paid'] or Decimal('0'))-(sums['total_refunded'] or Decimal('0'))
        card('Net collected',net,'Confirmed payments less refunds','billing-list',True)
        card('Outstanding balance',sums['total_outstanding'] or Decimal('0'),'Remaining contractual balances','billing-list',True)
        ipaid=BillingPayment.objects.filter(installment_id=OuterRef('pk'),status='confirmed').order_by().values('installment_id').annotate(v=Sum('amount')).values('v')
        irefund=BillingRefund.objects.filter(payment__installment_id=OuterRef('pk'),status='succeeded').order_by().values('payment__installment_id').annotate(v=Sum('amount')).values('v')
        pending=BillingInstallment.objects.annotate(received=Coalesce(Subquery(ipaid,output_field=decimal),zero)-Coalesce(Subquery(irefund,output_field=decimal),zero)).annotate(outstanding=Greatest(zero,F('amount')-F('received'))).filter(outstanding__gt=0)
        overdue=pending.filter(due_date__lt=today)
        card('Overdue installments',overdue.count(),'Unpaid past the scheduled date','billing-list')
        context['due_payments']=pending.filter(due_date__lte=today+timedelta(days=7)).select_related('account__contract__client').order_by('due_date')[:8]
        context['recent_payments']=BillingPayment.objects.filter(status='confirmed').select_related('account__contract__client').order_by('-confirmed_at')[:6]
        # Seven local calendar days, gross receipts, not projected sales.
        dates=[today-timedelta(days=n) for n in range(6,-1,-1)]
        values=dict(BillingPayment.objects.filter(status='confirmed',confirmed_at__date__gte=dates[0],confirmed_at__date__lte=today).annotate(day=TruncDate('confirmed_at')).order_by().values_list('day').annotate(v=Sum('amount')))
        maximum=max([Decimal('0.01'),*values.values()])
        context['trend']=[{'date':day,'amount':values.get(day,Decimal('0')),'pct':round(values.get(day,Decimal('0'))*100/maximum,1)} for day in dates]
        context['financial']=True
    if allowed(user,'reviews.view'):
        card('Review requests sent',ReviewRequest.objects.filter(status='sent').count(),'SMTP accepted; not a count of published reviews','review-requests')
    return render(request,'dashboard/index.html',context)


def health_check(request):
    database_status = "ok"

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1;")
            cursor.fetchone()
    except Exception:
        database_status = "error"

    status_code = (
        200
        if database_status == "ok"
        else 503
    )

    return JsonResponse(
        {
            "status": (
                "ok"
                if status_code == 200
                else "error"
            ),
            "service":
                "Pro Legacy Management System",
            "database":
                database_status,
            "timestamp":
                timezone.now().isoformat(),
        },
        status=status_code,
    )

@login_required
def company_brand_logo(request):
    from django.http import HttpResponse
    from apps.settings_app.models import CompanyProfile
    from apps.contracts.services import _image_data_uri
    import base64
    company = CompanyProfile.objects.order_by('pk').first()
    data = _image_data_uri(company.logo, 240) if company and company.logo else ''
    if data:
        response = HttpResponse(base64.b64decode(data.split(',', 1)[1]), content_type='image/png')
    else:
        response = HttpResponse('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><path fill="#c5a059" d="M8 47L50 9l42 38H79L50 21 21 47zM22 51h56v35H22z"/></svg>', content_type='image/svg+xml')
    response['Cache-Control'] = 'private, max-age=300'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@login_required
def appointments(request):
    return render(request, 'reviews/appointments.html')
