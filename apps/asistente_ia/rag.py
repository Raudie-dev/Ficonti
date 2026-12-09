"""
Motor RAG (Retrieval-Augmented Generation) para TributoVE.

Indexa en memoria por solicitud la información real del usuario (empresas,
estatus de módulos, cálculos guardados en ``DatoModulo``, tasas BCV y
conocimiento funcional de los módulos tributarios), fragmenta en documentos
semánticos y recupera los fragmentos más relevantes mediante puntuación BM25
con expansión de sinónimos fiscales venezolanos.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from apps.core.bcv import obtener_tasas_bcv
from apps.core.modulos import MODULOS, MODULOS_RESUMEN, obtener_modulo
from apps.empresas.models import Empresa

STOPWORDS_ES = {
    'a', 'al', 'algo', 'algunas', 'algunos', 'ante', 'antes', 'como', 'con',
    'contra', 'cual', 'cuales', 'cuando', 'de', 'del', 'desde', 'donde', 'dos',
    'el', 'ella', 'ellas', 'ellos', 'en', 'entre', 'era', 'eres', 'es', 'esa',
    'esas', 'ese', 'eso', 'esos', 'esta', 'estaba', 'estado', 'estan', 'estar',
    'estas', 'este', 'esto', 'estos', 'fue', 'fueron', 'fui', 'ha', 'haber',
    'habia', 'hace', 'hacer', 'hacia', 'han', 'hasta', 'hay', 'la', 'las', 'le',
    'les', 'lo', 'los', 'mas', 'me', 'mi', 'mis', 'mucho', 'muy', 'nada', 'ni',
    'no', 'nos', 'nosotros', 'nuestra', 'nuestro', 'o', 'otra', 'otro', 'para',
    'pero', 'poco', 'por', 'porque', 'que', 'quien', 'quienes', 'se', 'sea',
    'segun', 'ser', 'si', 'sin', 'sobre', 'solo', 'somos', 'son', 'soy', 'su',
    'sus', 'tal', 'tambien', 'te', 'tenia', 'ti', 'tiene', 'tienen', 'todo',
    'todos', 'tu', 'tus', 'un', 'una', 'unas', 'uno', 'unos', 'usted', 'ustedes',
    'va', 'vamos', 'van', 'ver', 'vez', 'y', 'ya', 'yo', 'cuales', 'dime',
    'puedes', 'necesito', 'quiero', 'saber', 'mostrar', 'muestra', 'explica',
}

SINONIMOS_FISCALES: dict[str, list[str]] = {
    'islr': ['estimada', 'conciliacion', 'ari', 'retenciones', 'renta', 'ut', 'declaracion'],
    'estimada': ['islr', 'rlislr', 'anticipo', 'enriquecimiento', 'rebajas', 'excedente'],
    'retencion': ['retenciones', 'islr', 'iva', '1808', 'agente', 'spe'],
    'retenciones': ['retencion', 'islr', 'iva', '1808', 'agente', 'spe'],
    'patrimonio': ['igp', 'grandes', 'patrimonios', 'activos', 'pasivos', 'neto'],
    'igp': ['grandes', 'patrimonios', 'activos', 'pasivos'],
    'sancion': ['sanciones', 'cot', 'multa', 'seniat', 'interes', 'moratorio', 'ilicito'],
    'sanciones': ['sancion', 'cot', 'multa', 'seniat', 'interes', 'moratorio'],
    'multa': ['sanciones', 'cot', 'seniat', 'tributo'],
    'cot': ['sanciones', 'seniat', 'codigo', 'organico', 'tributario'],
    'banco': ['conciliacion', 'bancaria', 'cuentas', 'retenciones', 'ventas', 'cobros'],
    'bancaria': ['conciliacion', 'banco', 'cuentas', 'igtf'],
    'ingreso': ['ingresos', 'auditoria', 'gravables', 'abonos'],
    'ingresos': ['auditoria', 'gravables', 'abonos', 'ventas'],
    'planificacion': ['spe', 'plan', 'flujo', 'proyeccion'],
    'precio': ['precios', 'transferencia', 'ocde', 'vinculadas', 'intercuartil'],
    'precios': ['transferencia', 'ocde', 'vinculadas', 'intercuartil'],
    'calendario': ['obligaciones', 'vencimiento', 'fechas', 'spe', 'rif'],
    'bcv': ['tasa', 'dolar', 'usd', 'eur', 'euro', 'cop', 'moneda', 'cambio'],
    'tasa': ['bcv', 'dolar', 'usd', 'eur', 'moneda'],
    'dolar': ['bcv', 'usd', 'tasa'],
    'estatus': ['estado', 'avance', 'pendiente', 'realizado', 'proceso', 'resumen'],
    'pendiente': ['sin', 'iniciar', 'proceso', 'estatus', 'falta'],
    'ari': ['sueldos', 'salarios', 'trabajadores', 'porcentaje', 'retencion'],
    'caja': ['fiscal', 'igtf', 'pensiones', 'iva', 'saldo', 'seniat'],
    'igtf': ['caja', 'fiscal', 'divisas', 'impuesto'],
    'pensiones': ['caja', 'fiscal', 'nomina', 'bonos'],
}

# Mapeo de claves de DatoModulo (localStorage) a código de módulo
CLAVE_A_MODULO = {
    'islr_ve_estimada_active_v1': ('est', 'ISLR Estimada'),
    'igp_app_v1': ('igp', 'Grandes Patrimonios (IGP)'),
    'numera_islr_conciliacion_v2': ('cislr', 'Conciliación Fiscal Pro'),
    'ari_pro_v2': ('ari', 'Cálculo ARI'),
    'sanc_cot_v1': ('sanc', 'Simulador Sanciones COT'),
    'spe27': ('plan', 'Planificación Fiscal'),
    'cvapp': ('conc', 'Conciliación Bancaria'),
    'fcve5': ('caja', 'Caja Fiscal'),
}


@dataclass
class DocumentoRAG:
    id: str
    empresa_id: int | None
    empresa_nombre: str
    empresa_rif: str
    modulo_codigo: str
    modulo_nombre: str
    titulo: str
    contenido: str
    tags: list[str] = field(default_factory=list)
    siempre_incluir: bool = False


def normalizar_texto(texto: str) -> str:
    """Elimina tildes, pasa a minúsculas y limpia caracteres especiales."""
    if not texto:
        return ''
    nfd = unicodedata.normalize('NFD', texto)
    sin_tildes = ''.join(ch for ch in nfd if unicodedata.category(ch) != 'Mn')
    return sin_tildes.lower()


def tokenizar(texto: str, expandir: bool = False) -> list[str]:
    """Tokeniza texto normalizado filtrando stopwords; opcionalmente expande sinónimos."""
    norm = normalizar_texto(texto)
    tokens = re.findall(r'[a-z0-9]+', norm)
    filtrados = [t for t in tokens if len(t) > 1 and t not in STOPWORDS_ES]
    if not expandir:
        return filtrados
    expandidos = list(filtrados)
    for tok in filtrados:
        if tok in SINONIMOS_FISCALES:
            expandidos.extend(SINONIMOS_FISCALES[tok])
    return expandidos


def _to_float(val: Any, default: float = 0.0) -> float:
    """Convierte de forma segura cualquier valor (ignorando listas/dicts) a float."""
    if val is None or isinstance(val, (list, dict, bool)):
        return default
    if isinstance(val, (int, float)):
        return float(val)
    try:
        s = str(val).strip().replace(',', '')
        return float(s) if s else default
    except (TypeError, ValueError):
        return default


def _fmt_num(val: Any) -> str:
    if val is None or val == '' or isinstance(val, (list, dict, bool)):
        return '—'
    try:
        num = float(val)
        return f'{num:,.2f}'
    except (TypeError, ValueError):
        return str(val)


def _resumir_json_generico(data: Any, max_chars: int = 1400) -> str:
    """Convierte cualquier estructura JSON arbitraria en texto compacto legible."""
    if isinstance(data, dict):
        partes = []
        for k, v in list(data.items())[:25]:
            if isinstance(v, list):
                partes.append(f'{k}: [{len(v)} elementos]')
            elif isinstance(v, dict):
                sub = ', '.join(f'{sk}={sv}' for sk, sv in list(v.items())[:8] if not isinstance(sv, (dict, list)))
                partes.append(f'{k}: {{{sub}}}')
            else:
                partes.append(f'{k}: {v}')
        texto = ' | '.join(partes)
    elif isinstance(data, list):
        texto = f'Lista con {len(data)} registros. Muestra: ' + json.dumps(data[:3], ensure_ascii=False)
    else:
        texto = str(data)
    return texto[:max_chars]


def _extraer_resumen_dato_modulo(clave: str, raw_valor: str) -> tuple[str, str, str]:
    """
    Devuelve (modulo_codigo, modulo_nombre, texto_resumen) para un DatoModulo.
    """
    mod_cod, mod_nom = CLAVE_A_MODULO.get(clave, ('mod', clave))
    try:
        data = json.loads(raw_valor) if raw_valor else {}
    except (json.JSONDecodeError, TypeError):
        return mod_cod, mod_nom, f'Datos guardados ({clave}): {str(raw_valor)[:800]}'

    if clave == 'islr_ve_estimada_active_v1' and isinstance(data, dict):
        lineas = [
            f'Razón social en cálculo: {data.get("razon") or "—"} | RIF: {data.get("rif") or "—"}',
            f'Tipo contribuyente: {data.get("tipo") or "—"} | Inicio ejercicio: {data.get("inicio") or "—"}',
            f'Valor UT: {_fmt_num(data.get("ut"))} | Porcentaje aplicable: {data.get("porc", "—")}%',
            f'Enriquecimiento neto: {_fmt_num(data.get("enr"))} | Rebajas: {_fmt_num(data.get("reb"))}',
            f'Retenciones acumuladas: {_fmt_num(data.get("ret"))} | Excedente año anterior: {_fmt_num(data.get("exc"))}',
            f'Total impuesto estimado a pagar: {_fmt_num(data.get("total"))} | Pagado: {_fmt_num(data.get("paid"))}',
        ]
        return mod_cod, mod_nom, '\n'.join(lineas)

    if clave == 'igp_app_v1' and isinstance(data, dict):
        d = data.get('d') if isinstance(data.get('d'), dict) else {}
        activos = data.get('a') if isinstance(data.get('a'), list) else []
        pasivos = data.get('p') if isinstance(data.get('p'), list) else []
        sum_a = sum(_to_float(x.get('v', x.get('monto', x.get('valor', 0)))) for x in activos if isinstance(x, dict))
        sum_p = sum(_to_float(x.get('v', x.get('monto', x.get('valor', 0)))) for x in pasivos if isinstance(x, dict))
        lineas = [
            f'Configuración IGP: {_resumir_json_generico(d, 400)}' if d else 'Configuración IGP registrada.',
            f'Activos registrados: {len(activos)} partidas (suma referencial: {_fmt_num(sum_a)})',
            f'Pasivos registrados: {len(pasivos)} partidas (suma referencial: {_fmt_num(sum_p)})',
            f'Patrimonio neto referencial (Activos - Pasivos): {_fmt_num(sum_a - sum_p)}',
        ]
        if activos:
            muestra_a = [f"{x.get('n', x.get('nombre', x.get('desc', 'Activo')))}: {_fmt_num(x.get('v', x.get('monto', x.get('valor', 0))))}" for x in activos[:5] if isinstance(x, dict)]
            if muestra_a:
                lineas.append('Principales activos: ' + '; '.join(muestra_a))
        return mod_cod, mod_nom, '\n'.join(lineas)

    if clave == 'numera_islr_conciliacion_v2' and isinstance(data, dict):
        active_id = data.get('activeProfileId')
        profiles = data.get('profiles') or {}
        if isinstance(profiles, dict):
            prof_names = [f'{pid}' for pid in list(profiles.keys())[:5]]
            activo = profiles.get(active_id) if active_id in profiles else (next(iter(profiles.values()), {}) if profiles else {})
            resumen_activo = _resumir_json_generico(activo, 900) if isinstance(activo, dict) else ''
            lineas = [
                f'Perfiles de conciliación fiscal ISLR: {len(profiles)} ({", ".join(prof_names)}) | Perfil activo: {active_id or "—"}',
                f'Resumen perfil activo: {resumen_activo}',
            ]
            return mod_cod, mod_nom, '\n'.join(lineas)
        return mod_cod, mod_nom, _resumir_json_generico(data, 1200)

    if clave == 'ari_pro_v2' and isinstance(data, dict):
        cur = data.get('cur')
        cos = data.get('cos') if isinstance(data.get('cos'), list) else []
        lineas = [
            f'Periodo ARI activo: {cur or "—"} | Total trabajadores/colaboradores registrados: {len(cos)}',
        ]
        for c in cos[:8]:
            if isinstance(c, dict):
                nombre = c.get('n') or c.get('nombre') or c.get('nom') or 'Trabajador'
                pct = c.get('p') or c.get('pct') or c.get('porc') or '—'
                sueldo = c.get('s') or c.get('rem') or c.get('ingreso') or ''
                lineas.append(f'  - {nombre}: % retención={pct} | remuneración={_fmt_num(sueldo) if sueldo != "" else "—"}')
        if len(cos) > 8:
            lineas.append(f'  ... y {len(cos) - 8} trabajadores adicionales.')
        return mod_cod, mod_nom, '\n'.join(lineas)

    if clave == 'sanc_cot_v1' and isinstance(data, dict):
        lineas = [
            f'Última simulación de sanciones COT 2020:',
            f'Tipo de ilícito/parámetro (tr): {data.get("tr", "—")} | Monto base (mo): {_fmt_num(data.get("mo"))}',
            f'Fecha vencimiento (fv): {data.get("fv", "—")} | Fecha pago (fp): {data.get("fp", "—")}',
            f'Tasa/moneda (tc/tv/ta): {data.get("tc", "—")} / {data.get("tv", "—")} / {data.get("ta", "—")}',
        ]
        return mod_cod, mod_nom, '\n'.join(lineas)

    if clave == 'cvapp' and isinstance(data, dict):
        lineas = [f'Conciliación bancaria multicuenta: {_resumir_json_generico(data, 1100)}']
        return mod_cod, mod_nom, '\n'.join(lineas)

    if clave == 'spe27' and isinstance(data, dict):
        lineas = [f'Planificación fiscal SPE: {_resumir_json_generico(data, 1100)}']
        return mod_cod, mod_nom, '\n'.join(lineas)

    if clave == 'fcve5' and isinstance(data, dict):
        ops = data.get('ops') if isinstance(data.get('ops'), list) else []
        pag = data.get('pag') if isinstance(data.get('pag'), dict) else {}
        lineas = [
            f'Caja Fiscal (Año {data.get("anio", "—")} | Condición: {data.get("cond", "—")}):',
            f'Saldo disponible: {_fmt_num(data.get("saldo"))} | Crédito fiscal: {_fmt_num(data.get("cred"))}',
            f'Tasa hoy (tcH): {_fmt_num(data.get("tcH"))} | Tasa proyectada (tcP): {_fmt_num(data.get("tcP"))}',
            f'Operaciones registradas: {len(ops)} | Pagos registrados: {len(pag)}',
        ]
        return mod_cod, mod_nom, '\n'.join(lineas)

    return mod_cod, mod_nom, f'Datos guardados en {clave}: {_resumir_json_generico(data, 1100)}'


def construir_corpus_usuario(user, empresa_id: int | None = None) -> list[DocumentoRAG]:
    """
    Construye los fragmentos RAG para las empresas del usuario.
    Si ``empresa_id`` se especifica, prioriza e indexa esa empresa; si es None,
    indexa todas las empresas del usuario.
    """
    qs = Empresa.objects.filter(usuario=user).prefetch_related('estados', 'datos')
    if empresa_id:
        qs = qs.filter(pk=empresa_id)
    empresas = list(qs)

    docs: list[DocumentoRAG] = []

    # 1. Documento de contexto global / tasas BCV
    try:
        bcv = obtener_tasas_bcv(forzar=False, permitir_red=False)
    except Exception:
        bcv = {'usd': 0, 'eur': 0, 'cop': 0, 'ves_cop': 0, 'fecha': '—'}

    docs.append(DocumentoRAG(
        id='bcv_tasas',
        empresa_id=None,
        empresa_nombre='Sistema TributoVE',
        empresa_rif='BCV',
        modulo_codigo='bcv',
        modulo_nombre='Tasas Oficiales BCV',
        titulo='Tasas oficiales BCV vigentes en la plataforma',
        contenido=(
            f"Fecha de referencia BCV: {bcv.get('fecha', '—')}\n"
            f"Dólar Oficial (USD): Bs. {bcv.get('usd', 0)}\n"
            f"Euro Oficial (EUR/TCMMV): Bs. {bcv.get('eur', 0)}\n"
            f"Peso Colombiano (COP): Bs. {bcv.get('cop', 0)} (1 Bs ≈ {bcv.get('ves_cop', 0)} COP)"
        ),
        tags=['bcv', 'tasa', 'dolar', 'usd', 'eur', 'euro', 'cop', 'moneda', 'cambio'],
        siempre_incluir=True,
    ))

    # 2. Resumen del portafolio si no hay empresa específica o hay varias
    if not empresa_id and empresas:
        resumen_lineas = [f'El contador tiene {len(empresas)} empresa(s) registrada(s):']
        for emp in empresas:
            res = emp.resumen_estatus()
            resumen_lineas.append(
                f"- {emp.nombre} (RIF: {emp.rif}) | Condición: {emp.condicion} | "
                f"Moneda: {emp.moneda_simbolo} (tasa: {emp.tasa}) | Avance: {res['realizados']}/{res['aplican']} ({res['pct']}%)"
            )
        docs.append(DocumentoRAG(
            id='portafolio_empresas',
            empresa_id=None,
            empresa_nombre='Todas las empresas',
            empresa_rif='PORTAFOLIO',
            modulo_codigo='resumen',
            modulo_nombre='Resumen de Empresas',
            titulo='Listado general de empresas del contador',
            contenido='\n'.join(resumen_lineas),
            tags=['empresas', 'portafolio', 'resumen', 'rif', 'avance', 'estatus'],
            siempre_incluir=True,
        ))

    # 3. Documentos por empresa (Perfil + Estatus + DatoModulo)
    for emp in empresas:
        res = emp.resumen_estatus()
        estatus_lineas = []
        for celda in res['celdas']:
            m = celda['modulo']
            est_label = {'ok': 'Realizado', 'proc': 'En proceso', 'sin': 'Sin iniciar', 'na': 'No aplica'}.get(celda['estado'], celda['estado'])
            estatus_lineas.append(f"  * {m.nombre} ({m.codigo}): {est_label} — {celda['detalle']}")

        perfil_texto = (
            f"Empresa: {emp.nombre}\n"
            f"RIF: {emp.rif}\n"
            f"Condición tributaria: {emp.condicion} ({'Sujeto Pasivo Especial' if emp.es_spe else 'No es SPE'})\n"
            f"Moneda de trabajo: {emp.moneda_simbolo} ({emp.moneda}) | Tasa configurada: {emp.tasa}\n"
            f"Avance global de módulos: {res['realizados']} de {res['aplican']} ({res['pct']}%)\n"
            f"Estatus por módulo:\n" + '\n'.join(estatus_lineas)
        )
        docs.append(DocumentoRAG(
            id=f'emp_{emp.pk}_perfil',
            empresa_id=emp.pk,
            empresa_nombre=emp.nombre,
            empresa_rif=emp.rif,
            modulo_codigo='perfil',
            modulo_nombre='Ficha Fiscal y Estatus',
            titulo=f'Ficha fiscal y estatus de módulos — {emp.nombre}',
            contenido=perfil_texto,
            tags=[emp.nombre, emp.rif, emp.condicion, 'estatus', 'avance', 'perfil', 'modulos', 'pendiente'],
            siempre_incluir=bool(empresa_id),
        ))

        # Datos de trabajo guardados por cada módulo (DatoModulo)
        for dato in emp.datos.all():
            mod_cod, mod_nom, resumen = _extraer_resumen_dato_modulo(dato.clave, dato.valor)
            docs.append(DocumentoRAG(
                id=f'emp_{emp.pk}_dato_{dato.pk}',
                empresa_id=emp.pk,
                empresa_nombre=emp.nombre,
                empresa_rif=emp.rif,
                modulo_codigo=mod_cod,
                modulo_nombre=mod_nom,
                titulo=f'{mod_nom} — {emp.nombre}',
                contenido=(
                    f"Empresa: {emp.nombre} (RIF: {emp.rif})\n"
                    f"Módulo: {mod_nom} (clave: {dato.clave})\n"
                    f"Última actualización: {dato.actualizado.strftime('%Y-%m-%d %H:%M') if dato.actualizado else '—'}\n"
                    f"{resumen}"
                ),
                tags=[emp.nombre, emp.rif, mod_cod, mod_nom, dato.clave],
                siempre_incluir=False,
            ))

    # 4. Catálogo funcional de módulos de TributoVE (para dudas metodológicas/normativas)
    mod_desc = [
        f"- {m.nombre} [{m.codigo}] ({m.grupo}): {m.descripcion}"
        f"{' [Solo SPE]' if m.solo_spe else ''}{' [Solo Bs]' if m.solo_bs else ''}"
        for m in MODULOS
    ]
    docs.append(DocumentoRAG(
        id='catalogo_modulos',
        empresa_id=None,
        empresa_nombre='Plataforma TributoVE',
        empresa_rif='MÓDULOS',
        modulo_codigo='catalogo',
        modulo_nombre='Catálogo de Módulos TributoVE',
        titulo='Descripción de los 11 módulos fiscales activos',
        contenido='Módulos disponibles en TributoVE:\n' + '\n'.join(mod_desc),
        tags=['modulos', 'catalogo', 'ayuda', 'planificacion', 'retenciones', 'sanciones', 'calendario', 'ari', 'estimada', 'patrimonios', 'conciliacion', 'precios'],
        siempre_incluir=False,
    ))

    return docs


def recuperar_contexto_rag(
    user,
    consulta: str,
    empresa_id: int | None = None,
    top_k: int = 8,
    max_chars: int = 13500,
) -> tuple[str, list[dict[str, Any]]]:
    """
    Ejecuta la recuperación RAG sobre el corpus del usuario y devuelve:
    ``(contexto_formateado, lista_fuentes)``.
    """
    docs = construir_corpus_usuario(user, empresa_id=empresa_id)
    if not docs:
        return (
            'El usuario aún no tiene empresas registradas en TributoVE. '
            'Indícale amablemente que registre al menos una empresa en "Mis empresas" para analizar sus datos.',
            [],
        )

    q_tokens = tokenizar(consulta, expandir=True)
    q_norm = normalizar_texto(consulta)

    # Preparar tokens por documento y frecuencias IDF para BM25
    doc_tokens: list[list[str]] = []
    df: Counter[str] = Counter()
    for d in docs:
        full_text = f'{d.titulo} {d.empresa_nombre} {d.empresa_rif} {d.modulo_nombre} {" ".join(d.tags)} {d.contenido}'
        toks = tokenizar(full_text, expandir=False)
        doc_tokens.append(toks)
        for t in set(toks):
            df[t] += 1

    n_docs = len(docs)
    avg_dl = sum(len(t) for t in doc_tokens) / max(n_docs, 1)
    k1, b = 1.5, 0.75

    scored: list[tuple[float, DocumentoRAG]] = []
    for d, toks in zip(docs, doc_tokens):
        tf = Counter(toks)
        dl = len(toks) or 1
        score = 0.0
        for qt in q_tokens:
            if qt not in tf:
                continue
            idf = math.log(1.0 + (n_docs - df[qt] + 0.5) / (df[qt] + 0.5))
            freq = tf[qt]
            denom = freq + k1 * (1.0 - b + b * (dl / avg_dl))
            score += idf * (freq * (k1 + 1.0)) / denom

        # Boost si coincide el nombre o RIF de la empresa o el código del módulo
        emp_norm = normalizar_texto(d.empresa_nombre)
        rif_norm = normalizar_texto(d.empresa_rif)
        if emp_norm and len(emp_norm) > 3 and emp_norm in q_norm:
            score += 4.5
        if rif_norm and rif_norm in q_norm:
            score += 5.0
        if d.modulo_codigo in q_tokens:
            score += 2.5

        scored.append((score, d))

    # Seleccionar primero los obligatorios (siempre_incluir), luego top_k por score
    seleccionados: list[tuple[float, DocumentoRAG]] = []
    vistos: set[str] = set()

    for sc, d in scored:
        if d.siempre_incluir and d.id not in vistos:
            seleccionados.append((sc, d))
            vistos.add(d.id)

    ranked = sorted(scored, key=lambda x: x[0], reverse=True)
    agregados_rank = 0
    for sc, d in ranked:
        if d.id in vistos:
            continue
        if agregados_rank >= top_k:
            break
        # Si el score es 0 y ya tenemos suficiente contexto base, priorizar los que tienen datos de módulos
        if sc <= 0 and d.modulo_codigo == 'catalogo' and len(seleccionados) >= 2:
            continue
        seleccionados.append((sc, d))
        vistos.add(d.id)
        agregados_rank += 1

    # Ensamblar el texto de contexto respetando presupuesto de caracteres
    bloques: list[str] = []
    fuentes: list[dict[str, Any]] = []
    usado = 0

    for sc, d in seleccionados:
        bloque = f'### [{d.modulo_nombre} | {d.empresa_nombre} ({d.empresa_rif})]\n{d.contenido}'
        if usado + len(bloque) > max_chars and bloques:
            continue
        bloques.append(bloque)
        usado += len(bloque)
        fuentes.append({
            'id': d.id,
            'empresa': d.empresa_nombre,
            'rif': d.empresa_rif,
            'modulo': d.modulo_nombre,
            'codigo': d.modulo_codigo,
            'score': round(sc, 2),
        })

    return '\n\n'.join(bloques), fuentes
