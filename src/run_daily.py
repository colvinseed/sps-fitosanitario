"""
run_daily.py
============
Orquestador del pipeline diario.
    1. Condiciones actuales (tablero de inicio): JSON del mapa de
       agrometeorologia.cl, que sigue abierto. Si falla, el pronóstico sigue.
    2. Datos horarios de los últimos 44 días desde agromet.cl (agromet_ran.py),
       para las estaciones de estaciones_ran.json.
    3. Cálculo de las enfermedades.
    4. Artefacto HTML bilingüe (vista de 14 días).

FUENTE. Hasta el 22-10-2026 los datos horarios venían de agrometeorologia.cl.
Desde el 23-10-2026 su formulario exige verificación humana. Por decisión de
Winston el pronóstico usa agromet.cl. Consecuencias aceptadas:
  · No hay temperatura de suelo: Sclerotinia queda fuera (oculta en la página).
  · El acumulado anual de lluvia del tablero deja de calcularse: su fuente era
    el mismo formulario. El tablero muestra hoy y ayer.
  · El tablero de inicio conserva sus 47 estaciones; el pronóstico usa las de
    agromet.cl. Sólo coinciden las que están en ambos portales.

© 2026 Winston Colvin — South Pacific Seeds Chile
Versión 3.0 · 01-12-2026
"""

import os
import sys
import json
import traceback
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from disease_models import compute_all       # noqa: E402
from build_artifact import build             # noqa: E402

# Ventana de visualización (días) y colchón de extracción.
# El colchón extra (FETCH_DAYS - DISPLAY_DAYS = 30 días) garantiza que los
# modelos acumulativos tengan su historia completa hacia atrás en TODOS los
# días visibles, no solo en los más recientes.
DISPLAY_DAYS = 14
FETCH_DAYS = 44


def main():
    print(f'[{datetime.now():%Y-%m-%d %H:%M}] Iniciando pipeline diario SPS ...')
    out_dir = os.path.join(os.path.dirname(HERE), 'output')
    os.makedirs(out_dir, exist_ok=True)

    # --- 1. Tablero de condiciones + metadata geográfica ---
    # Una sola descarga del JSON del mapa sirve para ambos fines.
    tablero_res, station_meta = None, {}
    try:
        from agromet_tablero import tablero, metadata_estaciones
        print('1/4 Descargando condiciones actuales y metadata (mapa Agromet) ...')
        tablero_res = tablero()          # por defecto: las 47 de SPS Chile
        station_meta = metadata_estaciones(tablero_res)   # se reemplaza en el paso 2
        print(f'    {len(tablero_res.get("estaciones", {}))} estaciones en el tablero, '
              f'{len(station_meta)} con metadata')
        # Publicar también el JSON, por si se quiere consumir aparte
        with open(os.path.join(out_dir, 'condiciones.json'), 'w', encoding='utf-8') as f:
            json.dump(tablero_res, f, ensure_ascii=False, indent=1)
    except Exception:
        # El tablero es complementario: si falla, el pronóstico igual se genera.
        print('ADVERTENCIA: no se pudo obtener el tablero/metadata:')
        traceback.print_exc()
        tablero_res = None

    # --- 2. Extracción horaria (agromet.cl) ---
    from agromet_ran import extract_all, leer_estaciones
    estaciones = leer_estaciones()
    print(f'2/4 Extrayendo datos horarios de agromet.cl ({len(estaciones)} estaciones) ...')
    try:
        station_dfs, station_meta, informe = extract_all(days=FETCH_DAYS)
    except Exception:
        print('ERROR en la extracción de agromet.cl:')
        traceback.print_exc()
        sys.exit(1)
    for nombre, motivo in informe:
        print(f'    FUERA  {nombre}: {motivo}')
    print(f'    {len(station_dfs)} de {len(estaciones)} estaciones con datos vigentes')
    # Con menos de la mitad de la red no se publica: es señal de falla de la
    # fuente, y una página con pocas estaciones parecería normal.
    if len(station_dfs) < len(estaciones) / 2:
        print('ERROR: menos de la mitad de las estaciones entregó datos. No se publica.')
        sys.exit(1)

    # --- 3. Cálculo ---
    print('3/4 Calculando las enfermedades ...')
    results = compute_all(station_dfs, window_days=DISPLAY_DAYS,
                          station_meta=station_meta)

    # Acumulado anual: su fuente (formulario de agrometeorologia.cl) ya no está
    # disponible. Se publica vacío para que el tablero no muestre una cifra
    # congelada al 22-10-2026.
    if tablero_res:
        tablero_res['anual'] = {}
        with open(os.path.join(out_dir, 'condiciones.json'), 'w', encoding='utf-8') as f:
            json.dump(tablero_res, f, ensure_ascii=False, indent=1)

    # --- 4. Generación del artefacto ---
    print('4/4 Generando el artefacto HTML bilingüe ...')
    # Cruce estación del pronóstico -> estación del tablero: sólo las que están
    # en ambos portales (campo 'tablero' de estaciones_ran.json) y que el
    # tablero efectivamente trajo.
    en_tablero = set(((tablero_res or {}).get('estaciones') or {}).keys())
    name2id = {e['nombre']: e['tablero'] for e in estaciones
               if e.get('tablero') in en_tablero and e['nombre'] in station_dfs}
    out = build(results,
                out_path=os.path.join(out_dir, 'index.html'),
                tablero=tablero_res,
                name2id=name2id)

    print(f'OK -> {out}')
    print(f'[{datetime.now():%Y-%m-%d %H:%M}] Pipeline completado.')


if __name__ == '__main__':
    main()
