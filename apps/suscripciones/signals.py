from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import ConfiguracionPago, Suscripcion


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def crear_suscripcion(sender, instance, created, **kwargs):
    """Todo contador nuevo arranca con los días de prueba configurados (15 por defecto)."""
    if created:
        sus, recien_creada = Suscripcion.objects.get_or_create(usuario=instance)
        if recien_creada:
            dias = ConfiguracionPago.obtener().dias_prueba_gratuita
            sus.activar_prueba(dias=dias)
