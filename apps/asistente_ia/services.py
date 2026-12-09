"""
Cliente HTTP para la API de DeepSeek (compatible con OpenAI Chat Completions).

Lee la clave, el modelo y el system prompt directamente desde ``settings``
(cargados desde ``.env``) y soporta tanto respuestas en streaming SSE como
respuestas síncronas.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any

from django.conf import settings


class DeepSeekError(Exception):
    """Error controlado al comunicarse con la API de DeepSeek."""


def construir_mensajes_deepseek(
    pregunta: str,
    contexto_rag: str,
    historial: list[dict[str, str]] | None = None,
    ui_widgets: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    """
    Construye el arreglo ``messages`` combinando el prompt del ``.env``,
    el contexto recuperado por RAG y el historial reciente de la conversación.
    """
    system_prompt = getattr(settings, 'DEEPSEEK_SYSTEM_PROMPT', '').strip()
    if not system_prompt:
        system_prompt = (
            'Eres FICONTI AI, el asistente tributario inteligente de TributoVE. '
            'Responde usando el contexto RAG de las empresas y módulos.'
        )

    extra_ui = ''
    if ui_widgets:
        resumen_widgets = []
        for w in ui_widgets:
            if w.get('type') == 'bcv_rates_chart':
                hist = (w.get('history') or {}).get('raw') or []
                hist_txt = ', '.join(f"{h['fecha']}: Bs.{h['valor']}" for h in hist[-7:]) if hist else 'Sin serie'
                rates = w.get('rates') or {}
                resumen_widgets.append(
                    f"Widget gráfico BCV ({w.get('fecha')}): USD=Bs.{rates.get('usd')}, "
                    f"EUR=Bs.{rates.get('eur')}, 1000 COP=Bs.{rates.get('cop_1000')}, "
                    f"variación 15d={rates.get('variacion_15d_pct')}%. Últimos días USD: {hist_txt}"
                )
        extra_ui = (
            '\n\n--- COMPONENTE GRÁFICO INTERACTIVO ACTIVO ---\n'
            'La interfaz web YA está renderizando una gráfica interactiva encima de tu respuesta '
            'con estos datos:\n' + '\n'.join(resumen_widgets) + '\n'
            'IMPORTANTE: NO digas que no puedes generar gráficas y NO dibujes gráficas en texto/ASCII. '
            'Comenta brevemente los valores, la tendencia y cómo aplican a la empresa.'
        )

    bloque_rag = (
        f'{system_prompt}\n\n'
        '--- CONTEXTO RECUPERADO (RAG) DE LAS EMPRESAS Y MÓDULOS ---\n'
        f'{contexto_rag}\n'
        '--- FIN DEL CONTEXTO RAG ---\n'
        'Instrucción: Basa tus respuestas en los datos anteriores. Cita los módulos y '
        'montos exactos cuando estén disponibles.'
        f'{extra_ui}'
    )

    mensajes: list[dict[str, str]] = [{'role': 'system', 'content': bloque_rag}]

    if historial:
        # Mantener los últimos 10 turnos para dar memoria sin saturar el contexto
        for item in historial[-10:]:
            rol = item.get('role')
            contenido = (item.get('content') or '').strip()
            if rol in ('user', 'assistant') and contenido:
                mensajes.append({'role': rol, 'content': contenido})

    mensajes.append({'role': 'user', 'content': pregunta.strip()})
    return mensajes


def _traducir_http_error(exc: urllib.error.HTTPError) -> str:
    codigo = exc.code
    try:
        cuerpo = exc.read().decode('utf-8', errors='replace')
        data = json.loads(cuerpo)
        detalle = data.get('error', {}).get('message') or cuerpo[:200]
    except Exception:
        detalle = str(exc.reason)

    if codigo == 401:
        return 'La clave API de DeepSeek (DEEPSEEK_API_KEY) es inválida o expiró.'
    if codigo == 402:
        return 'La cuenta de DeepSeek no tiene saldo suficiente para completar la consulta.'
    if codigo == 429:
        return 'Se alcanzó el límite de solicitudes de DeepSeek. Intenta nuevamente en unos segundos.'
    return f'Error de DeepSeek (HTTP {codigo}): {detalle}'


def stream_deepseek_chat(
    mensajes: list[dict[str, str]],
    temperature: float = 0.25,
    max_tokens: int = 2048,
    timeout: int = 60,
) -> Iterator[str]:
    """
    Generador que emite fragmentos de texto (tokens) desde DeepSeek en streaming SSE.
    """
    api_key = getattr(settings, 'DEEPSEEK_API_KEY', '').strip()
    if not api_key:
        raise DeepSeekError('DEEPSEEK_API_KEY no está configurada en el archivo .env.')

    base_url = getattr(settings, 'DEEPSEEK_BASE_URL', 'https://api.deepseek.com').rstrip('/')
    model = getattr(settings, 'DEEPSEEK_MODEL', 'deepseek-chat')
    url = f'{base_url}/chat/completions'

    payload = {
        'model': model,
        'messages': mensajes,
        'temperature': temperature,
        'max_tokens': max_tokens,
        'stream': True,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode('utf-8'),
        headers={
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {api_key}',
            'Accept': 'text/event-stream',
        },
        method='POST',
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw_line in resp:
                line = raw_line.decode('utf-8', errors='replace').strip()
                if not line or not line.startswith('data:'):
                    continue
                data_str = line[5:].strip()
                if data_str == '[DONE]':
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get('choices') or []
                if not choices:
                    continue
                delta = choices[0].get('delta') or {}
                content = delta.get('content')
                if content:
                    yield content
    except urllib.error.HTTPError as exc:
        raise DeepSeekError(_traducir_http_error(exc)) from exc
    except urllib.error.URLError as exc:
        raise DeepSeekError(f'No se pudo conectar con DeepSeek: {exc.reason}') from exc
    except TimeoutError as exc:
        raise DeepSeekError('Tiempo de espera agotado al consultar DeepSeek.') from exc


def consultar_deepseek_sync(
    mensajes: list[dict[str, str]],
    temperature: float = 0.25,
    max_tokens: int = 2048,
    timeout: int = 60,
) -> dict[str, Any]:
    """Llamada síncrona a DeepSeek (útil para pruebas o fallback sin streaming)."""
    api_key = getattr(settings, 'DEEPSEEK_API_KEY', '').strip()
    if not api_key:
        raise DeepSeekError('DEEPSEEK_API_KEY no está configurada en el archivo .env.')

    base_url = getattr(settings, 'DEEPSEEK_BASE_URL', 'https://api.deepseek.com').rstrip('/')
    model = getattr(settings, 'DEEPSEEK_MODEL', 'deepseek-chat')
    url = f'{base_url}/chat/completions'

    payload = {
        'model': model,
        'messages': mensajes,
        'temperature': temperature,
        'max_tokens': max_tokens,
        'stream': False,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode('utf-8'),
        headers={
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {api_key}',
        },
        method='POST',
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            choices = data.get('choices') or []
            texto = choices[0]['message']['content'] if choices else ''
            return {
                'content': texto,
                'usage': data.get('usage') or {},
                'model': data.get('model') or model,
            }
    except urllib.error.HTTPError as exc:
        raise DeepSeekError(_traducir_http_error(exc)) from exc
    except urllib.error.URLError as exc:
        raise DeepSeekError(f'No se pudo conectar con DeepSeek: {exc.reason}') from exc
    except TimeoutError as exc:
        raise DeepSeekError('Tiempo de espera agotado al consultar DeepSeek.') from exc
