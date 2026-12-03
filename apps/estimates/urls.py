from django.urls import path
from . import views
urlpatterns = [
    path('', views.estimate_list, name='estimate-list'),
    path('review/<str:token>/', views.public_estimate_review, name='estimate-public-review'),
    path('review/<str:token>/pdf/', views.public_estimate_pdf, name='estimate-public-pdf'),
    path('new/', views.estimate_edit, name='estimate-create'),
    path('properties/', views.client_properties, name='estimate-properties'),
    path('<int:pk>/', views.estimate_detail, name='estimate-detail'),
    path('<int:pk>/edit/', views.estimate_edit, name='estimate-edit'),
    path('<int:pk>/pdf/', views.estimate_pdf, name='estimate-pdf'),
    path('<int:pk>/reopen/', views.estimate_reopen, name='estimate-reopen'),
    path('<int:pk>/send/', views.estimate_send, name='estimate-send'),
    path('<int:pk>/files/', views.estimate_file_upload, name='estimate-file-upload'),
]
