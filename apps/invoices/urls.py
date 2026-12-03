from django.urls import path
from . import views
from .contract_conversion import invoice_from_contract
urlpatterns = [
    path('from-contract/<int:contract_id>/',invoice_from_contract,name='invoice-from-contract'),
    path('',views.invoice_list,name='invoice-readonly-list'),
    path('review/<str:token>/',views.invoice_public_review,name='invoice-public-review'),
    path('review/<str:token>/pdf/',views.invoice_public_pdf,name='invoice-public-pdf'),
    path('new/',views.invoice_edit,name='invoice-create'),
    path('<int:pk>/',views.invoice_detail,name='invoice-readonly-detail'),
    path('<int:pk>/pdf/',views.invoice_pdf,name='invoice-pdf'),
    path('<int:pk>/send/',views.invoice_send,name='invoice-send'),
    path('<int:pk>/reopen/',views.invoice_reopen,name='invoice-reopen'),
    path('<int:pk>/edit/',views.invoice_edit,name='invoice-edit'),
    path('<int:pk>/photo/<int:photo_id>/',views.invoice_photo_thumbnail,name='invoice-photo-thumbnail'),
    path('<int:pk>/manual-photo/<int:photo_id>/',views.invoice_manual_photo,name='invoice-manual-photo'),
    path('<int:pk>/photos/upload/',views.invoice_photo_upload,name='invoice-photo-upload'),
    path('<int:pk>/photos/<int:photo_id>/delete/',views.invoice_photo_delete,name='invoice-photo-delete'),
]
