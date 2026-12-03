import logging
from .models import ActivityEvent

logger = logging.getLogger(__name__)


def record(action, *, request=None, actor=None, target=None, summary='', metadata=None, success=True):
    # Suppress routine events; keep financial, access and contractual evidence.
    if success and action in {'auth.logout', 'estimates.pdf_generated'}:
        return None
    if request is not None:
        actor = actor or (request.user if request.user.is_authenticated else None)
    ip = request.META.get('REMOTE_ADDR') if request is not None else None
    return ActivityEvent.objects.create(
        action=action, actor=actor,
        target_type=target._meta.label_lower if target is not None else '',
        target_id=str(target.pk) if target is not None else '',
        summary=summary[:400], metadata=metadata or {}, success=success,
        ip_address=ip if ip and len(ip) <= 45 else None,
    )
