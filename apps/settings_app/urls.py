from django.urls import path
from . import views

urlpatterns = [
    path('', views.settings_home, name='settings-home'),
    path('<str:section>/edit/', views.edit_settings, name='settings-edit'),
    path('state/<str:state>/edit/', views.edit_settings, {'section': 'state'}, name='settings-state-edit'),
    path('smtp/test/', views.smtp_test, name='settings-smtp-test'),
    path('private/<str:kind>/<int:pk>/', views.private_settings_file, name='settings-private-file'),
]
