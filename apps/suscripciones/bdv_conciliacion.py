"""
Cliente para la API de Conciliación de Pago Móvil del Banco de Venezuela (BDV v2).

Implementa la especificación ``POST /getMovement/v2`` con normalización de
parámetros (cédula, teléfono, referencia, importe con punto decimal, banco origen)
y traducción amigable de respuestas para el cliente final.
"""

from __future__ import annotations

import json
import re
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from django.conf import settings

BANCOS_VENEZUELA = [
    ('0102', '0102 · Banco de Venezuela (BDV)'),
    ('0134', '0134 · Banesco'),
    ('0105', '0105 · Banco Mercantil'),
    ('0108', '0108 · BBVA Provincial'),
    ('0191', '0191 · Banco Nacional de Crédito (BNC)'),
    ('0172', '0172 · Bancamiga'),
    ('0114', '0114 · Bancaribe'),
    ('0115', '0115 · Banco Exterior'),
    ('0174', '0174 · Banplus'),
    ('0163', '0163 · Banco del Tesoro'),
    ('0175', '0175 · Banco Bicentenario'),
    ('0138', '0138 · Banco Plaza'),
    ('0151', '0151 · BFC Banco Fondo Común'),
    ('0104', '0104 · Venezolano de Crédito'),
    ('0156', '0156 · 100% Banco'),
    ('0171', '0171 · Banco Activo'),
    ('0128', '0128 · Banco Caroní'),
    ('0137', '0137 · Banco Sofitasa'),
    ('0168', '0168 · Bancrecer'),
    ('0169', '0169 · Mi Banco'),
    ('0177', '0177 · Banfanb'),
    ('0178', '0178 · N58 Banco Digital'),
    ('0146', '0146 · Bangente'),
    ('0166', '0166 · Banco Agrícola de Venezuela'),
]

CODIGOS_BANCOS = {cod for cod, _ in BANCOS_VENEZUELA}


@dataclass
class ResultadoConciliacion:
    ok: bool
    codigo: int | None
    mensaje_usuario: str
    mensaje_bdv: str = ''
    referencia: str = ''
    monto: Decimal | None = None
    ya_conciliado: bool = False
    raw: dict[str, Any] | None = None


def normalizar_cedula(raw: str) -> str:
    """Convierte 'V-12.345.678' o '12345678' en 'V12345678'."""
    limpia = re.sub(r'[^A-Za-z0-9]', '', (raw or '').strip().upper())
    if not limpia:
        return ''
    if limpia[0].isdigit():
        limpia = 'V' + limpia
    if not re.match(r'^[VEJPG]\d{5,10}$', limpia):
        raise ValueError('Ingresa una cédula o RIF válido (ej. V12345678).')
    return limpia


def normalizar_telefono(raw: str, etiqueta: str = 'teléfono') -> str:
    """Convierte '0412-123.45.67' o '+58 4121234567' en '04121234567'."""
    digitos = re.sub(r'\D', '', (raw or '').strip())
    if digitos.startswith('58') and len(digitos) == 12:
        digitos = '0' + digitos[2:]
    if len(digitos) == 10 and digitos.startswith('4'):
        digitos = '0' + digitos
    if not re.match(r'^04\d{9}$', digitos):
        raise ValueError(f'Ingresa un {etiqueta} móvil venezolano de 11 dígitos (ej. 04121234567).')
    return digitos


def normalizar_importe(raw: Any) -> Decimal:
    """Normaliza montos en formato '120.00', '120,00' o '1.250,50' a Decimal(2)."""
    s = str(raw or '').strip()
    if not s:
        raise ValueError('Ingresa el monto pagado en Bolívares.')
    if ',' in s and '.' in s:
        if s.rfind(',') > s.rfind('.'):
            s = s.replace('.', '').replace(',', '.')
        else:
            s = s.replace(',', '')
    elif ',' in s:
        s = s.replace(',', '.')
    try:
        dec = Decimal(s).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        raise ValueError('El monto ingresado no tiene un formato numérico válido.')
    if dec <= 0:
        raise ValueError('El monto debe ser mayor a cero.')
    return dec


def normalizar_referencia(raw: str) -> str:
    ref = re.sub(r'\D', '', (raw or '').strip())
    if len(ref) < 4:
        raise ValueError('Ingresa el número de referencia completo de tu Pago Móvil.')
    return ref


def extraer_codigo_banco(texto: str) -> str:
    """Extrae el código SUDEBAN de 4 dígitos de un texto como '0102 - Banco de Venezuela'."""
    m = re.search(r'\b(0\d{3})\b', str(texto or ''))
    return m.group(1) if m else ''


def _traducir_mensaje_bdv(codigo_http: int, data: dict[str, Any]) -> tuple[str, bool]:
    msg = str(data.get('message') or '').strip()
    low = msg.lower()
    ya_conciliado = 'conciliado anteriormente' in low

    if codigo_http == 401:
        return (
            'El servicio de verificación bancaria no está autorizado en este momento. '
            'Contacta al administrador para revisar la clave de integración.',
            False,
        )
    if ya_conciliado:
        return (
            'Este movimiento ya fue conciliado anteriormente en el banco. '
            'Si no ves tu suscripción activa, contáctanos por soporte con tu número de referencia.',
            True,
        )
    if 'no coincide' in low or 'importe' in low:
        return (
            'El monto ingresado no coincide con el registrado en el banco para esa referencia. '
            'Verifica el monto exacto en Bolívares (con céntimos) e intenta de nuevo.',
            False,
        )
    if 'no existe' in low or 'no se pudo validar' in low:
        return (
            'No encontramos ese Pago Móvil todavía. Revisa que el banco origen, la fecha, '
            'el teléfono pagador y la referencia sean exactos (si acabas de transferir, espera 1 minuto y reintenta).',
            False,
        )
    return (msg or 'No se pudo validar el pago en el banco. Verifica los datos e intenta nuevamente.', False)


def conciliar_pago_bdv(
    *,
    cedula_pagador: str,
    telefono_pagador: str,
    telefono_destino: str,
    referencia: str,
    fecha_pago: str,
    importe: Decimal | str,
    banco_origen: str,
    banco_destino: str = '',
    req_ced: bool | None = None,
) -> ResultadoConciliacion:
    """
    Ejecuta la consulta ``POST /getMovement/v2`` contra la API de Conciliación BDV.
    """
    api_key = getattr(settings, 'BDV_API_KEY', '').strip()
    api_url = getattr(settings, 'BDV_API_URL', '').strip()
    timeout = int(getattr(settings, 'BDV_TIMEOUT', 20) or 20)

    if not api_key or not api_url:
        return ResultadoConciliacion(
            ok=False,
            codigo=None,
            mensaje_usuario='La pasarela de conciliación automática no está configurada. Contacta al administrador.',
        )

    ced_norm = normalizar_cedula(cedula_pagador)
    tel_pag_norm = normalizar_telefono(telefono_pagador, 'teléfono pagador')
    tel_des_norm = normalizar_telefono(telefono_destino, 'teléfono destino')
    ref_norm = normalizar_referencia(referencia)
    imp_dec = importe if isinstance(importe, Decimal) else normalizar_importe(importe)
    banco_ori_cod = extraer_codigo_banco(banco_origen) or str(banco_origen).strip()
    if banco_ori_cod not in CODIGOS_BANCOS:
        raise ValueError('Selecciona un banco de origen válido.')

    if not re.match(r'^\d{4}-\d{2}-\d{2}$', str(fecha_pago or '').strip()):
        raise ValueError('La fecha de pago debe tener formato YYYY-MM-DD.')

    if req_ced is None:
        cod_dest = extraer_codigo_banco(banco_destino)
        req_ced = bool(banco_ori_cod == '0102' and cod_dest == '0102')

    payload = {
        'cedulaPagador': ced_norm,
        'telefonoPagador': tel_pag_norm,
        'telefonoDestino': tel_des_norm,
        'referencia': ref_norm,
        'fechaPago': str(fecha_pago).strip(),
        'importe': f'{imp_dec:.2f}',
        'bancoOrigen': banco_ori_cod,
        'reqCed': bool(req_ced),
    }

    req = urllib.request.Request(
        api_url,
        data=json.dumps(payload).encode('utf-8'),
        headers={
            'Content-Type': 'application/json',
            'X-API-Key': api_key,
            'Accept': 'application/json',
        },
        method='POST',
    )

    ctx = ssl._create_unverified_context()
    http_status = 200
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            http_status = resp.status
            raw_body = resp.read().decode('utf-8', errors='replace')
    except urllib.error.HTTPError as exc:
        http_status = exc.code
        raw_body = exc.read().decode('utf-8', errors='replace')
    except (urllib.error.URLError, TimeoutError) as exc:
        return ResultadoConciliacion(
            ok=False,
            codigo=None,
            mensaje_usuario=(
                'No pudimos comunicarnos con el servicio del Banco de Venezuela en este momento. '
                'Por favor intenta nuevamente en unos segundos.'
            ),
            mensaje_bdv=str(exc),
        )

    try:
        data = json.loads(raw_body) if raw_body else {}
    except json.JSONDecodeError:
        return ResultadoConciliacion(
            ok=False,
            codigo=None,
            mensaje_usuario='El banco devolvió una respuesta inesperada. Intenta nuevamente en unos segundos.',
            mensaje_bdv=raw_body[:200],
        )

    code = data.get('code')
    tx_data = data.get('data') if isinstance(data.get('data'), dict) else {}
    tx_status = str(tx_data.get('status') or '')

    if http_status == 200 and (code == 1000 or tx_status == '1000'):
        monto_resp = imp_dec
        if tx_data.get('amount'):
            try:
                monto_resp = normalizar_importe(tx_data['amount'])
            except ValueError:
                pass
        return ResultadoConciliacion(
            ok=True,
            codigo=1000,
            mensaje_usuario='¡Pago verificado y conciliado exitosamente! Tu suscripción ya está activa.',
            mensaje_bdv=str(data.get('message') or 'Transacción realizada'),
            referencia=str(tx_data.get('referencia') or ref_norm),
            monto=monto_resp,
            raw=data,
        )

    msg_amigable, ya_conc = _traducir_mensaje_bdv(http_status, data)
    return ResultadoConciliacion(
        ok=False,
        codigo=code if isinstance(code, int) else http_status,
        mensaje_usuario=msg_amigable,
        mensaje_bdv=str(data.get('message') or ''),
        referencia=ref_norm,
        monto=imp_dec,
        ya_conciliado=ya_conc,
        raw=data,
    )
