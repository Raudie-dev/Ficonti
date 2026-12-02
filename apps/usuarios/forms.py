from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import PasswordChangeForm
from django.utils import timezone

from apps.core.utils import BootstrapFormMixin
from apps.core.validators import validar_cedula_ve, validar_telefono
from apps.suscripciones.models import ConfiguracionPago, PlanSuscripcion, Suscripcion

from .models import Usuario


class LoginForm(BootstrapFormMixin, forms.Form):
    usuario = forms.CharField(
        label='Usuario', max_length=20,
        widget=forms.TextInput(attrs={'autocomplete': 'username', 'autofocus': True, 'placeholder': 'Su usuario'}),
    )
    clave = forms.CharField(
        label='Clave', strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password', 'placeholder': '••••••••'}),
    )


class ClavesMixin(forms.Form):
    """Clave + confirmación con los validadores de Django."""

    clave1 = forms.CharField(
        label='Clave', strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password', 'placeholder': 'Mínimo 8, con letras y números'}),
    )
    clave2 = forms.CharField(
        label='Repetir clave', strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
    )

    def clean_clave2(self):
        c1, c2 = self.cleaned_data.get('clave1'), self.cleaned_data.get('clave2')
        if c1 and c2 and c1 != c2:
            raise forms.ValidationError('Las claves no coinciden.')
        return c2

    def _validar_clave(self, usuario_obj):
        clave = self.cleaned_data.get('clave2')
        if clave:
            try:
                password_validation.validate_password(clave, usuario_obj)
            except forms.ValidationError as e:
                self.add_error('clave1', e)


class RegistroForm(BootstrapFormMixin, ClavesMixin, forms.ModelForm):
    """Registro de usuario adaptado a Venezuela con selección de plan y términos."""

    plan = forms.ModelChoiceField(
        label='Plan de suscripción',
        queryset=PlanSuscripcion.objects.none(),
        empty_label=None,
        error_messages={'required': 'Selecciona un plan para continuar.'},
    )
    acepta_terminos = forms.BooleanField(
        label='Acepto los términos y condiciones',
        required=True,
        error_messages={'required': 'Debe aceptar los términos y condiciones para crear su cuenta.'},
    )

    class Meta:
        model = Usuario
        fields = ['nombre', 'cedula', 'telefono', 'estado_venezuela', 'direccion', 'cpc', 'usuario', 'email']
        widgets = {
            'nombre': forms.TextInput(attrs={'autocomplete': 'name', 'placeholder': 'Ej. María Rodríguez'}),
            'cedula': forms.TextInput(attrs={'placeholder': 'Ej. V-18456789'}),
            'telefono': forms.TextInput(attrs={'type': 'tel', 'placeholder': 'Ej. 0414-1234567', 'autocomplete': 'tel'}),
            'direccion': forms.TextInput(attrs={'placeholder': 'Municipio, parroquia, avenida / edificio'}),
            'cpc': forms.TextInput(attrs={'placeholder': 'Ej. 1060 (opcional)'}),
            'usuario': forms.TextInput(attrs={'autocomplete': 'username', 'placeholder': '4 a 20 letras o números'}),
            'email': forms.EmailInput(attrs={'autocomplete': 'email', 'placeholder': 'correo@ejemplo.com'}),
        }

    field_order = [
        'plan', 'nombre', 'cedula', 'telefono', 'cpc',
        'estado_venezuela', 'direccion', 'usuario', 'email',
        'clave1', 'clave2', 'acepta_terminos',
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        PlanSuscripcion.asegurar_por_defecto()
        qs = PlanSuscripcion.objects.filter(activo=True, mostrar_en_landing=True).order_by('orden', 'precio_mensual')
        if not qs.exists():
            qs = PlanSuscripcion.objects.filter(activo=True).order_by('orden', 'precio_mensual')
        self.fields['plan'].queryset = qs
        self.fields['email'].required = True
        self.fields['nombre'].required = True
        self.fields['cedula'].required = True
        self.fields['telefono'].required = True
        self.fields['estado_venezuela'].required = True
        self.fields['direccion'].required = True
        self.fields['cpc'].required = False

    def clean_usuario(self):
        u = self.cleaned_data['usuario'].strip().lower()
        if Usuario.objects.filter(usuario__iexact=u).exists():
            raise forms.ValidationError('Ese usuario ya está en uso.')
        return u

    def clean_email(self):
        e = (self.cleaned_data.get('email') or '').strip().lower()
        if not e:
            raise forms.ValidationError('Indique un correo electrónico para poder recuperar su clave.')
        return e

    def clean_nombre(self):
        n = (self.cleaned_data.get('nombre') or '').strip()
        if not n:
            raise forms.ValidationError('Indique su nombre y apellido.')
        return n

    def clean_cedula(self):
        return validar_cedula_ve(self.cleaned_data.get('cedula'))

    def clean_telefono(self):
        t = (self.cleaned_data.get('telefono') or '').strip()
        if not t:
            raise forms.ValidationError('Indique un número de teléfono venezolano.')
        return validar_telefono(t)

    def clean_direccion(self):
        d = (self.cleaned_data.get('direccion') or '').strip()
        if not d:
            raise forms.ValidationError('Indique su dirección en Venezuela.')
        return d

    def _post_clean(self):
        if not self.instance.nombre:
            self.instance.nombre = self.cleaned_data.get('usuario') or 'Usuario'
        super()._post_clean()
        self._validar_clave(self.instance)

    def save(self, commit=True):
        user = super().save(commit=False)
        if not user.nombre:
            user.nombre = user.usuario
        user.terminos_aceptados = True
        user.terminos_aceptados_en = timezone.now()
        user.set_password(self.cleaned_data['clave1'])
        if commit:
            user.save()
            plan = self.cleaned_data.get('plan')
            sus, _ = Suscripcion.objects.get_or_create(usuario=user)
            dias = ConfiguracionPago.obtener().dias_prueba_gratuita
            sus.activar_prueba(dias=dias, plan=plan)
        return user


class RecuperarClaveMailForm(BootstrapFormMixin, forms.Form):
    """Formulario para recuperar clave usando correo electrónico."""
    email = forms.EmailField(
        label='Correo electrónico registrado',
        widget=forms.EmailInput(attrs={'autocomplete': 'email', 'placeholder': 'correo@ejemplo.com', 'autofocus': True}),
    )
    usuario = forms.CharField(
        label='Usuario (opcional)',
        required=False,
        widget=forms.TextInput(attrs={'autocomplete': 'username', 'placeholder': 'Su nombre de usuario'}),
    )


class RestablecerClaveForm(BootstrapFormMixin, ClavesMixin):
    """Establece una nueva clave tras validar el enlace de correo."""
    pass


class PerfilForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Usuario
        fields = ['nombre', 'cedula', 'telefono', 'email', 'cpc', 'estado_venezuela', 'direccion']

    def clean_cedula(self):
        c = (self.cleaned_data.get('cedula') or '').strip()
        return validar_cedula_ve(c) if c else ''

    def clean_telefono(self):
        t = self.cleaned_data.get('telefono')
        return validar_telefono(t) if t else ''


class CambiarClaveForm(BootstrapFormMixin, PasswordChangeForm):
    pass
