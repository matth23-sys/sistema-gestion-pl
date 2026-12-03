from django.urls import path
from . import views

urlpatterns = [
    path('users/', views.users_list, name='users-list'),
    path('users/new/', views.user_create, name='users-create'),
    path('users/<int:pk>/edit/', views.user_edit, name='users-edit'),
    path('users/<int:pk>/toggle/', views.user_toggle, name='users-toggle'),
    path('roles/', views.roles_list, name='roles-list'),
    path('roles/new/', views.role_create, name='roles-create'),
    path('roles/<int:pk>/edit/', views.role_edit, name='roles-edit'),
    path('roles/<int:pk>/permissions/', views.permission_matrix, name='roles-permissions'),
    path('roles/<int:pk>/toggle/', views.role_toggle, name='roles-toggle'),
]
