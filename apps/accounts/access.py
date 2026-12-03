from functools import wraps
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.utils.decorators import method_decorator
from .models import RolePermission


def allowed(user, code):
    if not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    if not user.role_id or not user.role.is_active:
        return False
    return RolePermission.objects.filter(
        role_id=user.role_id, permission__code=code
    ).exists()


def requires_permission(code):
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not allowed(request.user, code):
                from apps.audit.services import record
                record('auth.permission_denied', request=request, summary=code, success=False)
                raise PermissionDenied('Insufficient permissions.')
            return view(request, *args, **kwargs)
        return wrapped
    return decorator


def permission_required_mixin(code):
    return method_decorator(requires_permission(code), name='dispatch')
