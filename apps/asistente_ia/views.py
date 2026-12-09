import json
import re

from django.conf import settings
from django.http import JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import TemplateView

from apps.core.mixins import ContadorRequiredMixin, SuscripcionRequeridaMixin
from apps.empresas.context_processors import obtener_empresa_activa
from apps.empresas.models import Empresa

from .models import ConversacionIA, MensajeIA
from .rag import recuperar_contexto_rag
from .services import DeepSeekError, construir_mensajes_deepseek, stream_deepseek_chat
from .ui_tools import detectar_ui_widgets


def _sse_event(event_name: str, data: dict) -> str:
    return f'event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n'


class AsistenteIndexView(ContadorRequiredMixin, SuscripcionRequeridaMixin, TemplateView):
    template_name = 'asistente_ia/index.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        empresa_activa = obtener_empresa_activa(self.request)

        conversaciones = list(
            ConversacionIA.objects.filter(usuario=user)
            .select_related('empresa')[:30]
        )

        chat_id = self.request.GET.get('chat')
        conversacion_activa = None
        mensajes_activos = []
        if chat_id:
            conversacion_activa = ConversacionIA.objects.filter(
                pk=chat_id, usuario=user
            ).select_related('empresa').first()
            if conversacion_activa:
                mensajes_activos = list(conversacion_activa.mensajes.all())

        # Empresa inicial para el selector de contexto
        empresa_contexto_id = ''
        if conversacion_activa is not None:
            empresa_contexto_id = str(conversacion_activa.empresa_id) if conversacion_activa.empresa_id else ''
        elif empresa_activa is not None:
            empresa_contexto_id = str(empresa_activa.pk)

        ctx.update({
            'conversaciones': conversaciones,
            'conversacion_activa': conversacion_activa,
            'mensajes_activos': mensajes_activos,
            'empresa_contexto_id': empresa_contexto_id,
            'deepseek_configurado': bool(getattr(settings, 'DEEPSEEK_API_KEY', '')),
            'deepseek_model': getattr(settings, 'DEEPSEEK_MODEL', 'deepseek-chat'),
        })
        return ctx


def _verificar_acceso_api(request):
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Sesión expirada. Inicia sesión nuevamente.'}, status=401)
    if not getattr(request.user, 'suscripcion_activa', False):
        return JsonResponse({'error': 'Tu suscripción no está activa.'}, status=403)
    return None


@require_POST
def api_chat_stream(request):
    """Endpoint SSE que ejecuta RAG + DeepSeek en streaming y persiste la conversación."""
    err = _verificar_acceso_api(request)
    if err is not None:
        return err

    try:
        body = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Solicitud JSON inválida.'}, status=400)

    pregunta = (body.get('mensaje') or '').strip()
    if not pregunta:
        return JsonResponse({'error': 'Escribe una pregunta para continuar.'}, status=400)

    raw_emp_id = body.get('empresa_id')
    empresa = None
    if raw_emp_id not in (None, '', 'todas'):
        try:
            emp_pk = int(raw_emp_id)
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Empresa inválida.'}, status=400)
        empresa = Empresa.objects.filter(pk=emp_pk, usuario=request.user).first()
        if empresa is None:
            return JsonResponse({'error': 'No tienes acceso a esa empresa.'}, status=404)

    conv_id = body.get('conversacion_id')
    conversacion = None
    if conv_id:
        conversacion = ConversacionIA.objects.filter(pk=conv_id, usuario=request.user).first()

    if conversacion is None:
        pregunta_limpia = re.sub(r'^\[Módulo actual:[^\]]+\]\s*', '', pregunta).strip()
        titulo_auto = pregunta_limpia[:58].strip() + ('...' if len(pregunta_limpia) > 58 else '')
        conversacion = ConversacionIA.objects.create(
            usuario=request.user,
            empresa=empresa,
            titulo=titulo_auto or 'Nueva conversación',
        )
    elif conversacion.empresa_id != (empresa.pk if empresa else None):
        conversacion.empresa = empresa
        conversacion.save(update_fields=['empresa', 'actualizado'])

    # Historial previo antes de guardar el mensaje actual
    historial = [
        {'role': m.rol, 'content': m.contenido}
        for m in conversacion.mensajes.order_by('creado', 'id')
    ]

    MensajeIA.objects.create(
        conversacion=conversacion,
        rol='user',
        contenido=pregunta,
    )

    contexto_rag, fuentes = recuperar_contexto_rag(
        request.user,
        pregunta,
        empresa_id=empresa.pk if empresa else None,
    )
    ui_widgets = detectar_ui_widgets(pregunta)
    mensajes_ds = construir_mensajes_deepseek(pregunta, contexto_rag, historial=historial, ui_widgets=ui_widgets)

    def event_stream():
        yield _sse_event('meta', {
            'conversacion_id': conversacion.pk,
            'titulo': conversacion.titulo,
            'empresa_id': empresa.pk if empresa else None,
            'empresa_nombre': empresa.nombre if empresa else 'Todas las empresas',
            'fuentes': fuentes,
            'ui_widgets': ui_widgets,
        })

        acumulado: list[str] = []
        try:
            for token in stream_deepseek_chat(mensajes_ds):
                acumulado.append(token)
                yield _sse_event('delta', {'text': token})
        except DeepSeekError as exc:
            yield _sse_event('error', {'error': str(exc)})
            return
        except Exception:
            yield _sse_event('error', {'error': 'Error inesperado al generar la respuesta.'})
            return

        respuesta_completa = ''.join(acumulado).strip()
        if respuesta_completa:
            msg_ai = MensajeIA.objects.create(
                conversacion=conversacion,
                rol='assistant',
                contenido=respuesta_completa,
                fuentes=fuentes,
                ui_widgets=ui_widgets,
            )
            conversacion.save(update_fields=['actualizado'])
            yield _sse_event('done', {
                'mensaje_id': msg_ai.pk,
                'conversacion_id': conversacion.pk,
            })
        else:
            yield _sse_event('error', {'error': 'DeepSeek devolvió una respuesta vacía.'})

    resp = StreamingHttpResponse(event_stream(), content_type='text/event-stream; charset=utf-8')
    resp['Cache-Control'] = 'no-cache'
    resp['X-Accel-Buffering'] = 'no'
    return resp


@require_GET
def api_conversacion_detalle(request, pk):
    """Devuelve los mensajes y metadatos de una conversación en JSON."""
    err = _verificar_acceso_api(request)
    if err is not None:
        return err

    conv = get_object_or_404(ConversacionIA, pk=pk, usuario=request.user)
    mensajes = [
        {
            'id': m.pk,
            'rol': m.rol,
            'contenido': m.contenido,
            'fuentes': m.fuentes or [],
            'ui_widgets': m.ui_widgets or [],
            'creado': m.creado.strftime('%H:%M'),
        }
        for m in conv.mensajes.all()
    ]
    return JsonResponse({
        'id': conv.pk,
        'titulo': conv.titulo,
        'empresa_id': conv.empresa_id,
        'mensajes': mensajes,
    })


@require_POST
def api_conversacion_eliminar(request, pk):
    """Elimina una conversación del usuario."""
    err = _verificar_acceso_api(request)
    if err is not None:
        return err

    conv = get_object_or_404(ConversacionIA, pk=pk, usuario=request.user)
    conv.delete()
    return JsonResponse({'ok': True})
