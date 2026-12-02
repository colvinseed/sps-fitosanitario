# -*- coding: utf-8 -*-
"""
agromet_ran.py · Extractor horario desde agromet.cl (Red Agroclimática Nacional)
===============================================================================
Versión 1.2 · 02-12-2026 · © 2026 Winston Colvin — South Pacific Seeds Chile

POR QUÉ EXISTE. Desde el 23-10-2026 el formulario de agrometeorologia.cl exige
una verificación humana y la extracción de agromet_extractor.py dejó de
funcionar. Por decisión de Winston (06-10-2026 y 01-12-2026) el pronóstico pasa
a agromet.cl, la misma fuente del tablero climático.

PROTOCOLO (tomado de carga_ran.py v2.7). Verificado en vivo el 02-12-2026 desde
el navegador: San Vicente TT (ema 68) devolvió 72 marcas horarias con este
formato exacto. v1.1: se descartan las marcas sin valores (el portal devuelve
vacías las horas del día que todavía no ocurren).
    POST https://agromet.cl/ext/aux/getGraphData.php
         ?ema_ia_id=<id>&dateFrom=YYYY-MM-DD HH:MM:SS&dateTo=...&portada=false
    Respuesta: XML con elementos <dato>fecha|<marca>|<cod>|<valor>|<cod>|...</dato>
    Códigos usados aquí: 1 = temperatura media del aire, 2 = precipitación de la
    hora (suma del intervalo, NO acumulada), 3 = humedad relativa media.
    Si agromet.cl responde 400 se reintenta una vez con www.agromet.cl.

LO QUE ESTA FUENTE NO TIENE: temperatura de suelo. Sclerotinia queda fuera.

HORA. agromet.cl marca en hora civil chilena, CON horario de verano. El motor
(disease_models.py) calcula salida y puesta de sol en UTC-4 fijo. Por eso cada
marca se convierte aquí a UTC-4 fijo: en verano (UTC-3) se resta una hora; en
invierno queda igual. Regla: UTC-3 desde el domingo que sigue al primer sábado
de septiembre hasta el domingo que sigue al primer sábado de abril.

ACCESO. El robots.txt de agromet.cl no admite rastreo automatizado. Este guion
hace UNA petición por estación y por corrida, con pausa, sin paralelizar.
Sigue pendiente escribir a la RAN para formalizar el uso.
"""
import json
import os
import re
import time
from datetime import datetime, date, timedelta, timezone

import pandas as pd
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
HOSTS = ['https://agromet.cl', 'https://www.agromet.cl']
PAUSA_S = 1.5
TIMEOUT = 90
REINTENTOS = 3
COD_T, COD_PP, COD_HR = '1', '2', '3'
RX_DATO = re.compile(r'<dato>([^<]*)</dato>')
_SSL_MOSTRADO = False
CORTE_TEMPRANO = 6        # estaciones seguidas sin respuesta, desde la primera, para abortar
_HEADERS = {
    'User-Agent': ('SPS-Chile-pronostico-fitosanitario/1.0 (uso interno; '
                   'contacto: Winston Colvin, South Pacific Seeds Chile)'),
    'Accept': 'application/xml, text/xml, */*',
    'Referer': HOSTS[0] + '/datos-historicos',
}


def leer_estaciones():
    """Lista de estaciones: [{nombre, ran, comuna, region, lat, lon, tablero}]."""
    with open(os.path.join(HERE, 'estaciones_ran.json'), encoding='utf-8') as f:
        return json.load(f)['estaciones']


def _primer_sabado(ano, mes):
    d = date(ano, mes, 1)
    return d + timedelta(days=(5 - d.weekday()) % 7)


def horas_a_utc(t):
    """Horas a SUMAR a la hora civil chilena para obtener UTC (3 verano, 4 invierno)."""
    inicio = _primer_sabado(t.year, 9) + timedelta(days=1)
    fin = _primer_sabado(t.year, 4) + timedelta(days=1)
    d = t.date()
    return 3 if (d >= inicio or d < fin) else 4


def hoy_chile():
    """Fecha civil de hoy en Chile continental (los servidores corren en UTC)."""
    u = datetime.now(timezone.utc).replace(tzinfo=None)
    return (u - timedelta(hours=horas_a_utc(u - timedelta(hours=4)))).date()


def pedir(session, ema, desde, hasta):
    """Una petición. Devuelve el texto XML o None."""
    consulta = ('/ext/aux/getGraphData.php?ema_ia_id=%s&dateFrom=%s&dateTo=%s'
                '&portada=false' % (ema, desde.replace(' ', '%20'),
                                    hasta.replace(' ', '%20')))
    for intento in range(1, REINTENTOS + 1):
        try:
            r = session.post(HOSTS[0] + consulta, timeout=TIMEOUT)
            if r.status_code == 400:
                r2 = session.post(HOSTS[1] + consulta, timeout=TIMEOUT,
                                  headers={'Referer': HOSTS[1] + '/datos-historicos'})
                if r2.status_code == 200:
                    r = r2
            if r.status_code == 200:
                return r.text
            print(f'      HTTP {r.status_code} (intento {intento}/{REINTENTOS})')
        except requests.exceptions.SSLError as e:
            # v1.2: el texto completo del error TLS se imprime una sola vez (la
            # causa está al final del mensaje) y se prueba el otro host, cuyo
            # certificado puede ser distinto.
            global _SSL_MOSTRADO
            if not _SSL_MOSTRADO:
                _SSL_MOSTRADO = True
                print('      ERROR TLS COMPLETO: ' + str(e))
            else:
                print(f'      SSLError (intento {intento}/{REINTENTOS})')
            try:
                r2 = session.post(HOSTS[1] + consulta, timeout=TIMEOUT,
                                  headers={'Referer': HOSTS[1] + '/datos-historicos'})
                if r2.status_code == 200:
                    return r2.text
                print(f'      {HOSTS[1]}: HTTP {r2.status_code}')
            except requests.RequestException as e2:
                print(f'      {HOSTS[1]}: {type(e2).__name__}: {str(e2)[-160:]}')
        except requests.RequestException as e:
            print(f'      {type(e).__name__} (intento {intento}/{REINTENTOS}): {str(e)[-200:]}')
        time.sleep(PAUSA_S * intento * 2)
    return None


def parse_xml(texto):
    """
    XML de getGraphData -> DataFrame(Date, T, HR, P, precip_h), con Date en
    UTC-4 FIJO (la convención del motor). Las horas sin dato quedan como NaN en
    T y HR, y como 0 en precip_h.
    """
    filas = []
    for m in RX_DATO.finditer(texto or ''):
        p = m.group(1).split('|')
        if len(p) < 2 or not p[1].strip():
            continue
        try:
            t = datetime.strptime(p[1].strip(), '%Y-%m-%d %H:%M:%S')
        except ValueError:
            continue
        v = {}
        for i in range(2, len(p) - 1, 2):
            if p[i] in (COD_T, COD_PP, COD_HR) and p[i + 1] != '':
                try:
                    v[p[i]] = float(p[i + 1])
                except ValueError:
                    pass
        if not v:
            continue      # marca sin ningún valor: horas que aún no ocurren
        # hora civil -> UTC -> UTC-4 fijo
        t4 = t + timedelta(hours=horas_a_utc(t) - 4)
        filas.append((t4, v.get(COD_T), v.get(COD_HR), v.get(COD_PP)))
    if not filas:
        return None
    df = pd.DataFrame(filas, columns=['Date', 'T', 'HR', 'P'])
    # En abril una hora civil se repite: se conserva la primera lectura.
    df = df.drop_duplicates(subset='Date').sort_values('Date').reset_index(drop=True)
    df['precip_h'] = df['P'].fillna(0.0)      # suma de la hora; NO se des-acumula
    return df


def extract_all(days=44, hoy=None, fetch=None, max_atraso_dias=3):
    """
    Extrae todas las estaciones de estaciones_ran.json para los últimos `days`.
    Devuelve (station_dfs, station_meta, informe).
      hoy   : fecha civil de referencia (por omisión, hoy en Chile).
      fetch : función (ema, desde, hasta) -> texto. Sólo para pruebas sin red.
    Una estación entra al pronóstico sólo si trae temperatura Y humedad, y si
    su último dato tiene a lo más `max_atraso_dias` de antigüedad: una estación
    detenida mostraría un riesgo viejo como si fuera actual.
    """
    hoy = hoy or hoy_chile()
    desde = (hoy - timedelta(days=days)).strftime('%Y-%m-%d 00:00:00')
    hasta = hoy.strftime('%Y-%m-%d 23:00:00')
    session = None
    if fetch is None:
        session = requests.Session()
        session.headers.update(_HEADERS)
        fetch = lambda ema, d, h: pedir(session, ema, d, h)      # noqa: E731
    dfs, meta, informe = {}, {}, []
    for e in leer_estaciones():
        texto = fetch(e['ran'], desde, hasta)
        df = parse_xml(texto) if texto else None
        if session is not None:
            time.sleep(PAUSA_S)
        if df is None or not len(df):
            informe.append((e['nombre'], 'sin respuesta o sin datos'))
            # v1.2: si las primeras estaciones no responden y ninguna ha
            # entregado datos, la fuente está caída o rechaza la conexión. Se
            # corta aquí en vez de insistir media hora con el resto de la red.
            if session is not None and texto is None and not dfs \
                    and len(informe) >= CORTE_TEMPRANO:
                raise RuntimeError('agromet.cl no respondió a las primeras %d '
                                   'estaciones; se aborta la extracción.' % CORTE_TEMPRANO)
            continue
        util = df.dropna(subset=['T', 'HR'])
        if not len(util):
            informe.append((e['nombre'], 'sin temperatura o sin humedad'))
            continue
        atraso = (pd.Timestamp(hoy) + pd.Timedelta(days=1) - util['Date'].max()).days
        if atraso > max_atraso_dias:
            informe.append((e['nombre'], 'detenida: último dato %s'
                            % util['Date'].max().strftime('%d-%m-%Y')))
            continue
        dfs[e['nombre']] = df
        meta[e['nombre']] = dict(region=e['region'], lat=e['lat'], lon=e['lon'])
    return dfs, meta, informe


if __name__ == '__main__':
    dfs, meta, informe = extract_all(days=3)
    print(f'{len(dfs)} estaciones con datos')
    for n, motivo in informe:
        print(f'  FUERA  {n}: {motivo}')
