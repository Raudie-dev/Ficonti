import re

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.tokens import default_token_generator
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.encoding import force_bytes, force_str
from django.utils.http import url_has_allowed_host_and_scheme, urlsafe_base64_decode, urlsafe_base64_encode
from django.views.decorators.http import require_GET, require_POST

from apps.core.emails import (
    enviar_notificacion_bienvenida,
    enviar_notificacion_clave_actualizada,
    enviar_recuperacion_clave,
)
from apps.core.utils import ControlIntentos
from apps.core.validators import USUARIO_MENSAJE, USUARIO_REGEX
from apps.suscripciones.models import ConfiguracionPago, PlanSuscripcion

from .forms import (
    CambiarClaveForm,
    LoginForm,
    PerfilForm,
    RecuperarClaveMailForm,
    RegistroForm,
    RestablecerClaveForm,
)
from .models import Usuario


def _siguiente(request, user=None, defecto=None):
    nxt = request.POST.get('next') or request.GET.get('next')
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        return nxt
    if defecto:
        return defecto
    if user is not None:
        if user.empresas.exists() and user.suscripcion_activa:
            return 'empresas:resumen'
        return 'empresas:lista'
    return 'core:inicio'


def login_view(request):
    """Ingreso de usuarios (contadores, administradores, economistas)."""
    if request.user.is_authenticated:
        return redirect(_siguiente(request, user=request.user))
    form = LoginForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        usuario = form.cleaned_data['usuario'].strip().lower()
        control = ControlIntentos(request, 'usuario', usuario)
        if control.bloqueado:
            messages.error(request, 'Demasiados intentos. Espere unos segundos e intente de nuevo.')
        else:
            user = authenticate(request, username=usuario, password=form.cleaned_data['clave'])
            if user is not None:
                control.exito()
                login(request, user)
                messages.success(request, f'Bienvenido, {user.get_short_name()}.')
                if not user.suscripcion_activa:
                    messages.warning(request, 'Su suscripción no está activa. Revise las instrucciones de pago.')
                return redirect(_siguiente(request, user=user))
            control.fallo()
            messages.error(request, 'Usuario o clave incorrectos.')
    return render(request, 'usuarios/login.html', {'form': form, 'next': request.GET.get('next', '')})


@require_POST
def logout_view(request):
    logout(request)
    return redirect('usuarios:login')


def verificar_sesion_view(request):
    """Endpoint ligero para verificar si la sesión actual sigue siendo la única activa."""
    if request.user.is_authenticated:
        return JsonResponse({'activa': True})
    return JsonResponse({'activa': False}, status=401)


def registro_view(request):
    """Registro de usuario con Usuario, Correo, Plan y Clave (incluye prueba gratuita configurable)."""
    if request.user.is_authenticated:
        return redirect(_siguiente(request, user=request.user))
    config = ConfiguracionPago.obtener()
    dias_prueba = int(config.dias_prueba_gratuita or 0)
    initial = {}
    plan_param = (request.GET.get('plan') or '').strip()
    if plan_param and request.method != 'POST':
        PlanSuscripcion.asegurar_por_defecto()
        plan_sel = PlanSuscripcion.objects.filter(activo=True, codigo__iexact=plan_param).first()
        if not plan_sel and plan_param.isdigit():
            plan_sel = PlanSuscripcion.objects.filter(activo=True, pk=int(plan_param)).first()
        if plan_sel:
            initial['plan'] = plan_sel.pk

    form = RegistroForm(request.POST or None, initial=initial)
    if request.method == 'POST':
        if form.is_valid():
            user = form.save()
            plan = form.cleaned_data.get('plan')
            url_login = request.build_absolute_uri(reverse('usuarios:login'))
            enviar_notificacion_bienvenida(user, url_login=url_login)
            login(request, user, backend='django.contrib.auth.backends.ModelBackend')
            if dias_prueba > 0:
                messages.success(
                    request,
                    f'Cuenta creada con {plan.nombre}. Tienes {dias_prueba} días de prueba gratuita. Registra tu primera empresa.',
                )
            else:
                messages.success(
                    request,
                    f'Cuenta creada con {plan.nombre}. Completa el pago para activar los módulos.',
                )
            return redirect('core:inicio')
        messages.error(request, 'Revise los datos del formulario.')
    return render(request, 'usuarios/registro.html', {
        'form': form,
        'planes': form.fields['plan'].queryset,
        'dias_prueba': dias_prueba,
        'terminos_texto': config.terminos_efectivos,
    })


@require_GET
def verificar_usuario_view(request):
    """Comprueba en tiempo real si un nombre de usuario es válido y está disponible."""
    usuario = (request.GET.get('usuario') or '').strip().lower()
    if not usuario:
        return JsonResponse({'disponible': False, 'valido': False, 'mensaje': ''})
    if not re.fullmatch(USUARIO_REGEX, usuario):
        return JsonResponse({'disponible': False, 'valido': False, 'mensaje': USUARIO_MENSAJE})
    ocupado = Usuario.objects.filter(usuario__iexact=usuario).exists()
    if ocupado:
        return JsonResponse({'disponible': False, 'valido': True, 'mensaje': 'Ese usuario ya está en uso.'})
    return JsonResponse({'disponible': True, 'valido': True, 'mensaje': 'Usuario disponible'})


def recuperar_view(request):
    """Recuperación de clave por correo electrónico."""
    form = RecuperarClaveMailForm(request.POST or None)
    enviado = False
    correo_enviado = ''
    error_recuperacion = ''
    if request.method == 'POST' and form.is_valid():
        email = form.cleaned_data['email'].strip().lower()
        usuario_txt = (form.cleaned_data.get('usuario') or '').strip().lower()
        qs = Usuario.objects.filter(email__iexact=email)
        if usuario_txt:
            qs = qs.filter(usuario__iexact=usuario_txt)
        user = qs.first()
        if user is None:
            error_recuperacion = 'Ese correo electrónico no se encuentra registrado en el sistema.'
            form.add_error('email', error_recuperacion)
            messages.error(request, error_recuperacion)
        elif not user.is_active:
            error_recuperacion = 'La cuenta asociada a ese correo está deshabilitada. Contacte al administrador.'
            messages.error(request, error_recuperacion)
        else:
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            token = default_token_generator.make_token(user)
            path_reset = reverse('usuarios:restablecer_clave', kwargs={'uidb64': uid, 'token': token})
            enlace_recuperacion = request.build_absolute_uri(path_reset)
            if enviar_recuperacion_clave(user, enlace_recuperacion):
                enviado = True
                correo_enviado = user.email
                messages.success(
                    request,
                    f'Enviamos las instrucciones de recuperación a {user.email}. Revise su bandeja de entrada o spam.',
                )
            else:
                error_recuperacion = 'No se pudo enviar el correo de recuperación en este momento. Intente nuevamente más tarde.'
                messages.error(request, error_recuperacion)
    return render(request, 'usuarios/recuperar.html', {
        'form': form,
        'enviado': enviado,
        'correo_enviado': correo_enviado,
        'error_recuperacion': error_recuperacion,
        'config_pago': ConfiguracionPago.obtener(),
    })


def restablecer_clave_view(request, uidb64, token):
    """Permite definir una nueva clave mediante el enlace enviado al correo."""
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = Usuario.objects.get(pk=uid, is_active=True)
    except (TypeError, ValueError, OverflowError, Usuario.DoesNotExist):
        user = None

    token_valido = user is not None and default_token_generator.check_token(user, token)
    form = RestablecerClaveForm(request.POST or None)

    if token_valido and request.method == 'POST' and form.is_valid():
        form._validar_clave(user)
        if not form.errors:
            user.set_password(form.cleaned_data['clave1'])
            user.save()
            enviar_notificacion_clave_actualizada(user)
            messages.success(request, 'Su clave ha sido actualizada. Ya puede iniciar sesión.')
            return redirect('usuarios:login')

    return render(request, 'usuarios/restablecer.html', {
        'form': form,
        'token_valido': token_valido,
        'usuario_obj': user,
    })


@login_required
def mi_cuenta_view(request):
    perfil_form = PerfilForm(instance=request.user, prefix='perfil')
    clave_form = CambiarClaveForm(request.user, prefix='clave')
    if request.method == 'POST':
        accion = request.POST.get('accion')
        if accion == 'perfil':
            perfil_form = PerfilForm(request.POST, instance=request.user, prefix='perfil')
            if perfil_form.is_valid():
                perfil_form.save()
                messages.success(request, 'Datos actualizados.')
                return redirect('usuarios:mi_cuenta')
            messages.error(request, 'Revise los datos del perfil.')
        elif accion == 'clave':
            clave_form = CambiarClaveForm(request.user, request.POST, prefix='clave')
            if clave_form.is_valid():
                user = clave_form.save()
                update_session_auth_hash(request, user)
                enviar_notificacion_clave_actualizada(user)
                messages.success(request, 'Clave actualizada.')
                return redirect('usuarios:mi_cuenta')
            messages.error(request, 'No se pudo cambiar la clave. Revise los campos.')
    return render(request, 'usuarios/mi_cuenta.html', {
        'perfil_form': perfil_form,
        'clave_form': clave_form,
        'suscripcion': getattr(request.user, 'suscripcion', None),
        'config_pago': ConfiguracionPago.obtener(),
    })
