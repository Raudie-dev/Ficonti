from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.dispatch import receiver

from .models import Usuario


@receiver(user_logged_in)
def registrar_sesion_unica(sender, request, user, **kwargs):
    """Guarda la clave de sesión más reciente para invalidar sesiones previas."""
    if request is None or not hasattr(request, 'session'):
        return
    if not request.session.session_key:
        request.session.save()
    session_key = request.session.session_key
    Usuario.objects.filter(pk=user.pk).update(session_key=session_key)
    user.session_key = session_key


@receiver(user_logged_out)
def limpiar_sesion_unica(sender, request, user, **kwargs):
    """Limpia la clave de sesión solo si coincide con la sesión que se cierra."""
    if user is None or request is None or not hasattr(request, 'session'):
        return
    session_key = request.session.session_key
    if session_key:
        Usuario.objects.filter(pk=user.pk, session_key=session_key).update(session_key=None)
