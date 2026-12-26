import json
from decimal import Decimal

from django.conf import settings
from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView

from apps.core.bcv import obtener_tasas_bcv
from apps.core.mixins import ContadorRequiredMixin

from .bdv_conciliacion import (
    BANCOS_VENEZUELA,
    conciliar_pago_bdv,
    normalizar_importe,
    normalizar_referencia,
)
from .models import ConfiguracionPago, Pago, PlanSuscripcion, Suscripcion


def _obtener_tasa_bcv_segura():
    try:
        bcv = obtener_tasas_bcv(forzar=False, permitir_red=True)
    except Exception:
        bcv = obtener_tasas_bcv(forzar=False, permitir_red=False)
    return bcv


class PagarSuscripcionView(ContadorRequiredMixin, TemplateView):
    """Pasarela amigable para renovar o mejorar la suscripción con Pago Móvil BDV."""

    template_name = 'suscripciones/pagar.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        PlanSuscripcion.asegurar_por_defecto()
        planes = list(PlanSuscripcion.objects.filter(activo=True).order_by('orden', 'precio_mensual'))
        config_pago = ConfiguracionPago.obtener()
        suscripcion, _ = Suscripcion.objects.get_or_create(usuario=self.request.user)

        bcv = _obtener_tasa_bcv_segura()
        tasa_usd = Decimal(str(bcv.get('usd') or 0))

        planes_data = []
        for p in planes:
            pm = p.precio_mensual or Decimal('0')
            pa = p.precio_anual or (pm * Decimal('10'))
            planes_data.append({
                'obj': p,
                'precio_mensual_bs': (pm * tasa_usd).quantize(Decimal('0.01')) if tasa_usd > 0 else Decimal('0.00'),
                'precio_anual_bs': (pa * tasa_usd).quantize(Decimal('0.01')) if tasa_usd > 0 else Decimal('0.00'),
            })

        plan_inicial_id = suscripcion.plan_id or (planes[0].pk if planes else None)
        telefono_destino = (
            getattr(settings, 'BDV_TELEFONO_DESTINO', '').strip()
            or (config_pago.pago_movil_telefono or '').strip()
        )

        ctx.update({
            'suscripcion': suscripcion,
            'config_pago': config_pago,
            'planes_data': planes_data,
            'plan_inicial_id': plan_inicial_id,
            'bcv': bcv,
            'tasa_usd': tasa_usd,
            'bancos': BANCOS_VENEZUELA,
            'telefono_destino': telefono_destino,
            'hoy_iso': timezone.localdate().isoformat(),
            'pagos_recientes': list(suscripcion.pagos.select_related('plan')[:10]),
        })
        return ctx


@require_POST
def api_conciliar_pago_bdv(request):
    """
    Endpoint AJAX que valida un Pago Móvil contra la API de Conciliación BDV
    y activa/extiende automáticamente la suscripción del usuario.
    """
    if not request.user.is_authenticated:
        return JsonResponse({'ok': False, 'mensaje': 'Tu sesión expiró. Inicia sesión nuevamente.'}, status=401)

    try:
        body = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'mensaje': 'Solicitud inválida.'}, status=400)

    suscripcion, _ = Suscripcion.objects.get_or_create(usuario=request.user)
    config_pago = ConfiguracionPago.obtener()

    plan_id = body.get('plan_id')
    plan = None
    if plan_id:
        plan = PlanSuscripcion.objects.filter(pk=plan_id, activo=True).first()
        if plan is None:
            return JsonResponse({'ok': False, 'mensaje': 'El plan seleccionado no está disponible.'}, status=400)
    else:
        plan = suscripcion.plan or PlanSuscripcion.objects.filter(activo=True).order_by('orden').first()

    ciclo = 'anual' if str(body.get('ciclo') or '').lower() == 'anual' else 'mensual'
    dias = 365 if ciclo == 'anual' else int(settings.TRIBUTOVE.get('DIAS_POR_PAGO', 30))

    raw_ref = body.get('referencia') or ''
    try:
        ref_norm = normalizar_referencia(raw_ref)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'mensaje': str(exc)}, status=400)

    if Pago.objects.filter(referencia=ref_norm, estado='aprobado').exists():
        return JsonResponse({
            'ok': False,
            'ya_conciliado': True,
            'mensaje': 'Esta referencia ya fue conciliada y aplicada anteriormente en FICONTI.',
        }, status=409)

    telefono_destino = (
        getattr(settings, 'BDV_TELEFONO_DESTINO', '').strip()
        or (config_pago.pago_movil_telefono or '').strip()
    )
    if not telefono_destino:
        return JsonResponse({
            'ok': False,
            'mensaje': 'Falta configurar el teléfono destino de Pago Móvil en el sistema.',
        }, status=400)

    try:
        resultado = conciliar_pago_bdv(
            cedula_pagador=body.get('cedula_pagador') or '',
            telefono_pagador=body.get('telefono_pagador') or '',
            telefono_destino=telefono_destino,
            referencia=ref_norm,
            fecha_pago=body.get('fecha_pago') or timezone.localdate().isoformat(),
            importe=body.get('importe') or '',
            banco_origen=body.get('banco_origen') or '',
            banco_destino=config_pago.pago_movil_banco or '',
        )
    except ValueError as exc:
        return JsonResponse({'ok': False, 'mensaje': str(exc)}, status=400)

    if not resultado.ok:
        return JsonResponse({
            'ok': False,
            'codigo': resultado.codigo,
            'ya_conciliado': resultado.ya_conciliado,
            'mensaje': resultado.mensaje_usuario,
        }, status=400)

    nota = f'Conciliación automática BDV · {resultado.mensaje_bdv}'[:200]
    pago = suscripcion.registrar_pago(
        monto=resultado.monto or Decimal('0.00'),
        moneda='VES',
        dias=dias,
        nota=nota,
        referencia=resultado.referencia or ref_norm,
        metodo='pago_movil',
        plan=plan,
        ciclo=ciclo,
        estado='aprobado',
    )
    suscripcion.refresh_from_db()

    return JsonResponse({
        'ok': True,
        'mensaje': resultado.mensaje_usuario,
        'pago_id': pago.pk,
        'referencia': pago.referencia,
        'monto_bs': f'{pago.monto:.2f}',
        'plan_nombre': plan.nombre if plan else 'Plan FICONTI',
        'ciclo': ciclo,
        'dias_agregados': dias,
        'vence': suscripcion.vence.strftime('%d/%m/%Y') if suscripcion.vence else '—',
        'dias_restantes': suscripcion.dias_restantes,
        'redirect_url': reverse('empresas:resumen'),
    })


@require_POST
def api_reportar_pago_manual(request):
    """Registra un pago manual (Pago Móvil, Transferencia o Zelle) en estado pendiente."""
    if not request.user.is_authenticated:
        return JsonResponse({'ok': False, 'mensaje': 'Tu sesión expiró. Inicia sesión nuevamente.'}, status=401)

    try:
        body = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'mensaje': 'Solicitud inválida.'}, status=400)

    suscripcion, _ = Suscripcion.objects.get_or_create(usuario=request.user)
    plan_id = body.get('plan_id')
    plan = PlanSuscripcion.objects.filter(pk=plan_id, activo=True).first() if plan_id else suscripcion.plan
    ciclo = 'anual' if str(body.get('ciclo') or '').lower() == 'anual' else 'mensual'
    dias = 365 if ciclo == 'anual' else int(settings.TRIBUTOVE.get('DIAS_POR_PAGO', 30))

    metodo = str(body.get('metodo') or 'transferencia').strip()
    if metodo not in ('pago_movil', 'transferencia', 'zelle', 'efectivo', 'otro'):
        metodo = 'transferencia'

    moneda = str(body.get('moneda') or 'VES').strip().upper()
    if moneda not in ('VES', 'USD', 'EUR', 'COP', 'CNY'):
        moneda = 'VES'

    referencia = str(body.get('referencia') or '').strip()[:60]
    if len(referencia) < 4:
        return JsonResponse({'ok': False, 'mensaje': 'Ingresa el número de referencia o comprobante (mínimo 4 caracteres).'}, status=400)

    try:
        monto = normalizar_importe(body.get('monto') or '')
    except ValueError as exc:
        return JsonResponse({'ok': False, 'mensaje': str(exc)}, status=400)

    nota = str(body.get('nota') or '').strip()[:200]
    pago = suscripcion.registrar_pago(
        monto=monto,
        moneda=moneda,
        dias=dias,
        nota=f'Reporte manual ({metodo}) · {nota}'.strip(' ·')[:200],
        referencia=referencia,
        metodo=metodo,
        plan=plan,
        ciclo=ciclo,
        estado='pendiente',
    )

    return JsonResponse({
        'ok': True,
        'pago_id': pago.pk,
        'referencia': pago.referencia,
        'mensaje': '¡Comprobante reportado! Quedará en revisión y el administrador activará tu suscripción en breve.',
    })
