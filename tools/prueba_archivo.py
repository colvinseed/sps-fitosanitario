# -*- coding: utf-8 -*-
"""
prueba_archivo.py · v1.0 · 01-12-2026 · © 2026 Winston Colvin — South Pacific Seeds Chile
Prueba SIN RED del pronóstico sobre agromet.cl. Lee el archivo local del
tablero climático (datos_capa2, formato largo), lo vuelve a escribir como el
XML que entrega getGraphData.php y lo pasa por el mismo camino que la corrida
diaria: agromet_ran.parse_xml -> compute_all -> build.
Uso:  python tools/prueba_archivo.py <carpeta datos_capa2> [AAAA-MM-DD]
Escribe output/index.html (carpeta ignorada por git).
"""
import csv, os, sys, collections
from datetime import date, datetime
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RAIZ, 'src'))
import agromet_ran                                   # noqa: E402
from disease_models import compute_all               # noqa: E402
from build_artifact import build                     # noqa: E402

ARCHIVO = sys.argv[1]
HOY = datetime.strptime(sys.argv[2], '%Y-%m-%d').date() if len(sys.argv) > 2 else date.today()
COD = {'TA_AVG': '1', 'PP_SUM': '2', 'HR_AVG': '3', 'RD_MAX': '5'}


def fetch(ema, desde, hasta):
    p = os.path.join(ARCHIVO, 'estacion=RAN-%s' % ema, 'ano=%d' % HOY.year, 'datos.csv')
    if not os.path.exists(p):
        return None
    d0, d1 = desde.replace(' ', 'T'), hasta.replace(' ', 'T')
    por_marca = collections.OrderedDict()
    with open(p, encoding='utf-8') as f:
        for r in csv.DictReader(f):
            if d0 <= r['ts_local'] <= d1 and r['variable'] in COD:
                por_marca.setdefault(r['ts_local'], []).append((COD[r['variable']], r['valor']))
    return ''.join('<dato>fecha|%s|%s|</dato>' % (m.replace('T', ' '), '|'.join('%s|%s' % cv for cv in v))
                   for m, v in por_marca.items())


dfs, meta, informe = agromet_ran.extract_all(days=44, hoy=HOY, fetch=fetch)
print('%d estaciones con datos vigentes al %s' % (len(dfs), HOY.strftime('%d-%m-%Y')))
for n, motivo in informe:
    print('  FUERA  %s: %s' % (n, motivo))
res = compute_all(dfs, window_days=14, station_meta=meta)
out = build(res, out_path=os.path.join(RAIZ, 'output', 'index.html'), tablero=None, name2id={})
uno = next(iter(dfs))
print('ejemplo %s: %d horas, de %s a %s (UTC-4 fijo)' % (uno, len(dfs[uno]), dfs[uno]['Date'].min(), dfs[uno]['Date'].max()))
for clave in ('mildew', 'alternaria', 'botrytis', 'roya', 'stemph'):
    print('  %-10s %d estaciones, %d días' % (clave, len(res[clave]), len(next(iter(res[clave].values()))['data'])))
m = res['mildew']
print('  noches DOWNCAST positivas (14 días): total %d en %d estaciones' % (sum(v['ndc'] for v in m.values()), sum(1 for v in m.values() if v['ndc'])))
print('  DSV A. dauci acumulado 14 días, máx: %d' % max(sum(e['dauci'] for e in v['data']) for v in res['alternaria'].values()))
print('OK ->', out)
