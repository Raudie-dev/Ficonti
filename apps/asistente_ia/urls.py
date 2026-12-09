from django.urls import path

from . import views

app_name = 'asistente_ia'

urlpatterns = [
    path('', views.AsistenteIndexView.as_view(), name='index'),
    path('api/chat/', views.api_chat_stream, name='api_chat'),
    path('api/conversacion/<int:pk>/', views.api_conversacion_detalle, name='api_conversacion_detalle'),
    path('api/conversacion/<int:pk>/eliminar/', views.api_conversacion_eliminar, name='api_conversacion_eliminar'),
]
