from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect
from apps.accounts.access import requires_permission
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.views.decorators.http import require_POST
from apps.audit.services import record
from .models import EstimateDocument

@requires_permission('estimates.download')
def document_download(request,pk):
    doc=get_object_or_404(EstimateDocument.objects.select_related('estimate'),pk=pk)
    if not doc.file:raise Http404
    record('documents.downloaded',request=request,target=doc.estimate,summary=doc.original_name)
    return FileResponse(doc.file.open('rb'),as_attachment=True,filename=doc.original_name,content_type='application/octet-stream',headers={'X-Content-Type-Options':'nosniff','Cache-Control':'private, no-store'})


@requires_permission('estimates.download')
def photo_preview(request, pk):
    """Authenticated inline preview for normalized work photographs."""
    doc = get_object_or_404(EstimateDocument, pk=pk, kind='photo')
    if not doc.file:
        raise Http404
    return FileResponse(doc.file.open('rb'), content_type='image/jpeg',
        headers={'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'private, no-store'})


@require_POST
@requires_permission('estimates.edit')
def document_delete(request, pk):
    """Only user-uploaded images/legacy attachments; PDFs are immutable versions."""
    doc = get_object_or_404(EstimateDocument.objects.select_related('estimate'), pk=pk)
    estimate = doc.estimate
    if estimate.status != 'draft':
        raise PermissionDenied('Only draft estimate uploads may be removed.')
    if doc.kind not in ('photo', 'attachment'):
        raise PermissionDenied('Generated PDFs are retained as audit history.')
    stored = doc.file
    doc.delete()
    if stored:
        stored.delete(save=False)
    record('documents.deleted', request=request, target=estimate, summary=f'Removed {doc.kind} document {pk}')
    messages.success(request, 'Uploaded file deleted.')
    return redirect('estimate-detail', pk=estimate.pk)
