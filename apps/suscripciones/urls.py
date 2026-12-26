from django.urls import path

from . import views

app_name = 'suscripciones'

urlpatterns = [
    path('pagar/', views.PagarSuscripcionView.as_view(), name='pagar'),
    path('api/conciliar-bdv/', views.api_conciliar_pago_bdv, name='api_conciliar_bdv'),
    path('api/reportar-manual/', views.api_reportar_pago_manual, name='api_reportar_manual'),
]
