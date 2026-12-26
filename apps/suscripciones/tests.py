import io
import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .bdv_conciliacion import (
    conciliar_pago_bdv,
    normalizar_cedula,
    normalizar_importe,
    normalizar_referencia,
    normalizar_telefono,
)
from .models import ConfiguracionPago, Pago, PlanSuscripcion, Suscripcion

User = get_user_model()


class BDVNormalizadoresTests(TestCase):
    def test_normalizadores_formato_bdv(self):
        self.assertEqual(normalizar_cedula('V-12.345.678'), 'V12345678')
        self.assertEqual(normalizar_cedula('12345678'), 'V12345678')
        self.assertEqual(normalizar_telefono('+58 412-123.45.67'), '04121234567')
        self.assertEqual(normalizar_telefono('4141234567'), '04141234567')
        self.assertEqual(normalizar_importe('1.250,50'), Decimal('1250.50'))
        self.assertEqual(normalizar_importe('120.00'), Decimal('120.00'))
        self.assertEqual(normalizar_referencia(' 0012345678 '), '0012345678')


@override_settings(
    BDV_API_URL='https://bdvconciliacionqa.banvenez.com:444/getMovement/v2',
    BDV_API_KEY='test-key-bdv',
    BDV_TELEFONO_DESTINO='04127654321',
)
class PasarelaBDVTests(TestCase):
    def setUp(self):
        PlanSuscripcion.asegurar_por_defecto()
        self.plan = PlanSuscripcion.objects.first()
        cfg = ConfiguracionPago.obtener()
        cfg.pago_movil_banco = '0102 - Banco de Venezuela'
        cfg.pago_movil_telefono = '04127654321'
        cfg.pago_movil_rif = 'J-12345678-0'
        cfg.save()

        self.user = User.objects.create_user(
            usuario='pagador1',
            nombre='Contador Pagador',
            cedula='V-12345678',
            telefono='04121234567',
            password='Password123!',
        )
        sus = Suscripcion.objects.get(usuario=self.user)
        sus.activo = False
        sus.vence = timezone.localdate() - timedelta(days=5)
        sus.save()
        self.suscripcion = sus

    def _mock_urlopen(self, payload_dict, status=200):
        resp = MagicMock()
        resp.status = status
        resp.read.return_value = json.dumps(payload_dict).encode('utf-8')
        resp.__enter__.return_value = resp
        return resp

    def test_usuario_vencido_puede_ver_pasarela_pago(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse('suscripciones:pagar'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '04127654321')
        self.assertContains(resp, 'Banco de Venezuela')

    def test_conciliacion_exitosa_activa_suscripcion_y_bloquea_duplicado(self):
        self.client.force_login(self.user)
        ok_payload = {
            'code': 1000,
            'message': 'Monto: 120.00 - estatus: Transacción realizada',
            'data': {
                'status': '1000',
                'amount': '120.00',
                'reason': 'Transacción realizada',
                'referencia': '12345678',
            },
            'status': 200,
        }
        with patch('apps.suscripciones.bdv_conciliacion.urllib.request.urlopen', return_value=self._mock_urlopen(ok_payload)):
            resp = self.client.post(
                reverse('suscripciones:api_conciliar_bdv'),
                data=json.dumps({
                    'plan_id': self.plan.pk,
                    'ciclo': 'mensual',
                    'banco_origen': '0102',
                    'referencia': '12345678',
                    'cedula_pagador': 'V-12345678',
                    'telefono_pagador': '0412-1234567',
                    'fecha_pago': '2026-12-19',
                    'importe': '120.00',
                }),
                content_type='application/json',
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['referencia'], '12345678')

        self.suscripcion.refresh_from_db()
        self.assertTrue(self.suscripcion.vigente)
        self.assertEqual(Pago.objects.filter(suscripcion=self.suscripcion, referencia='12345678', estado='aprobado').count(), 1)

        resp_dup = self.client.post(
            reverse('suscripciones:api_conciliar_bdv'),
            data=json.dumps({
                'plan_id': self.plan.pk,
                'ciclo': 'mensual',
                'banco_origen': '0102',
                'referencia': '12345678',
                'cedula_pagador': 'V-12345678',
                'telefono_pagador': '04121234567',
                'fecha_pago': '2026-12-19',
                'importe': '120.00',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_dup.status_code, 409)
        self.assertFalse(resp_dup.json()['ok'])

    def test_conciliacion_monto_errado_y_no_encontrado(self):
        self.client.force_login(self.user)
        err_monto = {
            'code': 1010,
            'message': 'El importe no coincide con la operación.',
            'data': None,
            'status': 200,
        }
        with patch('apps.suscripciones.bdv_conciliacion.urllib.request.urlopen', return_value=self._mock_urlopen(err_monto)):
            resp = self.client.post(
                reverse('suscripciones:api_conciliar_bdv'),
                data=json.dumps({
                    'plan_id': self.plan.pk,
                    'ciclo': 'mensual',
                    'banco_origen': '0102',
                    'referencia': '99998888',
                    'cedula_pagador': 'V12345678',
                    'telefono_pagador': '04121234567',
                    'fecha_pago': '2026-12-19',
                    'importe': '123.00',
                }),
                content_type='application/json',
            )
        self.assertEqual(resp.status_code, 400)
        self.assertIn('monto ingresado no coincide', resp.json()['mensaje'].lower())
        self.suscripcion.refresh_from_db()
        self.assertFalse(self.suscripcion.vigente)

    def test_conciliar_pago_bdv_http_401(self):
        import urllib.error
        err_401 = urllib.error.HTTPError(
            url='https://bdvconciliacionqa.banvenez.com:444/getMovement/v2',
            code=401,
            msg='Unauthorized',
            hdrs=None,
            fp=io.BytesIO(json.dumps({'code': 1010, 'message': 'Cliente no afiliado al producto', 'status': 401}).encode()),
        )
        with patch('apps.suscripciones.bdv_conciliacion.urllib.request.urlopen', side_effect=err_401):
            res = conciliar_pago_bdv(
                cedula_pagador='V12345678',
                telefono_pagador='04121234567',
                telefono_destino='04127654321',
                referencia='12345678',
                fecha_pago='2026-12-19',
                importe='120.00',
                banco_origen='0102',
            )
        self.assertFalse(res.ok)
        self.assertEqual(res.codigo, 1010)
        self.assertIn('no está autorizado', res.mensaje_usuario.lower())

    def test_reporte_pago_manual_crea_pago_pendiente(self):
        self.client.force_login(self.user)
        resp = self.client.post(
            reverse('suscripciones:api_reportar_manual'),
            data=json.dumps({
                'plan_id': self.plan.pk,
                'ciclo': 'mensual',
                'metodo': 'transferencia',
                'moneda': 'VES',
                'referencia': '00554433',
                'monto': '120.00',
                'nota': 'Banco Mercantil',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['ok'])
        pago = Pago.objects.get(referencia='00554433')
        self.assertEqual(pago.estado, 'pendiente')
        self.assertEqual(pago.metodo, 'transferencia')
