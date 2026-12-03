from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from apps.audit.services import record
from .access import requires_permission, allowed
from .forms import UserCreateForm, UserEditForm, RoleForm
from .models import Role, RolePermission, Permission
from .permissions import PERMISSION_REGISTRY

User = get_user_model()


@requires_permission('users.view')
def users_list(request):
    query = request.GET.get('q', '').strip()[:100]
    users = User.objects.select_related('role').order_by('username')
    if query:
        from django.db.models import Q
        users = users.filter(Q(username__icontains=query) | Q(email__icontains=query) | Q(first_name__icontains=query) | Q(last_name__icontains=query))
    return render(request, 'accounts/users_list.html', {'users': users, 'query': query})


@requires_permission('users.create')
def user_create(request):
    form = UserCreateForm(request.POST or None)
    if not allowed(request.user, 'roles.edit'):
        form.fields.pop('role', None)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            obj = form.save()
            record('users.create', request=request, target=obj, summary='Created user')
        messages.success(request, 'User created.')
        return redirect('users-list')
    return render(request, 'admin_core/form.html', {'form': form, 'heading': 'Create User', 'return_url': 'users-list'})


@requires_permission('users.edit')
def user_edit(request, pk):
    obj = get_object_or_404(User, pk=pk)
    if obj.is_superuser and not request.user.is_superuser:
        raise PermissionDenied('Protected account.')
    data = request.POST
    if request.method == 'POST' and not allowed(request.user, 'users.deactivate'):
        data = data.copy()
        data['is_active'] = 'on' if obj.is_active else ''
    form = UserEditForm(data if request.method == 'POST' else None, request.FILES or None, instance=obj)
    if not allowed(request.user, 'users.deactivate'):
        form.fields.pop('is_active', None)
    if not allowed(request.user, 'roles.edit') or obj.pk == request.user.pk:
        form.fields.pop('role', None)
    if obj.pk == request.user.pk:
        form.fields.pop('email', None)  # Use verified My Profile flow for self email changes.
    if request.method == 'POST' and form.is_valid():
        original_role = obj.role_id
        original_active = obj.is_active
        with transaction.atomic():
            updated = form.save(commit=False)
            if not allowed(request.user, 'users.deactivate'):
                updated.is_active = original_active
            if updated.pk == request.user.pk and not updated.is_active:
                form.add_error(None, 'You cannot deactivate your own account.')
            else:
                updated.save()
                record('users.edit', request=request, target=updated, metadata={'role_changed': original_role != updated.role_id, 'active_changed': original_active != updated.is_active})
                messages.success(request, 'User updated.')
                return redirect('users-list')
    return render(request, 'admin_core/form.html', {'form': form, 'heading': 'Edit User', 'return_url': 'users-list'})


@require_POST
@requires_permission('users.deactivate')
def user_toggle(request, pk):
    obj = get_object_or_404(User, pk=pk)
    if obj.pk == request.user.pk or obj.is_superuser:
        raise PermissionDenied('Protected account.')
    obj.is_active = not obj.is_active
    obj.save(update_fields=['is_active', 'updated_at'])
    record('users.activation', request=request, target=obj, metadata={'is_active': obj.is_active})
    messages.success(request, 'User status updated.')
    return redirect('users-list')


@requires_permission('roles.view')
def roles_list(request):
    return render(request, 'accounts/roles_list.html', {'roles': Role.objects.all().order_by('name')})


@requires_permission('roles.create')
def role_create(request):
    form = RoleForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            obj = form.save()
            record('roles.create', request=request, target=obj)
        return redirect('roles-list')
    return render(request, 'admin_core/form.html', {'form': form, 'heading': 'Create Role', 'return_url': 'roles-list'})


@requires_permission('roles.edit')
def role_edit(request, pk):
    obj = get_object_or_404(Role, pk=pk)
    form = RoleForm(request.POST or None, instance=obj)
    if not allowed(request.user, 'roles.deactivate') or obj.users.filter(pk=request.user.pk).exists():
        form.fields.pop('is_active', None)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            form.save()
            record('roles.edit', request=request, target=obj)
        return redirect('roles-list')
    return render(request, 'admin_core/form.html', {'form': form, 'heading': 'Edit Role', 'return_url': 'roles-list'})


@requires_permission('roles.edit')
def permission_matrix(request, pk):
    role = get_object_or_404(Role, pk=pk)
    if not request.user.is_superuser and request.user.role_id == role.pk:
        raise PermissionDenied('Cannot change permissions of your own role.')
    permissions = list(Permission.objects.order_by('module', 'action'))
    if request.method == 'POST':
        selected = set(request.POST.getlist('permissions'))
        valid_codes = set(Permission.objects.values_list('code', flat=True))
        if not selected.issubset(valid_codes):
            raise PermissionDenied('Invalid permission code.')
        with transaction.atomic():
            RolePermission.objects.filter(role=role).exclude(permission__code__in=selected).delete()
            assigned = set(RolePermission.objects.filter(role=role).values_list('permission__code', flat=True))
            ids = list(Permission.objects.filter(code__in=selected - assigned))
            RolePermission.objects.bulk_create([RolePermission(role=role, permission=p) for p in ids], ignore_conflicts=True)
            record('roles.permissions_update', request=request, target=role, metadata={'permissions': sorted(selected)})
        messages.success(request, 'Permission matrix updated.')
        return redirect('roles-list')
    assigned = set(RolePermission.objects.filter(role=role).values_list('permission__code', flat=True))
    return render(request, 'accounts/matrix.html', {'role': role, 'permissions': permissions, 'assigned': assigned})


@require_POST
@requires_permission('roles.deactivate')
def role_toggle(request, pk):
    role = get_object_or_404(Role, pk=pk)
    if role.users.filter(is_superuser=True).exists() or request.user.role_id == role.pk:
        raise PermissionDenied('Role assigned to privileged account.')
    role.is_active = not role.is_active
    role.save(update_fields=['is_active', 'updated_at'])
    record('roles.activation', request=request, target=role, metadata={'is_active': role.is_active})
    return redirect('roles-list')
