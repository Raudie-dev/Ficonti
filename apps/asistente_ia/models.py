import json

from django.conf import settings
from django.db import models

from apps.empresas.models import Empresa


class ConversacionIA(models.Model):
    """Sesión de chat del contador con el Asistente IA."""

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='conversaciones_ia',
    )
    empresa = models.ForeignKey(
        Empresa,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='conversaciones_ia',
    )
    titulo = models.CharField(max_length=160, default='Nueva conversación')
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'asistente_ia_conversacion'
        ordering = ['-actualizado']

    def __str__(self):
        return f'{self.titulo} ({self.usuario})'


class MensajeIA(models.Model):
    """Mensaje individual dentro de una conversación con el Asistente IA."""

    ROLES = [
        ('user', 'Usuario'),
        ('assistant', 'Asistente'),
    ]

    conversacion = models.ForeignKey(
        ConversacionIA,
        on_delete=models.CASCADE,
        related_name='mensajes',
    )
    rol = models.CharField(max_length=12, choices=ROLES)
    contenido = models.TextField()
    fuentes = models.JSONField(default=list, blank=True)
    ui_widgets = models.JSONField(default=list, blank=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'asistente_ia_mensaje'
        ordering = ['creado', 'id']

    @property
    def ui_widgets_json(self):
        return json.dumps(self.ui_widgets or [], ensure_ascii=False)

    def __str__(self):
        return f'{self.rol}: {self.contenido[:40]}'
