from django.test import Client, TestCase
from django.urls import reverse

from apps.superadmin.models import SuperAdmin
from apps.usuarios.models import Usuario


class SingleSessionTests(TestCase):
    def setUp(self):
        self.password = 'ClaveSegura123'
        self.user = Usuario.objects.create_user(
            usuario='contador1',
            password=self.password,
            nombre='Contador Prueba',
            email='contador1@example.com',
        )

    def test_nuevo_navegador_cierra_sesion_anterior(self):
        navegador_1 = Client()
        navegador_2 = Client()

        # Navegador 1 inicia sesión
        resp1 = navegador_1.post(reverse('usuarios:login'), {
            'usuario': 'contador1',
            'clave': self.password,
        })
        self.assertEqual(resp1.status_code, 302)
        self.assertEqual(navegador_1.get(reverse('usuarios:mi_cuenta')).status_code, 200)

        # Navegador 2 inicia sesión con el mismo usuario
        resp2 = navegador_2.post(reverse('usuarios:login'), {
            'usuario': 'contador1',
            'clave': self.password,
        })
        self.assertEqual(resp2.status_code, 302)

        # Navegador 2 sigue activo
        self.assertEqual(navegador_2.get(reverse('usuarios:mi_cuenta')).status_code, 200)
        self.assertEqual(
            navegador_2.get(reverse('usuarios:verificar_sesion'), HTTP_X_REQUESTED_WITH='XMLHttpRequest').status_code,
            200,
        )

        # Navegador 1 recibe 401 en el heartbeat y es cerrado automáticamente
        resp_hb = navegador_1.get(
            reverse('usuarios:verificar_sesion'),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_hb.status_code, 401)
        self.assertFalse(resp_hb.json()['activa'])

        # Navegador 2 sigue autenticado tras el cierre automático de Navegador 1
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.session_key)
        self.assertEqual(navegador_2.get(reverse('usuarios:mi_cuenta')).status_code, 200)

    def test_navegador_anterior_redirige_a_login_en_navegacion_normal(self):
        navegador_1 = Client()
        navegador_2 = Client()

        navegador_1.force_login(self.user)
        navegador_2.force_login(self.user)

        resp = navegador_1.get(reverse('usuarios:mi_cuenta'), follow=True)
        self.assertRedirects(resp, reverse('usuarios:login'))

        # Navegador 2 permanece autenticado
        self.assertEqual(navegador_2.get(reverse('usuarios:mi_cuenta')).status_code, 200)

    def test_logout_manual_limpia_session_key(self):
        navegador = Client()
        navegador.force_login(self.user)
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.session_key)

        navegador.post(reverse('usuarios:logout'))
        self.user.refresh_from_db()
        self.assertIsNone(self.user.session_key)

    def test_superadmin_sesion_unica_entre_navegadores(self):
        sa = SuperAdmin.objects.create_superadmin(
            usuario='admin1',
            password=self.password,
            nombre='Admin Prueba',
        )
        nav_1 = Client()
        nav_2 = Client()

        nav_1.post(reverse('superadmin:login'), {'usuario': 'admin1', 'clave': self.password})
        self.assertEqual(nav_1.get(reverse('superadmin:panel')).status_code, 200)

        nav_2.post(reverse('superadmin:login'), {'usuario': 'admin1', 'clave': self.password})
        self.assertEqual(nav_2.get(reverse('superadmin:panel')).status_code, 200)

        # La sesión anterior del superadmin queda invalidada
        resp_1 = nav_1.get(reverse('superadmin:panel'))
        self.assertEqual(resp_1.status_code, 302)
        self.assertIn(reverse('superadmin:login'), resp_1.url)

        sa.refresh_from_db()
        self.assertIsNotNone(sa.session_key)
