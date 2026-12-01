# -*- coding: utf-8 -*-
"""
agromet_tablero.py · Tablero de condiciones actuales (red Agromet/INIA)
========================================================================
Versión 1.3 · 01-12-2026 · © 2026 Winston Colvin — South Pacific Seeds Chile

CAMBIOS v1.2 (2026-08-01):
  · La importación de agromet_extractor ya NO se silencia. Si falla (típicamente
    por falta de pandas en el entorno del workflow), se informa por consola y el
    script termina con código 1, de modo que la corrida aparezca ROJA en Actions
    en lugar de verde-sin-commit. Requiere que tablero.yml instale
    requirements.txt, no solo requests.
  · os.makedirs() ya no se llama con ruta vacía. Con --out condiciones.json
    (sin directorio), dirname() devuelve '' y os.makedirs('') lanza
    FileNotFoundError; ahora se omite si no hay componente de directorio.

Baja el JSON del MAPA de agrometeorologia.cl (distinto del formulario de
extracción horaria) que trae, para TODAS las estaciones del país en una sola
petición, las condiciones del día ('hoy') y de ayer: temperatura mín/máx,
humedad, agua caída y viento.

Alimenta el tablero de inicio del sistema con "condiciones actuales". Pensado
para correr en GitHub Actions cada hora (Opción 1: actualización horaria).

MECANISMO (descubierto por ingeniería inversa):
  1. GET a https://agrometeorologia.cl/ (página principal).
  2. Extraer el token del HTML: atributo data-ts-map-tmp="tmp_XXXX".
  3. GET a https://agrometeorologia.cl/json/{token}/items-resumen.json
  4. Para cada estación, leer STACK-DAY['hoy'] (o 'ayer' si no hay 'hoy').

El token cambia con el tiempo; por eso se obtiene fresco en cada corrida desde
el HTML. No requiere login. (En entornos de red restringida puede dar 403; en
GitHub Actions funciona.)
"""

import os
import re
import json
import time
from datetime import datetime, timedelta, timezone

# Huso horario de Chile continental. En invierno es UTC-4; en verano (desde
# comienzos de septiembre) pasa a UTC-3. El workflow corre en servidores UTC,
# así que la marca de tiempo debe convertirse explícitamente, o mostraría la
# hora UTC (4 h adelantada respecto de Chile en invierno).
# >>> REVISAR EN SEPTIEMBRE 2026: cambiar a -3 para horario de verano. <<<
CHILE_UTC_OFFSET = -4


def ahora_chile():
    """
    Hora actual de Chile continental, CON marca de zona (tzinfo). Al serializar
    con isoformat() incluye el offset (ej. '2026-07-20T10:03-04:00'), para que
    cualquier navegador la interprete correctamente sin importar su ubicación.
    """
    # v1.3: el desfase ya no es fijo. Chile continental usa UTC-3 desde el
    # domingo que sigue al primer sábado de septiembre hasta el domingo que
    # sigue al primer sábado de abril, y UTC-4 el resto del año. Con -4 fijo el
    # sello marcaba una hora menos durante todo el horario de verano.
    u = datetime.now(timezone.utc)
    def _primer_sabado(ano, mes):
        d = datetime(ano, mes, 1).date()
        return d + timedelta(days=(5 - d.weekday()) % 7)
    d = (u - timedelta(hours=4)).date()
    verano = (d >= _primer_sabado(d.year, 9) + timedelta(days=1)
              or d < _primer_sabado(d.year, 4) + timedelta(days=1))
    tz_chile = timezone(timedelta(hours=-3 if verano else CHILE_UTC_OFFSET))
    return u.astimezone(tz_chile)

import requests

BASE = 'https://agrometeorologia.cl/'

# Las 47 estaciones de interés de SPS Chile. El JSON del mapa identifica cada
# estación por 'id' (numérico) MÁS 'source' (inia/ext): dos estaciones pueden
# compartir número si una es INIA y otra externa (p.ej. id 100 es La Florida/EXT
# y también San Antonio de Naltahua/INIA). Por eso la clave de cruce es
# "source:id" y no solo el número.
def _clave_agromet(idp):
    """De 'INIA-317' -> 'inia:317'; de 'EXT-156' -> 'ext:156'."""
    pref, num = idp.split('-', 1)
    fuente = 'inia' if pref.upper() == 'INIA' else 'ext'
    return f'{fuente}:{num}'

# La lista de las 47 estaciones vive en agromet_extractor.py. Ese módulo importa
# pandas; si el entorno de ejecución no lo tiene, la importación falla.
#
# HISTÓRICO: hasta la v1.1 este bloque capturaba la excepción en silencio y
# dejaba ESTACIONES_SPS vacío. El script terminaba con código 0 sin escribir
# nada, de modo que el workflow aparecía VERDE mientras el tablero llevaba días
# sin actualizarse. Ahora el fallo se informa y se propaga.
_IMPORT_ERROR = None
try:
    from agromet_extractor import AGROMET_ID
    # nombre -> clave 'source:id'
    ESTACIONES_SPS = {nombre: _clave_agromet(idp)
                      for nombre, idp in AGROMET_ID.items()}
except Exception as exc:                      # noqa: BLE001
    ESTACIONES_SPS = {}
    _IMPORT_ERROR = exc
_HEADERS = {
    'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                   'AppleWebKit/537.36 (KHTML, like Gecko) '
                   'Chrome/125.0 Safari/537.36'),
    'Referer': 'https://agrometeorologia.cl/',
}


def obtener_token(session):
    """Baja la página principal y extrae el token data-ts-map-tmp."""
    r = session.get(BASE, timeout=60)
    r.raise_for_status()
    # Buscar data-ts-map-tmp="tmp_XXXX" o variantes con comillas simples
    m = re.search(r'data-ts-map-tmp=["\']?(tmp_\d+)', r.text)
    if not m:
        # fallback: cualquier tmp_ en el HTML
        m = re.search(r'(tmp_\d{6,})', r.text)
    if not m:
        raise RuntimeError('no se pudo extraer el token del HTML')
    return m.group(1)


def bajar_json_mapa(session=None, retries=3):
    """Devuelve la lista completa de estaciones del JSON del mapa."""
    s = session or requests.Session()
    s.headers.update(_HEADERS)
    for intento in range(1, retries + 1):
        try:
            token = obtener_token(s)
            url = f'{BASE}json/{token}/items-resumen.json'
            r = s.get(url, timeout=60)
            if r.status_code == 200:
                return r.json()
            if intento < retries:
                time.sleep(2 * intento)
        except (requests.RequestException, ValueError) as e:
            if intento < retries:
                time.sleep(2 * intento)
            else:
                raise
    return None


def _num(v):
    try:
        return float(v) if v is not None else None
    except (ValueError, TypeError):
        return None


def condiciones_estacion(est):
    """Extrae condiciones actuales (hoy, o ayer si no hay hoy) de una estación."""
    sd = est.get('STACK-DAY', {})
    hoy = sd.get('hoy')
    ayer = sd.get('ayer')
    actual = hoy if hoy else ayer
    if not actual:
        return None
    # Lluvia de ayer: día calendario completo (cifra exacta, no una ventana móvil)
    pp_ayer = _num(ayer.get('PP-SUM')) if ayer else None
    return {
        'id': est.get('id'),
        'nombre': est.get('nombre'),
        'comuna': est.get('comuna'),
        'region': est.get('region'),
        'lat': _num(est.get('latitud')),
        'lon': _num(est.get('longitud')),
        'institucion': est.get('institucion_sigla'),
        'estado': est.get('status_name'),
        'vigencia': 'hoy' if hoy else 'ayer',
        't_min': _num(actual.get('TA-MIN')),
        't_max': _num(actual.get('TA-MAX')),
        'hr': _num(actual.get('HR-AVG')),
        'lluvia_hoy': _num(actual.get('PP-SUM')),   # acumulado desde medianoche
        'lluvia_ayer': pp_ayer,                     # día calendario anterior
        'viento': _num(actual.get('VV-AVG')),
        'viento_max': _num(actual.get('VV-MAX')),
        'dir_viento': _num(actual.get('DV-AVG')),
    }


def _clave_estacion(est):
    """Clave 'source:id' de una estación del JSON del mapa."""
    src = (est.get('source') or '').lower()
    fuente = 'inia' if src == 'inia' else 'ext'
    return f"{fuente}:{est.get('id')}"


def tablero(ids_interes=None, session=None):
    """
    Devuelve un dict {clave: condiciones} para las estaciones pedidas, donde
    clave = 'source:id' (p.ej. 'inia:317', 'ext:156'). Esto evita colisiones
    entre estaciones INIA y externas que comparten número.
    ids_interes: iterable de claves 'source:id'. Si es None, usa las 47
      estaciones de SPS Chile. Para todas, pasar 'ALL'.
    Incluye marca de tiempo y el mapa nombre->clave.
    """
    data = bajar_json_mapa(session)
    if data is None:
        return {'timestamp': None, 'estaciones': {}, 'name2id': {}}
    if ids_interes == 'ALL':
        claves = None
        name2id = {}
    elif ids_interes:
        claves = set(str(i) for i in ids_interes)
        name2id = {}
    else:
        claves = set(ESTACIONES_SPS.values())
        name2id = dict(ESTACIONES_SPS)
    out = {}
    for est in data:
        clave = _clave_estacion(est)
        if claves is not None and clave not in claves:
            continue
        cond = condiciones_estacion(est)
        if cond:
            out[clave] = cond
    return {
        'timestamp': ahora_chile().isoformat(timespec='minutes'),
        'estaciones': out,
        'name2id': name2id,
    }


def metadata_estaciones(res_tablero):
    """
    Deriva la metadata que necesita compute_all a partir de la salida de
    tablero(): {nombre_estacion: {'region':..., 'lat':..., 'lon':...}}.

    El JSON del mapa es la fuente autoritativa de región y coordenadas, así que
    una sola descarga sirve para dos fines: alimentar el tablero de condiciones
    y entregar la metadata geográfica al motor de enfermedades (que la usa, por
    ejemplo, para el cálculo astronómico de horas de oscuridad en MILIONCAST).
    """
    name2id = res_tablero.get('name2id') or {}
    ests = res_tablero.get('estaciones') or {}
    meta = {}
    for nombre, clave in name2id.items():
        e = ests.get(clave)
        if not e:
            continue
        meta[nombre] = {
            'region': e.get('region') or '',
            'lat': e.get('lat') if e.get('lat') is not None else -35.0,
            'lon': e.get('lon') if e.get('lon') is not None else -71.3,
        }
    return meta


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='Tablero de condiciones Agromet')
    ap.add_argument('--ids', nargs='*',
                    help="claves 'source:id' (ej inia:317 ext:156) o números sueltos")
    ap.add_argument('--all', action='store_true',
                    help='traer todas las estaciones de la red (no solo las 47 SPS)')
    ap.add_argument('--out', default='output/condiciones.json')
    args = ap.parse_args()

    # Verificación temprana: sin la lista de estaciones no hay nada que hacer.
    # Se aborta con código 1 para que la corrida quede ROJA en Actions.
    if not ESTACIONES_SPS and not args.all and not args.ids:
        print('ERROR: no se pudo cargar la lista de estaciones desde '
              'agromet_extractor.py.')
        if _IMPORT_ERROR is not None:
            print(f'       Causa: {type(_IMPORT_ERROR).__name__}: {_IMPORT_ERROR}')
            print('       Si es ImportError de pandas, el workflow debe usar '
                  '"pip install -r requirements.txt".')
        raise SystemExit(1)

    if args.all:
        pedido = 'ALL'
    elif args.ids:
        # Permitir números sueltos: se prueban ambas fuentes (inia/ext)
        pedido = []
        for x in args.ids:
            if ':' in x:
                pedido.append(x)
            else:
                pedido += [f'inia:{x}', f'ext:{x}']
    else:
        pedido = None    # por defecto: las 47 estaciones de SPS Chile

    res = tablero(pedido)
    # Preservar el acumulado anual que calcula la corrida diaria: este script
    # corre cada hora y NO lo recalcula (sería una petición por estación).
    # Sin esto, la actualización horaria borraría la cifra del año.
    try:
        if os.path.exists(args.out):
            with open(args.out, encoding='utf-8') as f:
                previo = json.load(f)
            if previo.get('anual'):
                res['anual'] = previo['anual']
            if previo.get('name2id') and not res.get('name2id'):
                res['name2id'] = previo['name2id']
    except Exception:
        pass
    if res['estaciones']:
        print(f"Extraídas {len(res['estaciones'])} estaciones @ {res['timestamp']}\n")
        for clave, c in res['estaciones'].items():
            print(f"  [{clave}] {c['nombre']} ({c['comuna']}): "
                  f"{c['t_min']}–{c['t_max']}°C, HR {c['hr']}%, "
                  f"lluvia hoy {c['lluvia_hoy']}mm (ayer {c['lluvia_ayer']}mm), viento {c['viento']} km/h "
                  f"[{c['vigencia']}, {c['estado']}]")
        _dir = os.path.dirname(args.out)
        if _dir:                       # '' cuando --out no lleva directorio
            os.makedirs(_dir, exist_ok=True)
        with open(args.out, 'w', encoding='utf-8') as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
        print(f"\nGuardado en {args.out}")
    else:
        print('Sin datos: la extracción no devolvió ninguna estación '
              '(posible 403 por restricción de red, o token del mapa no '
              'encontrado en el HTML de agrometeorologia.cl).')
        raise SystemExit(1)
