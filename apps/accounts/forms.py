from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm
from django.core.exceptions import ValidationError
from .models import Role

User = get_user_model()


class UserCreateForm(UserCreationForm):
    class Meta:
        model = User
        fields = ('username', 'first_name', 'last_name', 'email', 'phone', 'role', 'is_active')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['role'].queryset = Role.objects.filter(is_active=True)


class UserEditForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ('username', 'first_name', 'last_name', 'email', 'phone', 'role', 'is_active')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['role'].queryset = Role.objects.filter(is_active=True) | Role.objects.filter(pk=self.instance.role_id)


class RoleForm(forms.ModelForm):
    class Meta:
        model = Role
        fields = ('name', 'description', 'is_active')



class CorporateLoginForm(AuthenticationForm):

    def clean(self):
        submitted = self.cleaned_data.get("username", "").strip()

        if "@" in submitted:
            matches = list(User.objects.filter(email__iexact=submitted).only('username')[:2])
            if len(matches) > 1:
                raise self.get_invalid_login_error()
            if matches:
                self.cleaned_data["username"] = matches[0].username

        return super().clean()
