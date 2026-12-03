from django.urls import path
from . import views
urlpatterns = [
    path('',views.billing_list,name='billing-list'),
    path('new/',views.billing_create,name='billing-create'),
    path('stripe/webhook/',views.stripe_webhook,name='billing-stripe-webhook'),
    path('checkout-result/<str:result>/',views.checkout_result,name='billing-checkout-result'),
    path('pay/<str:token>/', views.billing_public_pay, name='billing-public-pay'),
    path('<int:pk>/',views.billing_detail,name='billing-detail'),
    path('<int:pk>/payment/',views.billing_payment,name='billing-payment'),
    path('<int:pk>/stripe/<int:installment_id>/',views.billing_stripe_checkout,name='billing-stripe-checkout'),
    path('<int:pk>/initial-reminder/',views.billing_send_initial,name='billing-initial-reminder'),
    path('<int:pk>/remind/<int:installment_id>/',views.billing_remind,name='billing-remind'),
    path('<int:pk>/refund/<int:payment_id>/',views.billing_refund,name='billing-refund'),
    path('<int:pk>/receipt/<int:payment_id>/',views.billing_receipt,name='billing-receipt'),
    path('<int:pk>/evidence/<int:payment_id>/',views.billing_payment_proof,name='billing-payment-proof'),
    path('<int:pk>/adjust/',views.billing_adjust,name='billing-adjust'),
    path('<int:pk>/amounts/',views.billing_amounts_edit,name='billing-amounts-edit'),
    path('<int:pk>/due/',views.billing_due_edit,name='billing-due-edit'),
    path('<int:pk>/financing/',views.billing_financing,name='billing-financing'),
    path('<int:pk>/financing/installment/',views.billing_financing_installment,name='billing-financing-installment'),
    path('<int:pk>/financing/installment/<int:installment_id>/paid/',views.billing_financing_mark_paid,name='billing-financing-mark-paid'),
]
