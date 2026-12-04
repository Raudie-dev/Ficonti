from apps.core.views_modulo import ModuloCalculadoraView, ModuloIndexView


class IndexView(ModuloIndexView):
    codigo = 'caja'


class CalculadoraView(ModuloCalculadoraView):
    codigo = 'caja'
    template_name = 'fiscal_caja/calculadora.html'
