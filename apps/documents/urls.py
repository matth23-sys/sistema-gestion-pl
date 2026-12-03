from django.urls import path
from . import views

urlpatterns = [
    path('<int:pk>/download/', views.document_download, name='document-download'),
    path('<int:pk>/delete/', views.document_delete, name='document-delete'),
    path('<int:pk>/preview/', views.photo_preview, name='document-photo-preview'),
]
