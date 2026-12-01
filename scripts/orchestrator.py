#!/usr/bin/env python3
"""
Orquestador de news-local: ejecuta los tres pasos en orden.

  Paso 1  scripts/01_fetch_news.py      RSS + clima           -> data/raw/YYYYMMDD.json
  Paso 2  scripts/02_translate_local.py traduccion local      -> data/translated/YYYYMMDD.json
  Paso 3  scripts/03_publish.py         markdown + nota de voz -> output/ (envio desactivado)

Antes de empezar comprueba que llama-server responde en 127.0.0.1:8092 y, si no,
lo arranca con scripts/lanzar_servidor.sh.

Ejecutar:
  python3 scripts/orchestrator.py --date 20261201
  python3 scripts/orchestrator.py            # hoy
"""

import argparse
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
SCRIPTS = BASE_DIR / 'scripts'

PASOS = [
    {'name': 'fetch', 'script': '01_fetch_news.py', 'timeout': 120},
    {'name': 'translate', 'script': '02_translate_local.py', 'timeout': 1800},
    {'name': 'publish', 'script': '03_publish.py', 'timeout': 300},
]


def servidor_vivo(timeout=3):
    try:
        with urllib.request.urlopen('http://127.0.0.1:8092/health', timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def asegurar_servidor():
    if servidor_vivo():
        print('llama-server ya responde en 127.0.0.1:8092')
        return True
    print('llama-server no responde; arrancandolo...')
    res = subprocess.run(['bash', str(SCRIPTS / 'lanzar_servidor.sh')],
                         capture_output=True, text=True)
    if res.returncode != 0:
        print(res.stdout + res.stderr)
        return False
    return True


def ejecutar_paso(paso, date_str):
    cmd = [sys.executable, str(SCRIPTS / paso['script']), '--date', date_str]
    print(f"\n>>> {paso['name']}: {' '.join(cmd)}")
    t0 = time.time()
    try:
        res = subprocess.run(cmd, timeout=paso['timeout'])
    except subprocess.TimeoutExpired:
        print(f"    FALLO: {paso['name']} supero {paso['timeout']}s")
        return False
    print(f"    {paso['name']} termino en {time.time()-t0:.0f}s (exit={res.returncode})")
    return res.returncode == 0


def main():
    parser = argparse.ArgumentParser(description='Orquestador de news-local')
    parser.add_argument('--date', type=str, default=datetime.now().strftime('%Y%m%d'))
    parser.add_argument('--no-server', action='store_true', help='No intentar arrancar llama-server')
    args = parser.parse_args()

    print('=' * 70)
    print('news-local - Orquestador')
    print(f"   Fecha: {args.date}   Hora: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"   Envio a Telegram: {'ACTIVADO' if False else 'DESACTIVADO (pruebas locales)'}")
    print('=' * 70)

    if not args.no_server and not asegurar_servidor():
        print('No hay motor de traduccion; se aborta.')
        return 1

    for paso in PASOS:
        if not ejecutar_paso(paso, args.date):
            print(f"\nWorkflow abortado en el paso: {paso['name']}")
            return 1

    print('\nWorkflow completado.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
