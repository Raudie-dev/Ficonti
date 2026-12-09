import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.empresas.models import DatoModulo, Empresa, EstadoModulo

from .models import ConversacionIA, MensajeIA
from .rag import recuperar_contexto_rag
from .services import construir_mensajes_deepseek

User = get_user_model()


class AsistenteIARagTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            usuario='contador_rag',
            nombre='Contador Prueba',
            email='rag@example.com',
            password='Password123!',
        )
        # Activar suscripción si existe el modelo
        if hasattr(self.user, 'suscripcion'):
            from datetime import timedelta
            from django.utils import timezone
            self.user.suscripcion.activo = True
            self.user.suscripcion.vence = timezone.localdate() + timedelta(days=30)
            self.user.suscripcion.save()

        self.empresa = Empresa.objects.create(
            usuario=self.user,
            nombre='Inversiones Andes C.A.',
            rif='J-30123456-7',
            condicion='Sujeto pasivo especial',
            moneda='VES',
        )
        EstadoModulo.objects.create(
            empresa=self.empresa,
            modulo='est',
            estado='ok',
            detalle='Declaración estimada lista',
        )
        DatoModulo.objects.create(
            empresa=self.empresa,
            clave='islr_ve_estimada_active_v1',
            valor=json.dumps({
                'razon': 'Inversiones Andes C.A.',
                'rif': 'J-30123456-7',
                'enr': 125000.50,
                'total': 34500.00,
                'paid': 10000.00,
            }),
        )

    def test_rag_recupera_contexto_empresa_y_modulo(self):
        contexto, fuentes = recuperar_contexto_rag(
            self.user,
            '¿Cuál es el total estimado de ISLR para Inversiones Andes?',
            empresa_id=self.empresa.pk,
        )
        self.assertIn('Inversiones Andes C.A.', contexto)
        self.assertIn('J-30123456-7', contexto)
        self.assertIn('34,500.00', contexto)
        self.assertTrue(any(f['codigo'] == 'est' for f in fuentes))

    def test_construir_mensajes_incluye_system_y_rag(self):
        mensajes = construir_mensajes_deepseek(
            '¿Cuánto falta por pagar?',
            'Contexto de prueba',
            historial=[{'role': 'user', 'content': 'Hola'}, {'role': 'assistant', 'content': 'Hola'}],
        )
        self.assertEqual(mensajes[0]['role'], 'system')
        self.assertIn('Contexto de prueba', mensajes[0]['content'])
        self.assertEqual(mensajes[-1]['role'], 'user')
        self.assertEqual(mensajes[-1]['content'], '¿Cuánto falta por pagar?')

    def test_vista_asistente_y_stream_mocked(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse('asistente_ia:index'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Inversiones Andes C.A.')

        with patch('apps.asistente_ia.views.stream_deepseek_chat', return_value=iter(['Hola ', 'contador.'])):
            stream_resp = self.client.post(
                reverse('asistente_ia:api_chat'),
                data=json.dumps({
                    'mensaje': 'Dame el estatus de Inversiones Andes',
                    'empresa_id': self.empresa.pk,
                }),
                content_type='application/json',
            )
            self.assertEqual(stream_resp.status_code, 200)
            contenido = b''.join(stream_resp.streaming_content).decode('utf-8')
            self.assertIn('event: meta', contenido)
            self.assertIn('event: delta', contenido)
            self.assertIn('Hola ', contenido)
            self.assertIn('event: done', contenido)

        self.assertEqual(ConversacionIA.objects.filter(usuario=self.user).count(), 1)
        self.assertEqual(MensajeIA.objects.count(), 2)

    def test_mcp_ui_widget_tasas_cambio(self):
        self.client.force_login(self.user)
        with patch('apps.asistente_ia.views.stream_deepseek_chat', return_value=iter(['Aquí tienes la gráfica de tasas.'])):
            resp = self.client.post(
                reverse('asistente_ia:api_chat'),
                data=json.dumps({
                    'mensaje': 'Muéstrame la gráfica de las tasas de cambio BCV actuales',
                    'empresa_id': self.empresa.pk,
                }),
                content_type='application/json',
            )
            self.assertEqual(resp.status_code, 200)
            contenido = b''.join(resp.streaming_content).decode('utf-8')
            self.assertIn('bcv_rates_chart', contenido)
            self.assertIn('ui_widgets', contenido)

        msg_ai = MensajeIA.objects.filter(rol='assistant').last()
        self.assertTrue(msg_ai.ui_widgets)
        self.assertEqual(msg_ai.ui_widgets[0]['type'], 'bcv_rates_chart')
