from django.urls import path

from . import views

app_name = 'usuarios'

urlpatterns = [
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('verificar-sesion/', views.verificar_sesion_view, name='verificar_sesion'),
    path('registro/', views.registro_view, name='registro'),
    path('api/verificar-usuario/', views.verificar_usuario_view, name='verificar_usuario'),
    path('recuperar-clave/', views.recuperar_view, name='recuperar'),
    path('recuperar-clave/<uidb64>/<token>/', views.restablecer_clave_view, name='restablecer_clave'),
    path('mi-cuenta/', views.mi_cuenta_view, name='mi_cuenta'),
]
