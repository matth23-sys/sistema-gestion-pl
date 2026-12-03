from .access import allowed


def administration_permissions(request):
    if not request.user.is_authenticated:
        return {'admin_access': {}}
    codes = ('users.view', 'users.create', 'users.edit', 'users.deactivate', 'roles.view', 'roles.create', 'roles.edit', 'roles.deactivate', 'audit.view', 'reviews.view', 'settings.view', 'settings.edit', 'settings.manage_stripe')
    return {'admin_access': {code.replace('.', '_'): allowed(request.user, code) for code in codes}}


def commercial_permissions(request):
    if not request.user.is_authenticated:
        return {"commercial_access": {}}
    return {"commercial_access": {"clients_view": allowed(request.user, "clients.view"), "estimates_view": allowed(request.user, "estimates.view"), "contracts_view": allowed(request.user, "contracts.view")}}


def billing_permissions(request):
    if not request.user.is_authenticated:
        return {'billing_access': {'billing_view': False}}
    return {'billing_access': {'billing_view': allowed(request.user, 'billing.view')}}
