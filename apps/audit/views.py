from django.shortcuts import render
from apps.accounts.access import requires_permission
from .models import ActivityEvent


@requires_permission('audit.view')
def activity_list(request):
    from django.core.exceptions import PermissionDenied
    if not request.user.is_superuser:
        raise PermissionDenied()
    from django.core.paginator import Paginator
    query = request.GET.get('q', '').strip()[:100]
    events = ActivityEvent.objects.select_related('actor')
    if query:
        events = events.filter(action__icontains=query)
    return render(request, 'audit/list.html', {'page': Paginator(events, 50).get_page(request.GET.get('page')), 'query': query})
