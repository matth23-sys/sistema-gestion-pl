from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, render, redirect
from django.core.paginator import Paginator
from apps.accounts.access import requires_permission, allowed
from apps.audit.services import record
from apps.audit.models import ActivityEvent
from .models import Client
from .forms import ClientForm, PropertyFormSet

@requires_permission('clients.view')
def client_list(request):
    search = request.GET.get('q','').strip()
    clients = Client.objects.all()
    if search:
        clients = clients.filter(Q(first_name__icontains=search)|Q(last_name__icontains=search)|Q(company_name__icontains=search)|Q(phone__icontains=search)|Q(email__icontains=search))
    kind = request.GET.get('type','')
    if kind in ('residential','commercial'): clients = clients.filter(customer_type=kind)
    return render(request,'clients/list.html',{'page':Paginator(clients,20).get_page(request.GET.get('page')),'search':search,'kind':kind,'can_create':allowed(request.user,'clients.create')})

@requires_permission('clients.view')
def client_detail(request, pk):
    client = get_object_or_404(Client,pk=pk)
    tab = request.GET.get('tab','overview')
    if tab not in ('overview','documents','activity'):tab='overview'
    context={'client':client,'tab':tab,'can_edit':allowed(request.user,'clients.edit'),'can_estimate':allowed(request.user,'estimates.create')}
    if tab == 'documents':
        if not allowed(request.user,'estimates.view'):
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied
        from apps.documents.models import EstimateDocument
        context['documents']=EstimateDocument.objects.filter(estimate__client=client).select_related('estimate')
    elif tab == 'activity':
        if not allowed(request.user,'audit.view'):
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied
        context['events']=ActivityEvent.objects.filter(target_type='clients.client',target_id=str(client.pk))[:100]
    else:
        context['properties']=client.properties.all()
        context['estimates']=client.estimates.all()[:10] if allowed(request.user,'estimates.view') else []
    return render(request,'clients/detail.html',context)

def client_edit(request, pk=None):
    permission = 'clients.edit' if pk else 'clients.create'
    @requires_permission(permission)
    def handle(request):
        client=get_object_or_404(Client,pk=pk) if pk else Client()
        form=ClientForm(request.POST or None,instance=client)
        formset=PropertyFormSet(request.POST or None,instance=client,prefix='properties')
        if request.method=='POST' and form.is_valid() and formset.is_valid():
            with transaction.atomic():
                obj=form.save(commit=False)
                if not obj.pk:obj.created_by=request.user
                obj.save()
                formset.instance=obj
                formset.save()
                record('clients.updated' if pk else 'clients.created',request=request,target=obj,summary=obj.display_name)
            messages.success(request,'Client saved.')
            return redirect('client-detail',pk=obj.pk)
        return render(request,'clients/form.html',{'form':form,'formset':formset,'client':client if pk else None})
    return handle(request)
