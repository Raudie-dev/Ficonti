from django.conf import settings
from django.contrib.auth import logout
from django.http import JsonResponse
from django.shortcuts import redirect


class SingleSessionMiddleware:
    """
    Cierra automáticamente la sesión anterior cuando el usuario inicia sesión
    en otro navegador o dispositivo.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if hasattr(request, 'user') and request.user.is_authenticated:
            active_key = getattr(request.user, 'session_key', None)
            current_key = request.session.session_key
            if active_key and current_key != active_key:
                logout(request)
                es_ajax = (
                    request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                    or 'application/json' in request.headers.get('Accept', '')
                )
                if es_ajax:
                    return JsonResponse(
                        {'activa': False, 'motivo': 'otra_sesion'},
                        status=401,
                    )
                return redirect(settings.LOGIN_URL)

        return self.get_response(request)
