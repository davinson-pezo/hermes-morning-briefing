#!/usr/bin/env python3
# ---------------------------------------------------------------------------
# PROCEDENCIA: copiado de ~/Hermes_docs/news/scripts/03_publish.py
#   Reutilizado: montaje del markdown, generacion de la nota de voz (edge-tts /
#   phonon / macOS) y particion del audio. Adaptado: BASE_DIR apunta a news-local,
#   el envio a Telegram queda DESACTIVADO por defecto (se simula y se guarda), y
#   se han quitado los emojis de los mensajes. El proyecto antiguo no se modifica.
# ---------------------------------------------------------------------------
#!/usr/bin/env python3
"""
Paso 3: Generar audio TTS y enviar a Telegram.

Entrada: data/translated/YYYYMMDD.json
Salida: 
  - output/markdown/briefing_YYYYMMDD.md
  - output/audio/briefing_YYYYMMDD.ogg
  - output/audio/script_YYYYMMDD.txt
  - Envío a Telegram (texto + audio)

Ejecutar:
  python3 scripts/03_publish.py --date 20260528
  python3 scripts/03_publish.py  # usa fecha actual
"""

import os
import re
import sys
import json
import math
import argparse
import subprocess
from datetime import datetime
from pathlib import Path

# ==================== CONFIGURACIÓN ====================

BASE_DIR = Path(__file__).parent.parent

# ==================== ENVIO A TELEGRAM (DESACTIVADO POR DEFECTO) ====================
# news-local nace como copia local del briefing. Para no enviar nada en nombre del
# usuario, el envio queda DESACTIVADO salvo que se active a proposito:
#   export BRIEFING_TELEGRAM=1
# Por defecto el briefing (texto + ruta del audio) se escribe en output/voicenotes/
# y NADA sale de la maquina. Ademas hay un shim (scripts/hermes_shim.sh) que bloquea
# cualquier llamada a 'hermes send' por si el codigo intentase enviar.
TELEGRAM_ENABLED = os.getenv('BRIEFING_TELEGRAM', '0').strip().lower() in ('1', 'true', 'si', 'sí', 'yes')

# TTS settings - Edge TTS (voces neuronales de Microsoft)
# Voces disponibles en español:
# - es-ES-AlvaroNeural (España, masculino)
# - es-ES-XimenaNeural (España, femenino) — fue la voz activa del 14/10/2026 al 03/11/2026
# - es-MX-DaliaNeural (México, femenino)
# - es-ES-XimenaNeural (España, femenino)  ACTIVA desde el 04/11/2026 (elegida por Davinson)
#   (El 14/10/2026 se confirmó Elvira como voz tras recuperar edge-tts, que se había roto con
#    un 403 y hacía caer el briefing al respaldo silencioso de macOS.)
# - es-AR-ElenaNeural (Argentina, femenino)
# - es-AR-TomasNeural (Argentina, masculino)
# Para volver a otra voz sin tocar el código: export TTS_VOICE=es-ES-XimenaNeural
TTS_VOICE = os.getenv('TTS_VOICE', 'es-ES-XimenaNeural')  # España, femenina (voz pedida para news-local)
TTS_OUTPUT_FORMAT = 'ogg'  # ogg para Telegram voice bubble

# Comandos de edge-tts a probar, en orden de preferencia. Cada candidato es la LISTA de
# argumentos que precede a las opciones (--voice/--text/--write-media), para poder invocar
# tanto un binario como un módulo.
# Motivo (corregido 01.12.2026): un console-script edge-tts lleva en su shebang un Python
# concreto (p. ej. un Python gestionado por uv). Si ese Python desaparece o se mueve, el
# binario revienta con "bad interpreter" (rc=127) y el briefing caía EN SILENCIO a la voz
# robótica de macOS. Por eso se prueba TAMBIÉN la invocación por MÓDULO (python -m edge_tts),
# que no depende del shebang, y el binario del PATH como último intento dentro de edge.
# Además, las actualizaciones de Hermes pueden dejar DELANTE en el PATH una versión antigua
# de edge-tts que devuelve 403 (WSServerHandshakeError); de ahí que se pruebe primero la
# instalación propia y estable (~/.local/bin).
EDGE_TTS_CANDIDATES = [
    [os.path.expanduser('~/.local/bin/edge-tts')],  # instalación propia (uv tool)
    [sys.executable, '-m', 'edge_tts'],             # módulo con ESTE intérprete (sin shebang)
    ['python3', '-m', 'edge_tts'],                  # módulo con el python3 del sistema
    ['edge-tts'],                                   # último recurso: el del PATH
]

# --- Phonon / ptts (Gradium): TTS LOCAL en el propio Mac, sin nube ni API keys. ---
# Activo desde el 28.10.2026 (voz Celia, castellana). El modelo está fijado a un commit concreto
# y ya está cacheado, así que no pide token ni consulta HuggingFace en cada ejecución.
# 27x más rápido que tiempo real: el guión completo (2.500 chars) sale en ~6 s.
# Para volver a edge-tts sin tocar el código: export PTTS_ENABLED=0
PTTS_ENABLED = os.getenv('PTTS_ENABLED', '1').strip().lower() not in ('0', 'false', 'no')
PTTS_BIN = os.getenv('PTTS_BIN', '/opt/homebrew/bin/ptts')
PTTS_MODEL = os.getenv('PTTS_MODEL', 'hf://gradium/phonon-40m-es@e5e052b26e31abd5918ade71d3135e69d51a66f8')
PTTS_VOICE = os.getenv('PTTS_VOICE', 'Celia')
PTTS_LANG = os.getenv('PTTS_LANG', 'es')

# Motor con el que se generó el audio. Sirve para avisar en el mensaje si hubo que usar el respaldo.
VOICE_ENGINE = None
# 32k, con bajada automática solo si el audio no cabe (06.11.2026).
# Telegram solo dibuja la onda de las notas de voz hasta 1 MB: por encima, llegan con la barra
# plana. Medido: el 05.11.2026, 797 KB (3:28) llegó con onda; el 06.11.2026, 1.076 KB (4:41),
# con barra plana. Se probó a bajar a 24 kbps para que cupiera, y se oyó peor de inmediato, así
# que el bitrate se queda en 32k y la bajada es solo la red de seguridad. La cuenta que importa:
# guion de 330-420 palabras (~3:30) → cabe a 32k con onda; guion de 627 palabras (4:41) → 1,1 MB,
# no cabe, y `ajustar_bitrate_si_hace_falta` baja a 20k para conservar la onda. La calidad buena
# se sostiene sola mientras el guion esté en su longitud.
AUDIO_BITRATE = os.getenv('TTS_BITRATE', '32k')
AUDIO_BITRATE_RESPALDO = '20k'  # solo si el audio se pasa del límite
AUDIO_SAMPLE_RATE = '48000'  # 48kHz para Telegram

# Límite de Telegram: su servidor genera la onda (spectrograma) solo hasta 1 MB (1.048.576 B).
# Por encima, la nota de voz llega con la barra plana y desde la API de bots no hay forma de
# arreglarlo (no acepta onda propia). Se deja margen y se usa 1.000.000.
LIMITE_VOZ_BYTES = 1_000_000

# ==================== FUNCIONES ====================

def load_translated_data(date_str):
    """Carga el JSON traducido del paso 2."""
    input_file = BASE_DIR / 'data' / 'translated' / f"{date_str}.json"
    
    if not input_file.exists():
        raise FileNotFoundError(f"No se encontró: {input_file}")
    
    with open(input_file, 'r', encoding='utf-8') as f:
        return json.load(f)

def generate_markdown_briefing(data):
    """Genera el markdown para Telegram."""
    
    date_es = data.get('date_es', data['date'])
    weather = data['weather']
    categories = data['categories']
    
    # Header
    md = f"🎙️ **Hermes Morning Briefing**\n\n"
    md += f"{date_es} | Jülich, Alemania\n\n"
    md += f"🌡️ **Clima:** {weather['temp']}°C - {weather['condition']}\n"
    md += f"   Máx: {weather['temp_max']}°C | Mín: {weather['temp_min']}°C\n\n"

    # Categorías
    for category, items in categories.items():
        if not items:
            continue

        md += f"📌 **{category}**\n"

        for i, item in enumerate(items, 1):
            title = item.get('title_es', item.get('title', 'Sin título'))
            summary = item.get('summary_es', item.get('description', '')[:200])
            url = item.get('url', '')

            md += f"\n{i}. **{title}**\n"
            md += f"   *{summary}*"
            if url:
                md += f" [→]({url})\n"
            else:
                md += "\n"

        md += "\n"

    # Footer
    md += "🎧 *Nota de voz con el resumen completo a continuación*\n"
    
    return md

def generate_audio_script(data):
    """Genera el guión de audio (texto plano para TTS)."""
    
    # El audio_script ya viene traducido del paso 2
    # Solo validamos que exista y tenga contenido
    script = data.get('audio_script', '')
    
    if not script:
        # Fallback: generar script básico desde los datos
        date_es = data.get('date_es', data['date'])
        weather = data['weather']
        categories = data['categories']
        
        script = f"Buenos días. Es {date_es}.\n\n"
        script += f"En Jülich tenemos {weather['temp']} grados, {weather['condition']}.\n"
        script += f"La máxima de hoy será de {weather['temp_max']} grados y la mínima de {weather['temp_min']} grados.\n\n"
        
        for category, items in categories.items():
            if items:
                script += f"{category}:\n\n"
                for item in items[:3]:  # Máximo 3 por categoría
                    summary = item.get('summary_es', item.get('description', '')[:150])
                    script += f"- {summary}\n"
                script += "\n"
        
        script += "Esto ha sido todo por ahora. Que tengas un gran día."
    
    return script

def generate_audio_tts_edge(script_text, output_path):
    """
    Genera audio usando Edge TTS (voces neuronales de Microsoft).
    
    Formato: OGG/Opus 48kHz mono 32kbps (óptimo para Telegram voice bubble)
    
    Requiere: pip install edge-tts
    """
    
    audio_dir = output_path.parent
    audio_dir.mkdir(parents=True, exist_ok=True)
    
    # Paso 1: Generar MP3 temporal con Edge TTS
    temp_mp3 = audio_dir / f"temp_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp3"
    
    global VOICE_ENGINE
    print(f"   🎙️  Generando audio con Edge TTS (voz: {TTS_VOICE})...")

    # Se prueban los binarios candidatos en orden: si el primero devuelve 403 (versión antigua),
    # se pasa al siguiente en vez de rendirse y caer a la voz de macOS.
    edge_result = None
    edge_cmd_usado = None
    for cmd in EDGE_TTS_CANDIDATES:  # cada candidato ya es una lista de argv
        try:
            edge_result = subprocess.run(
                cmd + [
                    '--voice', TTS_VOICE,
                    '--text', script_text,
                    '--write-media', str(temp_mp3)
                ],
                capture_output=True,
                text=True,
                timeout=300  # 5 minutos máx
            )
        except FileNotFoundError:
            print(f"   … {' '.join(cmd)} no existe, paso al siguiente")
            continue
        except subprocess.TimeoutExpired:
            print(f"   ❌ Timeout en {' '.join(cmd)} (más de 5 minutos)")
            return None

        # Éxito = rc 0 Y un MP3 con contenido. El rc solo NO basta: un console-script con
        # shebang roto puede terminar "bien" sin haber escrito audio.
        if edge_result.returncode == 0 and temp_mp3.exists() and temp_mp3.stat().st_size > 0:
            print(f"   ✓ Audio generado con {' '.join(cmd)}")
            VOICE_ENGINE = f"edge ({TTS_VOICE})"
            edge_cmd_usado = ' '.join(cmd)
            break

        print(f"   ⚠️  {' '.join(cmd)} falló (rc={edge_result.returncode}): {str(edge_result.stderr)[:150]}")

    if edge_result is None or edge_result.returncode != 0 \
            or not (temp_mp3.exists() and temp_mp3.stat().st_size > 0):
        print(f"   ❌ Ningún edge-tts funcionó (ni el binario de ~/.local/bin, ni 'python -m edge_tts', ni el del PATH).")
        print(f"   💡 Comprobar: edge-tts --version (debe ser >= 7.3.1) y actualizar con")
        print(f"      uv tool install --force edge-tts")
        return None
    # Esperar que el archivo exista
    import time
    for _ in range(10):
        if temp_mp3.exists() and temp_mp3.stat().st_size > 0:
            break
        time.sleep(0.5)

    if not temp_mp3.exists():
        print(f"   ❌ El archivo MP3 no se generó")
        return None

    print(f"   ✓ MP3 generado: {temp_mp3.stat().st_size / 1024:.1f} KB")

    # Paso 2: Convertir a OGG/Opus con ffmpeg
    print(f"   🎵 Convirtiendo a OGG/Opus...")

    ffmpeg_result = subprocess.run(
        [
            'ffmpeg', '-y',
            '-i', str(temp_mp3),
            '-codec:a', 'libopus',
            '-b:a', AUDIO_BITRATE,
            '-ar', AUDIO_SAMPLE_RATE,
            '-ac', '1',  # mono
            '-vbr', 'on',
            '-application', 'voip',  # CRÍTICO: optimización para voz en Telegram
            str(output_path)
        ],
        capture_output=True,
        text=True,
        timeout=120
    )

    # Limpiar temporal
    if temp_mp3.exists():
        temp_mp3.unlink()

    if ffmpeg_result.returncode != 0:
        print(f"   ❌ Error en ffmpeg: {ffmpeg_result.stderr[:200]}")
        return None

    print(f"   ✓ OGG generado: {output_path.stat().st_size / 1024:.1f} KB")

    # Esperar que el archivo esté completamente escrito
    time.sleep(0.5)

    return str(output_path)

def generate_audio_tts_macos(script_text, output_path):
    """
    Fallback: Genera audio usando macOS 'say' + ffmpeg.
    
    Formato: OGG/Opus 48kHz mono 32kbps (óptimo para Telegram voice bubble)
    """
    
    audio_dir = output_path.parent
    audio_dir.mkdir(parents=True, exist_ok=True)
    
    # Paso 1: Generar AIFF temporal con macOS say
    temp_aiff = audio_dir / f"temp_{datetime.now().strftime('%Y%m%d_%H%M%S')}.aiff"
    
    global VOICE_ENGINE
    VOICE_ENGINE = "macOS (voz de respaldo: Monica)"
    print(f"   🎙️  Generando audio con macOS say (voz: Monica)...")
    
    say_result = subprocess.run(
        ['say', '-o', str(temp_aiff), '-v', 'Monica', script_text],
        capture_output=True,
        text=True,
        timeout=300  # 5 minutos máx
    )
    
    if say_result.returncode != 0:
        print(f"   ❌ Error en 'say': {say_result.stderr}")
        return None
    
    # Esperar que el archivo exista
    import time
    for _ in range(10):
        if temp_aiff.exists() and temp_aiff.stat().st_size > 0:
            break
        time.sleep(0.5)
    
    if not temp_aiff.exists():
        print(f"   ❌ El archivo AIFF no se generó")
        return None
    
    print(f"   ✓ AIFF generado: {temp_aiff.stat().st_size / 1024:.1f} KB")
    
    # Paso 2: Convertir a OGG/Opus con ffmpeg
    print(f"   🎵 Convirtiendo a OGG/Opus...")
    
    ffmpeg_result = subprocess.run(
        [
            'ffmpeg', '-y',
            '-i', str(temp_aiff),
            '-codec:a', 'libopus',
            '-b:a', AUDIO_BITRATE,
            '-ar', AUDIO_SAMPLE_RATE,
            '-ac', '1',  # mono
            '-vbr', 'on',
            '-application', 'voip',  # CRÍTICO: optimización para voz en Telegram
            str(output_path)
        ],
        capture_output=True,
        text=True,
        timeout=120
    )
    
    # Limpiar temporal
    if temp_aiff.exists():
        temp_aiff.unlink()
    
    if ffmpeg_result.returncode != 0:
        print(f"   ❌ Error en ffmpeg: {ffmpeg_result.stderr[:200]}")
        return None
    
    print(f"   ✓ OGG generado: {output_path.stat().st_size / 1024:.1f} KB")
    
    # Esperar que el archivo esté completamente escrito
    time.sleep(0.5)
    
    return str(output_path)

def generate_audio_tts_phonon(script_text, output_path):
    """
    Genera audio con Phonon (ptts) — 100 % local, sin nube, sin API keys.

    Formato: OGG/Opus 48kHz mono 32kbps (óptimo para Telegram voice bubble)
    Requiere: ptts instalado (brew install gradium-ai/tap/ptts) y el modelo ya cacheado.
    """
    global VOICE_ENGINE
    import time

    audio_dir = output_path.parent
    temp_wav = audio_dir / f"temp_{datetime.now().strftime('%Y%m%d_%H%M%S')}.wav"

    print(f"   🎙️  Generando audio con Phonon local (voz: {PTTS_VOICE})...")

    try:
        ptts_result = subprocess.run(
            [
                PTTS_BIN,
                '--lang', PTTS_LANG,
                '--model', PTTS_MODEL,
                '--voice', PTTS_VOICE,
                '-o', str(temp_wav),
                script_text,          # se pasa como argumento, sin shell: no hay problema de comillas
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
    except FileNotFoundError:
        print(f"   … {PTTS_BIN} no existe, paso a edge-tts")
        return None
    except subprocess.TimeoutExpired:
        print(f"   ❌ Timeout de ptts (más de 5 minutos)")
        return None

    if ptts_result.returncode != 0 or not temp_wav.exists():
        print(f"   ⚠️  ptts falló: {str(ptts_result.stderr)[:200]}")
        return None

    print(f"   ✓ WAV generado: {temp_wav.stat().st_size / 1024:.1f} KB")

    ffmpeg_result = subprocess.run(
        [
            'ffmpeg', '-y',
            '-i', str(temp_wav),
            '-codec:a', 'libopus',
            '-b:a', AUDIO_BITRATE,
            '-ar', AUDIO_SAMPLE_RATE,
            '-ac', '1',
            '-vbr', 'on',
            '-application', 'voip',
            str(output_path),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )

    if temp_wav.exists():
        temp_wav.unlink()

    if ffmpeg_result.returncode != 0:
        print(f"   ❌ Error en ffmpeg: {ffmpeg_result.stderr[:200]}")
        return None

    VOICE_ENGINE = f"phonon ({PTTS_VOICE})"
    print(f"   ✓ OGG generado: {output_path.stat().st_size / 1024:.1f} KB")
    time.sleep(0.5)

    return str(output_path)

def generate_audio_tts(script_text, output_path):
    """
    Genera audio usando el mejor TTS disponible.

    Prioridad (cambiada el 04.11.2026, al elegir Davinson la voz Ximena):
    1. Edge TTS — voz es-ES-XimenaNeural (requiere internet)
    2. Phonon / ptts (LOCAL, sin nube, gratis) — respaldo, voz Celia
    3. macOS say (último recurso, voz robótica, avisa en el mensaje)

    Phonon va segundo y no primero porque su voz titular es Celia, no Ximena. Se mantiene
    en la cadena para que un fallo de edge-tts no deje el briefing sin voz decente: antes,
    si Edge caía, se iba directo a la voz robótica del sistema.
    """

    result = generate_audio_tts_edge(script_text, output_path)

    if result is None:
        print(f"   ⚠️  Edge TTS falló, paso a Phonon local (voz Celia)...")
        if PTTS_ENABLED:
            result = generate_audio_tts_phonon(script_text, output_path)

    if result is None:
        print(f"   ⚠️  Phonon falló, usando fallback macOS say...")
        result = generate_audio_tts_macos(script_text, output_path)

    # Deja constancia inequívoca del motor y la voz usados, para poder verificarlos en el log.
    print(f"   🎧 MOTOR TTS FINAL: {VOICE_ENGINE}  ->  {result}")
    return result

def _tamano(path):
    """Tamaño en bytes, o 0 si el fichero no existe."""
    try:
        return Path(path).stat().st_size
    except OSError:
        return 0


def ajustar_bitrate_si_hace_falta(audio_path):
    """Devuelve la ruta del audio a enviar, recomprimiéndolo si pasa del límite de Telegram.

    Por encima de 1 MB Telegram no dibuja la onda y la nota llega con la barra plana y sin
    espectro (medido el 06.11.2026). Recomprimir a 20 kbps es suficiente para un guion normal.
    """
    ruta = Path(audio_path)
    if _tamano(ruta) <= LIMITE_VOZ_BYTES:
        return str(ruta)

    reducido = ruta.with_name(ruta.stem + '_20k' + ruta.suffix)
    print(f"     Audio de {_tamano(ruta)/1024:.0f} KB, por encima del límite de Telegram "
          f"({LIMITE_VOZ_BYTES/1024:.0f} KB): recomprimo a {AUDIO_BITRATE_RESPALDO}...")
    res = subprocess.run(
        ['ffmpeg', '-y', '-i', str(ruta), '-codec:a', 'libopus',
         '-b:a', AUDIO_BITRATE_RESPALDO, '-ar', AUDIO_SAMPLE_RATE, '-ac', '1',
         '-vbr', 'on', '-application', 'voip', str(reducido)],
        capture_output=True, text=True, timeout=180
    )
    if res.returncode != 0 or not reducido.exists():
        print(f"   ❌ No se pudo recomprimir: {res.stderr[:150]}")
        return str(ruta)
    print(f"   ✓ Recomprimido: {_tamano(reducido)/1024:.0f} KB")
    return str(reducido)


def dividir_guion(texto, max_palabras):
    """Parte el guion en trozos que quepan en una nota de voz con onda.

    Corta en final de frase, nunca a mitad. Se usa solo como último recurso, cuando ni a
    20 kbps el audio cabe en una sola nota.
    """
    frases = re.split(r'(?<=[.!?])\s+', (texto or '').strip())
    partes, actual, n = [], [], 0
    for frase in frases:
        palabras = len(frase.split())
        if actual and n + palabras > max_palabras:
            partes.append(' '.join(actual))
            actual, n = [], 0
        actual.append(frase)
        n += palabras
    if actual:
        partes.append(' '.join(actual))
    return partes


def preparar_audios(audio_script, date_str, audio_path, audio_file):
    """Devuelve la lista de audios a enviar.

    Por encima de 1 MB Telegram no dibuja la onda de la nota de voz, así que hay que decidir algo.
    Bajar el bitrate se probó el 06.11.2026 y se oyó peor, así que lo primero es **partir el guion
    en varias notas de voz manteniendo la calidad**; recomprimir queda como último recurso, solo
    si un trozo suelto sigue pasándose.
    """
    if _tamano(audio_file) <= LIMITE_VOZ_BYTES:
        return [Path(audio_file)]

    margen = int(LIMITE_VOZ_BYTES * 0.92)  # deja aire para no quedar al borde del límite
    trozos_necesarios = max(2, math.ceil(_tamano(audio_file) / margen))
    palabras = len(audio_script.split())
    tope = max(60, palabras // trozos_necesarios + 10)
    partes = dividir_guion(audio_script, tope)

    print(f"     Audio de {_tamano(audio_file)/1024:.0f} KB, por encima del límite de Telegram "
          f"({LIMITE_VOZ_BYTES/1024:.0f} KB): lo parto en {len(partes)} notas de voz, "
          f"manteniendo {AUDIO_BITRATE}")

    generados = []
    for i, parte in enumerate(partes, 1):
        parte_path = BASE_DIR / 'output' / 'audio' / f"briefing_{date_str}_p{i}.ogg"
        generado = generate_audio_tts(parte, parte_path)
        if generado:
            generados.append(Path(ajustar_bitrate_si_hace_falta(generado)))

    if not generados:
        print(f"   ⚠️  No se pudo generar ninguna parte; se envía el audio completo recomprimido")
        return [Path(ajustar_bitrate_si_hace_falta(audio_file))]
    return generados


def send_to_telegram(markdown_text, audio_paths):
    """
    Envía el briefing a Telegram.
    
    IMPORTANTE: Para que Telegram muestre la barra de progreso,
    debemos usar la etiqueta [[audio_as_voice]] antes del MEDIA:
    """
    
    print(f"   📬 Enviando a Telegram...")

    # GUARDA news-local: con el envio desactivado (por defecto) NO se llama a 'hermes'.
    # El briefing se guarda en output/voicenotes/ para poder revisarlo a mano.
    if not TELEGRAM_ENABLED:
        destino = BASE_DIR / 'output' / 'voicenotes' / f"telegram_simulado_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        destino.parent.mkdir(parents=True, exist_ok=True)
        rutas = audio_paths if isinstance(audio_paths, (list, tuple)) else [audio_paths]
        with open(destino, 'w', encoding='utf-8') as fh:
            fh.write("=== TEXTO QUE SE ENVIARIA A TELEGRAM ===\n\n")
            fh.write(markdown_text)
            fh.write("\n\n=== AUDIO(S) ===\n")
            for r in rutas:
                fh.write(f"MEDIA:{r}\n")
        print(f"   [SIMULADO] envio desactivado (BRIEFING_TELEGRAM=0). Guardado en: {destino}")
        print(f"   [SIMULADO] {len(rutas)} audio(s), nada ha salido de la maquina.")
        return True

    # Si el audio salió con la voz de respaldo, se avisa EN EL PROPIO MENSAJE.
    # Motivo: el 14 y el 15.10.2026 el briefing cayó a la voz de macOS sin decir nada.
    if VOICE_ENGINE and str(VOICE_ENGINE).startswith("phonon"):
        markdown_text = (
            "ℹ️ *Aviso: hoy el audio va con la voz local de respaldo (Celia), porque Edge TTS "
            "no respondió. La voz habitual volverá en el próximo envío.*\n\n"
            + markdown_text
        )

    if VOICE_ENGINE and str(VOICE_ENGINE).startswith("macOS"):
        markdown_text = (
            "⚠️ *Aviso: el audio de hoy se ha generado con la voz de respaldo del sistema "
            "(Edge TTS falló). La voz habitual volverá en el próximo envío.*\n\n"
            + markdown_text
        )
    
    # Opción A: Usar hermes send (recomendado)
    try:
        # Telegram tiene límite de 4096 chars por mensaje
        # Dividir en múltiples mensajes si es necesario
        MAX_MSG_LENGTH = 4000  # margen de seguridad
        
        if len(markdown_text) > MAX_MSG_LENGTH:
            # Dividir en múltiples mensajes en límites de categoría
            lines = markdown_text.split('\n')
            parts = []
            current_part = []
            current_length = 0
            
            for line in lines:
                line_len = len(line) + 1  # +1 por newline
                if current_length + line_len > MAX_MSG_LENGTH and current_part:
                    # Guardar parte actual y empezar nueva
                    parts.append('\n'.join(current_part))
                    current_part = []
                    current_length = 0
                current_part.append(line)
                current_length += line_len
            
            if current_part:
                parts.append('\n'.join(current_part))
            
            # Enviar cada parte
            for i, part in enumerate(parts, 1):
                print(f"   📤 Enviando parte {i}/{len(parts)} ({len(part)} chars)...")
                hermes_part = subprocess.run(
                    ['hermes', 'send', '--to', 'telegram', part],
                    capture_output=True,
                    text=True,
                    timeout=60
                )
                
                if hermes_part.returncode != 0:
                    print(f"     Error enviando parte {i}: {hermes_part.stderr[:100]}")
                else:
                    print(f"   ✓ Parte {i} enviada")
        else:
            # Enviar todo en un mensaje
            print(f"   📤 Enviando markdown ({len(markdown_text)} chars)...")
            hermes_text = subprocess.run(
                ['hermes', 'send', '--to', 'telegram', markdown_text],
                capture_output=True,
                text=True,
                timeout=60
            )
            
            if hermes_text.returncode != 0:
                print(f"     Error enviando texto: {hermes_text.stderr[:100]}")
            else:
                print(f"   ✓ Texto enviado")
        
        # Enviar audio como voice message con barra de progreso
        # CRÍTICO: Usar etiqueta [[audio_as_voice]] para que Telegram lo muestre como nota de voz
        if isinstance(audio_paths, (str, Path)):
            audio_paths = [audio_paths]

        for i, ruta in enumerate(audio_paths, 1):
            etiqueta = f" ({i}/{len(audio_paths)})" if len(audio_paths) > 1 else ""
            print(f"   🎵 Enviando audio{etiqueta} (voice message con barra de progreso)...")

            # Construir mensaje con etiqueta especial para voice
            voice_message = "[[audio_as_voice]]\nMEDIA:" + str(ruta)

            hermes_audio = subprocess.run(
                ['hermes', 'send', '--to', 'telegram', voice_message],
                capture_output=True,
                text=True,
                timeout=120
            )

            if hermes_audio.returncode != 0:
                print(f"     Error enviando audio: {hermes_audio.stderr[:100]}")
            else:
                print(f"   ✓ Audio enviado como nota de voz")
        
        return True
        
    except FileNotFoundError:
        print(f"     Comando 'hermes' no encontrado")
        print(f"    Alternativa: enviar manualmente los archivos")
        return False
    except Exception as e:
        print(f"    Error enviando: {e}")
        return False

# ==================== MAIN ====================

def main():
    parser = argparse.ArgumentParser(description='Paso 3: Publicar briefing')
    parser.add_argument(
        '--date',
        type=str,
        default=datetime.now().strftime('%Y%m%d'),
        help='Fecha a procesar (YYYYMMDD)'
    )
    
    args = parser.parse_args()
    date_str = args.date
    
    print(f"======================================================================")
    print(f"🎙️ Hermes Morning Briefing - Paso 3: Publicar")
    print(f"   Fecha: {date_str}")
    print(f"   Hora: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"======================================================================")
    
    # 1. Cargar datos traducidos
    print(f"\n▶️ Cargando datos traducidos...")
    try:
        data = load_translated_data(date_str)
        print(f"   ✅ Datos cargados")
    except FileNotFoundError as e:
        print(f"   ❌ Error: {e}")
        print(f"   💡 Ejecutá primero: python3 scripts/02_translate_local.py --date {date_str}")
        return 1
    
    # 2. Generar markdown
    print(f"\n▶️ Generando markdown...")
    markdown_text = generate_markdown_briefing(data)
    
    md_path = BASE_DIR / 'output' / 'markdown' / f"briefing_{date_str}.md"
    md_path.parent.mkdir(parents=True, exist_ok=True)
    
    with open(md_path, 'w', encoding='utf-8') as f:
        f.write(markdown_text)
    
    print(f"   ✓ Markdown: {md_path} ({md_path.stat().st_size / 1024:.1f} KB)")
    
    # 3. Generar audio script
    print(f"\n▶️ Generando audio script...")
    audio_script = generate_audio_script(data)
    
    script_path = BASE_DIR / 'output' / 'audio' / f"script_{date_str}.txt"
    script_path.parent.mkdir(parents=True, exist_ok=True)
    
    with open(script_path, 'w', encoding='utf-8') as f:
        f.write(audio_script)
    
    print(f"   ✓ Script: {script_path} ({script_path.stat().st_size / 1024:.1f} KB)")
    print(f"      Palabras: {len(audio_script.split())}")
    
    # 4. Generar audio TTS
    print(f"\n▶️ Generando audio TTS...")
    audio_path = BASE_DIR / 'output' / 'audio' / f"briefing_{date_str}.ogg"
    
    audio_file = generate_audio_tts(audio_script, audio_path)
    
    if audio_file is None:
        print(f"   ❌ Error generando audio")
        print(f"   💡 Verificá que edge-tts esté instalado: pip install edge-tts")
        return 1
    
    # 5. Ajustar tamaño: por encima de 1 MB Telegram no dibuja la onda de la nota de voz
    audios = preparar_audios(audio_script, date_str, audio_path, audio_file)

    # 6. Enviar a Telegram
    print(f"\n▶️ Enviando a Telegram...")
    send_success = send_to_telegram(markdown_text, audios)
    
    if send_success:
        print(f"   ✅ Briefing enviado a Telegram")
    else:
        print(f"   ⚠️  Error enviando a Telegram")
        print(f"   💡 Los archivos están guardados en:")
        print(f"      - Markdown: {md_path}")
        print(f"      - Audio: {audio_path}")
    
    print(f"\n✅ Paso 3 completado")
    
    return 0

if __name__ == '__main__':
    exit(main())
