import re

from django.core.exceptions import ValidationError


ESTADOS_VENEZUELA = [
    ('Distrito Capital', 'Distrito Capital'),
    ('Amazonas', 'Amazonas'),
    ('Anzoátegui', 'Anzoátegui'),
    ('Apure', 'Apure'),
    ('Aragua', 'Aragua'),
    ('Barinas', 'Barinas'),
    ('Bolívar', 'Bolívar'),
    ('Carabobo', 'Carabobo'),
    ('Cojedes', 'Cojedes'),
    ('Delta Amacuro', 'Delta Amacuro'),
    ('Falcón', 'Falcón'),
    ('Guárico', 'Guárico'),
    ('La Guaira', 'La Guaira'),
    ('Lara', 'Lara'),
    ('Mérida', 'Mérida'),
    ('Miranda', 'Miranda'),
    ('Monagas', 'Monagas'),
    ('Nueva Esparta', 'Nueva Esparta'),
    ('Portuguesa', 'Portuguesa'),
    ('Sucre', 'Sucre'),
    ('Táchira', 'Táchira'),
    ('Trujillo', 'Trujillo'),
    ('Yaracuy', 'Yaracuy'),
    ('Zulia', 'Zulia'),
]


class LetrasYNumerosValidator:
    """La clave debe contener al menos una letra y un número."""

    def validate(self, password, user=None):
        if not re.search(r'[A-Za-z]', password) or not re.search(r'\d', password):
            raise ValidationError(
                'La clave debe contener letras y números.',
                code='password_sin_letras_numeros',
            )

    def get_help_text(self):
        return 'La clave debe contener letras y números.'


USUARIO_REGEX = r'^[A-Za-zñÑ0-9._-]{4,20}$'
USUARIO_MENSAJE = 'El usuario debe tener de 4 a 20 letras, números, punto, guion o guion bajo.'


def validar_telefono(valor):
    limpio = re.sub(r'[^\d+]', '', valor or '')
    if not re.fullmatch(r'\+?\d{10,15}', limpio):
        raise ValidationError('Escriba un número de teléfono venezolano válido (ej. 0414-1234567).')
    return limpio


def validar_cedula_ve(valor):
    """Valida y normaliza una cédula venezolana (V-12345678 o E-12345678)."""
    bruto = (valor or '').strip().upper().replace('.', '').replace(' ', '').replace('-', '')
    if re.fullmatch(r'\d{6,9}', bruto):
        return f'V-{bruto}'
    m = re.fullmatch(r'([VE])(\d{6,9})', bruto)
    if not m:
        raise ValidationError('Cédula inválida. Use el formato V-12345678 o E-12345678.')
    return f'{m.group(1)}-{m.group(2)}'
