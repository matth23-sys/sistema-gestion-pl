from django.urls import path
from . import views
from .invoice_conversion import contract_from_invoice
urlpatterns = [
    path('',views.contract_list,name='contract-list'),
    path('new/',views.contract_edit,name='contract-create'),
    path('from-invoice/<int:invoice_id>/',contract_from_invoice,name='contract-from-invoice'),
    path('<int:pk>/send-preview/',views.contract_send_preview,name='contract-send-preview'),
    path('<int:pk>/preview/',views.contract_preview_pdf,name='contract-preview'),
    path('<int:pk>/photos/upload/',views.contract_photo_upload,name='contract-photo-upload'),
    path('<int:pk>/photos/import/',views.contract_photo_import,name='contract-photo-import'),
    path('<int:pk>/photos/<int:photo_id>/delete/',views.contract_photo_delete,name='contract-photo-delete'),
    path('<int:pk>/photos/<int:photo_id>/',views.contract_photo_view,name='contract-photo-view'),
    path('from-estimate/<int:estimate_id>/',views.contract_from_estimate,name='contract-from-estimate'),
    path('<int:pk>/',views.contract_detail,name='contract-detail'),
    path('<int:pk>/edit/',views.contract_edit,name='contract-edit'),
    path('<int:pk>/cancel/',views.contract_cancel,name='contract-cancel'),
    path('<int:pk>/send/',views.contract_send,name='contract-send'),
    path('<int:pk>/pdf/<int:version_id>/',views.contract_pdf,name='contract-pdf'),
    path('<int:pk>/reopen/',views.contract_reopen,name='contract-reopen'),
    path('review/<str:token>/',views.contract_public_review,name='contract-public-review'),
    path('review/<str:token>/pdf/',views.contract_public_pdf,name='contract-public-pdf'),
]
