"""
Generador de componentes MCP-UI interactivos para el Asistente IA de TributoVE.

Detecta intenciones en la consulta del usuario (por ejemplo, tasas de cambio BCV)
y construye payloads estructurados que el frontend renderiza como tarjetas y
gráficas interactivas.
"""

from __future__ import annotations

import json
import re
import ssl
import unicodedata
import urllib.request
from typing import Any

from apps.core.bcv import obtener_tasas_bcv

_PATRON_TASAS = re.compile(
    r'\b(tasa|tasas|bcv|cambio|divisa|divisas|dolar|dolares|usd|euro|euros|eur|cop|peso|pesos|cotizacion|moneda|monedas|grafica|grafico|chart|comparativa|evolucion|historico)\b',
    re.IGNORECASE,
)


def _normalizar(texto: str) -> str:
    nfd = unicodedata.normalize('NFD', texto or '')
    return ''.join(ch for ch in nfd if unicodedata.category(ch) != 'Mn').lower()


def _obtener_historico_bcv_usd(dias: int = 15) -> list[dict[str, Any]]:
    """Consulta los últimos ``dias`` de la tasa oficial BCV en DolarApi."""
    try:
        ctx = ssl._create_unverified_context()
        req = urllib.request.Request(
            'https://ve.dolarapi.com/v1/historicos/dolares/oficial',
            headers={'User-Agent': 'Mozilla/5.0 TributoVE/2.0', 'Accept': 'application/json'},
        )
        with urllib.request.urlopen(req, timeout=2.5, context=ctx) as resp:
            data = json.loads(resp.read().decode('utf-8'))
        if not isinstance(data, list):
            return []
        return [
            {'fecha': str(item.get('fecha') or ''), 'valor': round(float(item['promedio']), 4)}
            for item in data[-dias:]
            if isinstance(item, dict) and item.get('promedio')
        ]
    except Exception:
        return []


def _extraer_dias(norm: str, default: int = 15) -> int:
    m = re.search(r'\b(\d{1,3})\s*(?:dia|dias)\b', norm)
    if m:
        return max(5, min(int(m.group(1)), 90))
    m_mes = re.search(r'\b(\d{1,2})\s*(?:mes|meses)\b', norm)
    if m_mes:
        return max(15, min(int(m_mes.group(1)) * 30, 90))
    return default


def _detectar_modo_grafico(norm: str, has_hist: bool) -> str:
    if re.search(r'\b(dona|torta|pastel|circular|pie)\b', norm):
        return 'doughnut'
    if re.search(r'\b(subida|bajada|evolucion|historico|tendencia|linea|dias|mes|meses|ultimos|ultimo)\b', norm) and has_hist:
        return 'line'
    if re.search(r'\b(barra|barras|comparativa|divisas)\b', norm):
        return 'bar'
    return 'line' if has_hist else 'bar'


def construir_widget_tasas_bcv(pregunta: str = '') -> dict[str, Any]:
    """Obtiene tasas BCV actuales e histórico dinámico y construye el payload MCP-UI."""
    norm = _normalizar(pregunta)
    dias = _extraer_dias(norm, default=15)

    try:
        bcv = obtener_tasas_bcv(forzar=False, permitir_red=True)
    except Exception:
        bcv = obtener_tasas_bcv(forzar=False, permitir_red=False)

    usd = float(bcv.get('usd') or 0)
    eur = float(bcv.get('eur') or 0)
    cop = float(bcv.get('cop') or 0)
    ves_cop = float(bcv.get('ves_cop') or 0)
    cop_1000 = round(cop * 1000, 2) if cop else 0.0
    brecha_eur_usd = round(((eur / usd) - 1.0) * 100, 2) if usd > 0 else 0.0

    historico = _obtener_historico_bcv_usd(dias=dias)
    hist_labels = [h['fecha'][5:] if len(h['fecha']) >= 10 else h['fecha'] for h in historico]
    hist_values = [h['valor'] for h in historico]

    variacion_pct = 0.0
    if len(hist_values) >= 2 and hist_values[0] > 0:
        variacion_pct = round(((hist_values[-1] / hist_values[0]) - 1.0) * 100, 2)

    default_mode = _detectar_modo_grafico(norm, has_hist=len(hist_values) >= 2)
    titulo = (
        f'Evolución Dólar BCV (Últimos {len(hist_values)} días)'
        if default_mode == 'line' and hist_values
        else 'Tasas Oficiales de Cambio BCV'
    )

    return {
        'type': 'bcv_rates_chart',
        'title': titulo,
        'days': len(hist_values) or dias,
        'default_mode': default_mode,
        'fecha': bcv.get('fecha') or '—',
        'actualizado': bcv.get('actualizado') or '',
        'fuente': bcv.get('fuente') or 'Banco Central de Venezuela',
        'rates': {
            'usd': round(usd, 4),
            'eur': round(eur, 4),
            'cop': round(cop, 6),
            'cop_1000': cop_1000,
            'ves_cop': round(ves_cop, 2),
            'brecha_eur_usd_pct': brecha_eur_usd,
            'variacion_15d_pct': variacion_pct,
        },
        'history': {
            'labels': hist_labels,
            'values': hist_values,
            'raw': historico,
        },
        'chart': {
            'labels': ['USD (1 $)', 'EUR (1 €)', '1.000 COP'],
            'values': [round(usd, 2), round(eur, 2), cop_1000],
            'unit': 'Bs.',
        },
    }


def detectar_ui_widgets(pregunta: str) -> list[dict[str, Any]]:
    """Devuelve la lista de widgets MCP-UI aplicables a la consulta."""
    norm = _normalizar(pregunta)
    if _PATRON_TASAS.search(norm):
        return [construir_widget_tasas_bcv(pregunta)]
    return []
