from datetime import timedelta
from decimal import Decimal
import re

from django.core import mail
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.modulos import MODULOS
from apps.empresas.models import DatoModulo, Empresa, EstadoModulo
from apps.superadmin.models import SuperAdmin
from apps.suscripciones.models import ConfiguracionPago, PlanSuscripcion, Suscripcion
from apps.usuarios.models import Usuario


class FICONTITestSuite(TestCase):
    def setUp(self):
        # Crear superadmin
        self.superadmin = SuperAdmin.objects.create(
            usuario='superadmin_test',
            nombre='SuperAdmin Tester',
            email='sa@test.com',
            is_active=True,
        )
        self.superadmin.set_password('AdminPass123!')
        self.superadmin.save()

        # Crear contador con suscripción activa
        self.contador = Usuario.objects.create(
            usuario='contador_test',
            nombre='Contador Tester',
            telefono='0414-1112233',
            email='contador@test.com',
            is_active=True,
        )
        self.contador.set_password('ContadorPass123!')
        self.contador.save()

        self.suscripcion = Suscripcion.objects.get(usuario=self.contador)
        self.suscripcion.activo = True
        self.suscripcion.save()

        # Crear empresa
        self.empresa = Empresa.objects.create(
            usuario=self.contador,
            nombre='Inversiones Alfa C.A.',
            rif='J-12345678-0',
            condicion='Sujeto pasivo especial',
            moneda='USD',
            tasa=Decimal('65.0000'),
        )

    def test_login_usuario_normal(self):
        """Verifica que el usuario normal inicia sesión en /login/ y accede al sistema."""
        client = Client()
        res = client.post(reverse('usuarios:login'), {
            'usuario': 'contador_test',
            'clave': 'ContadorPass123!',
        }, follow=True)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Inversiones Alfa C.A.')

    def test_login_superadmin_aislado(self):
        """Verifica que el superadmin inicia sesión en /superadmin/login/ y accede al panel."""
        client = Client()
        res = client.post(reverse('superadmin:login'), {
            'usuario': 'superadmin_test',
            'clave': 'AdminPass123!',
        })
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res.url, reverse('superadmin:panel'))

        res_panel = client.get(reverse('superadmin:panel'))
        self.assertEqual(res_panel.status_code, 200)
        self.assertContains(res_panel, 'Panel de Control General')
        self.assertContains(res_panel, 'SUPERADMIN')

    def test_usuario_normal_no_puede_entrar_a_superadmin(self):
        """Un usuario normal autenticado no debe poder entrar al panel de superadmin."""
        client = Client()
        client.login(usuario='contador_test', password='ContadorPass123!')

        res = client.get(reverse('superadmin:panel'))
        self.assertEqual(res.status_code, 302)
        self.assertIn('/superadmin/login/', res.url)

    def test_todos_los_9_modulos_fiscales(self):
        """Verifica que cada uno de los 9 módulos y sus calculadoras renderizan correctamente."""
        client = Client()
        client.login(usuario='contador_test', password='ContadorPass123!')

        session = client.session
        session['empresa_activa'] = self.empresa.pk
        session.save()

        for m in MODULOS:
            with self.subTest(modulo=m.codigo):
                res_index = client.get(reverse(f'{m.app}:index'))
                self.assertEqual(res_index.status_code, 200)
                self.assertContains(res_index, 'moduloFrame')

                res_calc = client.get(reverse(f'{m.app}:calculadora'))
                self.assertEqual(res_calc.status_code, 200)
                self.assertContains(res_calc, 'tv-bridge')

    def test_sincronizacion_datos_modulo(self):
        """Verifica el guardado vía AJAX de datos de módulo en el servidor."""
        client = Client()
        client.login(usuario='contador_test', password='ContadorPass123!')

        url = reverse('empresas:datos_modulo', args=[self.empresa.pk])
        payload = {'aif_activos': '[{"desc":"Maquinaria","costo":15000}]'}
        res = client.post(url, data=payload, content_type='application/json')
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()['ok'])

        # Verificar en base de datos
        dato = DatoModulo.objects.get(empresa=self.empresa, clave='aif_activos')
        self.assertIn('Maquinaria', dato.valor)

    def test_sincronizacion_estado_modulo(self):
        """Verifica la recepción de postMessage/estado en la base de datos."""
        client = Client()
        client.login(usuario='contador_test', password='ContadorPass123!')

        url = reverse('empresas:estado_modulo', args=[self.empresa.pk])
        payload = {'modulo': 'aif', 'estado': 'ok', 'detalle': 'Calculado y conciliado'}
        res = client.post(url, data=payload, content_type='application/json')
        self.assertEqual(res.status_code, 200)

        estado = EstadoModulo.objects.get(empresa=self.empresa, modulo='aif')
        self.assertEqual(estado.estado, 'ok')
        self.assertEqual(estado.detalle, 'Calculado y conciliado')

    def test_pwa_manifest_y_service_worker(self):
        """Verifica la disponibilidad de manifest.json, sw.js y la página offline de la PWA."""
        client = Client()

        # 1. Manifest
        res_manifest = client.get(reverse('core:manifest'))
        self.assertEqual(res_manifest.status_code, 200)
        self.assertIn('application/manifest+json', res_manifest['Content-Type'])
        data = res_manifest.json()
        self.assertEqual(data['name'], 'Ficonti')
        self.assertEqual(data['short_name'], 'Ficonti')
        self.assertEqual(data['display'], 'standalone')
        self.assertTrue(len(data['icons']) >= 2)

        # 2. Service Worker
        res_sw = client.get(reverse('core:service_worker'))
        self.assertEqual(res_sw.status_code, 200)
        self.assertIn('application/javascript', res_sw['Content-Type'])
        self.assertEqual(res_sw['Service-Worker-Allowed'], '/')
        self.assertContains(res_sw, 'tributove')

        # 3. Offline fallback
        res_offline = client.get(reverse('core:offline'))
        self.assertEqual(res_offline.status_code, 200)
        self.assertContains(res_offline, 'Sin Conexión')

    def test_dashboard_resumen_y_11_modulos_ajustados(self):
        """Verifica que el panel ajustado renderiza los módulos en los 4 menús desplegables, registro con usuario+mail y empresas con nombre+rif+condición."""
        self.assertEqual(len(MODULOS), 12)
        client = Client()
        client.login(usuario='contador_test', password='ContadorPass123!')

        res = client.get(reverse('empresas:resumen'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'CUENTA')
        self.assertContains(res, '1. CONTABILIDAD FISCAL')
        self.assertContains(res, '2. PLANIFICACIÓN FISCAL')
        self.assertContains(res, '3. CONSULTAS FISCALES')
        for m in MODULOS:
            self.assertContains(res, m.nombre)

        # Registro de empresa en ventana dedicada (/empresas/nueva/): error marcado en el campo y luego éxito
        res_emp_err = client.post(reverse('empresas:crear'), {
            'nombre': 'Empresa RIF Malo',
            'rif': 'INVALIDO',
            'condicion': 'Contribuyente ordinario',
        })
        self.assertEqual(res_emp_err.status_code, 200)
        self.assertContains(res_emp_err, 'RIF inválido')

        res_emp_ok = client.post(reverse('empresas:crear'), {
            'nombre': 'Comercial Gamma C.A.',
            'rif': 'J-11223344-5',
            'condicion': 'Contribuyente ordinario',
        })
        self.assertEqual(res_emp_ok.status_code, 302)
        self.assertTrue(Empresa.objects.filter(rif='J-11223344-5').exists())

        # Registro de empresa solo con nombre, rif y condición
        res_emp = client.post(reverse('empresas:lista'), {
            'nombre': 'Comercial Beta C.A.',
            'rif': 'J-98765432-1',
            'condicion': 'Contribuyente ordinario',
        })
        self.assertEqual(res_emp.status_code, 302)
        self.assertTrue(Empresa.objects.filter(rif='J-98765432-1').exists())

        # Registro de usuario con usuario, email, plan y clave (envía correo de bienvenida y activa prueba de 15 días)
        PlanSuscripcion.asegurar_por_defecto()
        plan_pro = PlanSuscripcion.objects.get(codigo='PRO')
        mail.outbox.clear()
        client_anon = Client()
        res_reg = client_anon.post(reverse('usuarios:registro'), {
            'nombre': 'Nuevo Contador',
            'cedula': 'V-18456789',
            'telefono': '0414-1234567',
            'estado_venezuela': 'Distrito Capital',
            'direccion': 'Av. Francisco de Miranda, Chacao',
            'usuario': 'nuevo_user',
            'email': 'nuevo@test.com',
            'plan': plan_pro.pk,
            'clave1': 'ClaveSegura123!',
            'clave2': 'ClaveSegura123!',
            'acepta_terminos': 'on',
        })
        self.assertEqual(res_reg.status_code, 302)
        nuevo_u = Usuario.objects.get(usuario='nuevo_user', email='nuevo@test.com')
        self.assertTrue(nuevo_u.terminos_aceptados)
        self.assertEqual(nuevo_u.cedula, 'V-18456789')
        self.assertTrue(nuevo_u.suscripcion_activa)
        self.assertEqual(nuevo_u.suscripcion.plan, plan_pro)
        self.assertEqual(nuevo_u.suscripcion.vence, timezone.localdate() + timedelta(days=15))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Bienvenido', mail.outbox[0].subject)

        # Recuperación con correo no registrado -> no envía correo y muestra mensaje al usuario
        mail.outbox.clear()
        res_no_reg = client_anon.post(reverse('usuarios:recuperar'), {
            'email': 'noexiste@test.com',
        })
        self.assertEqual(res_no_reg.status_code, 200)
        self.assertContains(res_no_reg, 'no se encuentra registrado')
        self.assertEqual(len(mail.outbox), 0)

        # Recuperación de clave por correo (envía enlace por email y NO lo expone en la página)
        mail.outbox.clear()
        res_rec = client_anon.post(reverse('usuarios:recuperar'), {
            'email': 'nuevo@test.com',
        })
        self.assertEqual(res_rec.status_code, 200)
        self.assertContains(res_rec, 'Correo de recuperación enviado')
        self.assertNotContains(res_rec, '/recuperar-clave/')
        self.assertEqual(len(mail.outbox), 1)
        correo_rec = mail.outbox[0]
        self.assertEqual(correo_rec.to, ['nuevo@test.com'])
        self.assertIn('notificaciones@ficonti.net', correo_rec.from_email)
        self.assertTrue(correo_rec.alternatives)

        # Usar el enlace recibido por correo para restablecer la clave
        m_link = re.search(r'https?://[^/\s]+(/recuperar-clave/[^\s]+)', correo_rec.body)
        self.assertIsNotNone(m_link, 'El correo debe incluir el enlace de recuperación')
        mail.outbox.clear()
        res_reset = client_anon.post(m_link.group(1), {
            'clave1': 'NuevaClave2026!',
            'clave2': 'NuevaClave2026!',
        })
        self.assertEqual(res_reset.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Clave de acceso actualizada', mail.outbox[0].subject)
        nuevo_user = Usuario.objects.get(usuario='nuevo_user')
        self.assertTrue(nuevo_user.check_password('NuevaClave2026!'))

        # API de Tasa del Banco Central de Venezuela (BCV)
        res_bcv = client.get(reverse('core:api_tasa_bcv'))
        self.assertEqual(res_bcv.status_code, 200)
        data_bcv = res_bcv.json()
        self.assertTrue(data_bcv['ok'])
        self.assertGreater(float(data_bcv['usd']), 0)
        self.assertGreater(float(data_bcv['eur']), 0)

    def test_notificaciones_correo_suscripcion_y_pagos(self):
        """Verifica que el panel de superadmin envía notificaciones por correo en pagos y cambios de suscripción."""
        client = Client()
        client.post(reverse('superadmin:login'), {
            'usuario': 'superadmin_test',
            'clave': 'AdminPass123!',
        })

        # Suspender suscripción -> envía notificación
        mail.outbox.clear()
        res_susp = client.post(reverse('superadmin:contador_alternar', args=[self.contador.pk]))
        self.assertEqual(res_susp.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['contador@test.com'])
        self.assertIn('Suscripción suspendida', mail.outbox[0].subject)

        # Registrar pago -> envía notificación de pago aprobado
        mail.outbox.clear()
        res_pago = client.post(reverse('superadmin:contador_pago', args=[self.contador.pk]), {
            'ciclo': 'mensual',
            'monto': '10.00',
            'moneda': 'USD',
            'dias': '30',
            'metodo': 'pago_movil',
            'referencia': 'REF-998877',
            'nota': 'Pago de prueba',
        })
        self.assertEqual(res_pago.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['contador@test.com'])
        self.assertIn('Pago aprobado', mail.outbox[0].subject)
        self.assertIn('REF-998877', mail.outbox[0].body)

    def test_registro_requiere_plan_y_prueba_configurable_superadmin(self):
        """Verifica que el registro exige plan y respeta los días de prueba configurados en SuperAdmin."""
        PlanSuscripcion.asegurar_por_defecto()
        plan_starter = PlanSuscripcion.objects.get(codigo='STARTER')

        # 1. Sin plan seleccionado debe fallar el registro
        client_anon = Client()
        # Verificación en tiempo real de usuario disponible / ocupado
        res_u_ocupado = client_anon.get(reverse('usuarios:verificar_usuario'), {'usuario': 'contador_test'})
        self.assertEqual(res_u_ocupado.status_code, 200)
        self.assertFalse(res_u_ocupado.json()['disponible'])
        res_u_libre = client_anon.get(reverse('usuarios:verificar_usuario'), {'usuario': 'usuario_libre_2026'})
        self.assertEqual(res_u_libre.status_code, 200)
        self.assertTrue(res_u_libre.json()['disponible'])
        res_u_enie = client_anon.get(reverse('usuarios:verificar_usuario'), {'usuario': 'peña_2026'})
        self.assertEqual(res_u_enie.status_code, 200)
        self.assertTrue(res_u_enie.json()['disponible'])
        res_u_corto = client_anon.get(reverse('usuarios:verificar_usuario'), {'usuario': 'ab'})
        self.assertFalse(res_u_corto.json()['valido'])
        res_sin_plan = client_anon.post(reverse('usuarios:registro'), {
            'usuario': 'sin_plan_user',
            'email': 'sinplan@test.com',
            'clave1': 'ClaveSegura123!',
            'clave2': 'ClaveSegura123!',
        })
        self.assertEqual(res_sin_plan.status_code, 200)
        self.assertFalse(Usuario.objects.filter(usuario='sin_plan_user').exists())

        # 2. SuperAdmin cambia los días de prueba gratuita a 7 días y define términos
        client_sa = Client()
        client_sa.post(reverse('superadmin:login'), {
            'usuario': 'superadmin_test',
            'clave': 'AdminPass123!',
        })
        res_cfg = client_sa.post(reverse('superadmin:planes_cobro'), {
            'moneda': 'USD',
            'dias_prueba_gratuita': '7',
            'terminos_condiciones': 'TERMINOS PERSONALIZADOS FICONTI VE',
        })
        self.assertEqual(res_cfg.status_code, 302)
        self.assertEqual(ConfiguracionPago.obtener().dias_prueba_gratuita, 7)

        res_get_reg = client_anon.get(reverse('usuarios:registro'))
        self.assertContains(res_get_reg, 'TERMINOS PERSONALIZADOS FICONTI VE')

        # Sin aceptar términos no debe registrarse
        res_sin_term = client_anon.post(reverse('usuarios:registro'), {
            'nombre': 'Prueba Siete',
            'cedula': 'V-20111222',
            'telefono': '0414-7654321',
            'estado_venezuela': 'Miranda',
            'direccion': 'Los Palos Grandes',
            'usuario': 'prueba_7d',
            'email': 'prueba7@test.com',
            'plan': plan_starter.pk,
            'clave1': 'ClaveSegura123!',
            'clave2': 'ClaveSegura123!',
        })
        self.assertEqual(res_sin_term.status_code, 200)
        self.assertFalse(Usuario.objects.filter(usuario='prueba_7d').exists())

        res_reg_7 = client_anon.post(reverse('usuarios:registro'), {
            'nombre': 'Prueba Siete',
            'cedula': 'V-20111222',
            'telefono': '0414-7654321',
            'estado_venezuela': 'Miranda',
            'direccion': 'Los Palos Grandes',
            'usuario': 'prueba_7d',
            'email': 'prueba7@test.com',
            'plan': plan_starter.pk,
            'clave1': 'ClaveSegura123!',
            'clave2': 'ClaveSegura123!',
            'acepta_terminos': 'on',
        })
        self.assertEqual(res_reg_7.status_code, 302)
        u7 = Usuario.objects.get(usuario='prueba_7d')
        self.assertTrue(u7.suscripcion_activa)
        self.assertEqual(u7.suscripcion.plan, plan_starter)
        self.assertEqual(u7.suscripcion.vence, timezone.localdate() + timedelta(days=7))

        # 3. Con 0 días de prueba, la cuenta nueva inicia bloqueada por pago
        client_sa.post(reverse('superadmin:planes_cobro'), {
            'moneda': 'USD',
            'dias_prueba_gratuita': '0',
        })
        client_anon2 = Client()
        res_reg_0 = client_anon2.post(reverse('usuarios:registro'), {
            'nombre': 'Sin Prueba',
            'cedula': 'E-81234567',
            'telefono': '0412-9998877',
            'estado_venezuela': 'Zulia',
            'direccion': 'Av. Bella Vista, Maracaibo',
            'usuario': 'sin_prueba',
            'email': 'sinprueba@test.com',
            'plan': plan_starter.pk,
            'clave1': 'ClaveSegura123!',
            'clave2': 'ClaveSegura123!',
            'acepta_terminos': 'on',
        })
        self.assertEqual(res_reg_0.status_code, 302)
        u0 = Usuario.objects.get(usuario='sin_prueba')
        self.assertFalse(u0.suscripcion_activa)
        self.assertEqual(u0.suscripcion.plan, plan_starter)

        # 4. La vista de planes incluye el input de moneda y guardar sin enviarlo no falla
        res_planes_get = client_sa.get(reverse('superadmin:planes'))
        self.assertContains(res_planes_get, 'name="moneda"')
        res_sin_moneda = client_sa.post(reverse('superadmin:planes_cobro'), {
            'dias_prueba_gratuita': '5',
        })
        self.assertEqual(res_sin_moneda.status_code, 302)
        cfg = ConfiguracionPago.obtener()
        self.assertEqual(cfg.dias_prueba_gratuita, 5)
        self.assertEqual(cfg.moneda, 'USD')

        # 5. Guardar solo los días de prueba gratuita sin enviar el resto del formulario ni borrar términos
        res_solo_dias = client_sa.post(reverse('superadmin:planes_cobro'), {
            '_accion': 'prueba_gratuita',
            'dias_prueba_gratuita': '12',
        })
        self.assertEqual(res_solo_dias.status_code, 302)
        cfg.refresh_from_db()
        self.assertEqual(cfg.dias_prueba_gratuita, 12)
        self.assertEqual(cfg.moneda, 'USD')
