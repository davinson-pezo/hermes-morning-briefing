#!/usr/bin/env python3
"""
Paso 2 (NUEVO, v2): traducir con un modelo local pequeno, con MUCHAS MENOS llamadas.

Historia de esta version (01.12.2026)
-------------------------------------
La v1 pedia TRES llamadas por noticia (titular, resumen y frase de voz) mas UNA llamada
extra por noticia para el guion: ~4 por noticia = 64 para 16 noticias, y con reintentos
se iba a 70-80. El usuario lo dijo claro: tarda demasiado para una tarea que es resumir y
dar estilo podcast.

La v2 agrupa el trabajo y saca el guion del modelo:

  1. AGRUPAR LA TRADUCCION. Se pide el titular y el resumen JUNTOS.
       - Estrategia preferida: UNA llamada por categoria que devuelve los titulares y
         resumenes de las DOS noticias (formato numerado). 8 llamadas.
       - Alternativa: UNA llamada por noticia que devuelve titular y resumen con etiquetas
         fijas ('TITULAR:' / 'RESUMEN:'). 16 llamadas.
       - Ultimo recurso (el que aguanta de verdad un modelo de 2B): UNA llamada por noticia
         que traduce el bloque "titular. resumen" y se separa en codigo. 16 llamadas.
  2. EL GUION NO LLAMA AL MODELO. Se cose en codigo con el titular ya traducido DELANTE del
     resumen ya traducido. Cero llamadas extra. Arregla el defecto de la v1: el guion saltaba
     directo al resumen y quien escuchaba no sabia de que noticia se hablaba.
  3. LIMPIEZA DEL GUION, toda en codigo (sin modelo): parentesis fuera, listas de temas
     convertidas en frases, conectores variados (no repetir 'Por otra parte' 16 veces),
     tildes conservadas y duplicaciones como 'de quinta generacion de la generacion' fuera.
  4. LO QUE NO SE ARREGLA EN CODIGO se acepta y se anota en el informe (posesivos ingleses,
     nombres propios cortos, palabras sin traducir): son defectos del modelo, no del codigo.

Estrategia por defecto: AUTO. Calibra con la primera categoria: prueba la agrupada, luego la
de dos campos y, si ninguna la sostiene, usa el bloque. El informe guarda cual acabo usandose.

Entrada:  data/raw/YYYYMMDD.json
Salida:   data/translated/YYYYMMDD.json  (lo que consume 03_publish.py)
          output/audio/script_YYYYMMDD.txt  (el guion locutado, montado en codigo)
Informe:  data/logs/translate_local_YYYYMMDD.json

Ejecutar:
  python3 scripts/02_translate_local.py --date 20261201
  python3 scripts/02_translate_local.py --date 20261201 --estrategia bloque
  python3 scripts/02_translate_local.py --date 20261201 --solo-guion   # reguion solo en codigo
"""

import argparse
import difflib
import json
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

# El cliente HTTP vive al lado. Se importa por ruta para poder lanzar el script suelto.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from llm_client import completar_plano, servidor_vivo, LLMError  # noqa: E402


BASE_DIR = Path(__file__).resolve().parent.parent

# ==================== PARAMETROS ====================

# Cuantas noticias por categoria se traducen (2 = igual que el briefing antiguo, para comparar).
MAX_NEWS_POR_CATEGORIA = 2
# Reintentos por campo/campo-bloque si un portero rechaza la respuesta.
REINTENTOS = 3
# El BLOQUE (titular+resumen juntos) es la llamada mas dificil: a temperatura baja el modelo
# a veces copia el texto extranjero sin traducir (medido con Burundi/Kabila). Subir la
# temperatura en cada intento es lo que rompe ese eco; de ahi mas intentos y escalada.
REINTENTOS_BLOQUE = 4
TEMPERATURAS_BLOQUE = [0.2, 0.4, 0.6, 0.8]

# Limites de longitud (en caracteres) por campo.
LONGITUD = {
    'titular': (12, 200),
    'resumen': (60, 700),
    'frase': (25, 400),
    'voz': (100, 900),
    'bloque': (30, 1400),
}

# Temperatura y max_tokens acotados por tarea.
PARAMS = {
    'titular': {'temperature': 0.1, 'max_tokens': 80},
    'resumen': {'temperature': 0.2, 'max_tokens': 220},
    'frase': {'temperature': 0.2, 'max_tokens': 90},
    'voz': {'temperature': 0.2, 'max_tokens': 280},
    'bloque': {'temperature': 0.2, 'max_tokens': 380},
}

# ==================== TEXTOS AUXILIARES (codigo, no modelo) ====================

# Entradillas por categoria. CON TILDES: son texto que se locuta, no una clave de programa.
GUION_ENTRADILLAS = {
    'INTERNACIONALES': 'En el plano internacional, ',
    'ALEMANIA': 'En Alemania, ',
    'POLONIA / SEGURIDAD': 'En Polonia y el flanco este de la OTAN, ',
    'CIENCIA': 'En el ámbito científico, ',
    'BIOTECNOLOGIA': 'En biotecnología, ',
    'BIOTECNOLOGÍA': 'En biotecnología, ',
    'TECNOLOGIA': 'En tecnología, ',
    'TECNOLOGÍA': 'En tecnología, ',
    'IA / MACHINE LEARNING': 'En inteligencia artificial, ',
    'DESARROLLO': 'Para los desarrolladores, ',
}
# Conectores de enlace entre noticias de una misma seccion. Se recorren en orden sin repetir el
# anterior: con 8 secciones hay 8 enlaces y ninguno se repite (defecto de la v1: 'Por otra parte'
# encabezaba casi todas las segundas noticias).
GUION_TRANSICIONES = [
    'Por otra parte, ', 'Además, ', 'También, ', 'Mientras tanto, ', 'Por su parte, ',
    'En otro orden de cosas, ', 'Asimismo, ', 'Al mismo tiempo, ', 'Igualmente, ', 'Del mismo modo, ',
]
ORDEN_CATEGORIAS = ['INTERNACIONALES', 'ALEMANIA', 'POLONIA / SEGURIDAD', 'CIENCIA', 'BIOTECNOLOGÍA',
                    'BIOTECNOLOGIA', 'TECNOLOGÍA', 'TECNOLOGIA', 'IA / MACHINE LEARNING', 'DESARROLLO']

# Empieces que no informan de nada (copiados del briefing antiguo).
IMPRESONALES_VACIOS = (
    'se evalúa', 'se evalúan', 'se propone', 'se proponen', 'se utiliza', 'se utilizan',
    'se usa', 'se usan', 'se analiza', 'se analizan', 'se estudia', 'se estudian',
    'se presenta', 'se presentan', 'se describe', 'se describen', 'se trata de',
)
# Conectores con los que una frase NO debe quedarse colgada al final (frase cortada a medias).
COLAS_COLGADAS = (' de', ' que', ' y', ' o', ' por', ' con', ' en', ' la', ' el', ' los', ' las',
                  ' un', ' una', ' para', ' como', ' al', ' del', ' su', ' se', ' sin', ' sobre')

UNIDADES = ['cero', 'uno', 'dos', 'tres', 'cuatro', 'cinco', 'seis', 'siete', 'ocho', 'nueve',
            'diez', 'once', 'doce', 'trece', 'catorce', 'quince', 'dieciseis', 'diecisiete',
            'dieciocho', 'diecinueve', 'veinte', 'veintiuno', 'veintidos', 'veintitres',
            'veinticuatro', 'veinticinco', 'veintiseis', 'veintisiete', 'veintiocho',
            'veintinueve']
UNIDADES_ES = ['cero', 'uno', 'dos', 'tres', 'cuatro', 'cinco', 'seis', 'siete', 'ocho', 'nueve',
               'diez', 'once', 'doce', 'trece', 'catorce', 'quince', 'dieciséis', 'diecisiete',
               'dieciocho', 'diecinueve', 'veinte', 'veintiuno', 'veintidós', 'veintitrés',
               'veinticuatro', 'veinticinco', 'veintiséis', 'veintisiete', 'veintiocho',
               'veintinueve']
DECENAS = {30: 'treinta', 40: 'cuarenta', 50: 'cincuenta', 60: 'sesenta', 70: 'setenta',
           80: 'ochenta', 90: 'noventa'}

INICIOS_MINUSCULA = {'el', 'la', 'los', 'las', 'un', 'una', 'unos', 'unas', 'se', 'este', 'esta',
                     'estos', 'estas', 'su', 'sus', 'tras', 'durante', 'investigadores', 'expertos',
                     'científicos', 'cientificos', 'más', 'menos', 'también', 'además', 'según', 'cada',
                     'nuevos', 'nuevas', 'estudio', 'investigación', 'millones', 'miles', 'cientos'}

# Palabras que delatan que un texto NO esta en espanol.
PALABRAS_OTRO_IDIOMA = {
    'the', 'and', 'of', 'in', 'with', 'for', 'as', 'to', 'from', 'on', 'by', 'after', 'into',
    'fears', 'study', 'new', 'how', 'why', 'what', 'when', 'who', 'is', 'are', 'was', 'were',
    'has', 'have', 'will', 'its', 'that', 'this', 'at', 'an', 'be', 'or',
    'die', 'der', 'das', 'und', 'mit', 'für', 'von', 'im', 'ist', 'sich', 'nicht', 'ein', 'eine',
    'auf', 'den', 'dem', 'des', 'als', 'auch', 'nach', 'bei', 'aus', 'werden', 'wird',
    'na', 'do', 'nie', 'jest', 'przez', 'oraz', 'który', 'która', 'dla', 'się', 'są', 'jest',
}
# Palabras funcionales tipicas del espanol (para confirmar que SI esta traducido).
PALABRAS_ES = {
    'el', 'la', 'los', 'las', 'un', 'una', 'de', 'del', 'que', 'en', 'se', 'por', 'con', 'para',
    'al', 'y', 'o', 'es', 'son', 'ha', 'han', 'su', 'sus', 'no', 'lo', 'más', 'pero', 'sobre',
    'entre', 'tras', 'si', 'como', 'este', 'esta', 'estos', 'estas', 'también', 'según', 'desde',
    'hasta', 'sin', 'cada', 'nuevo', 'nueva', 'ser', 'está', 'están', 'fue', 'fue', 'tras',
}

# Frases que, si aparecen en la respuesta, indican que el modelo copio el enunciado.
FRASES_DE_ORDEN = (
    'titular traducido', 'resumen de 1', 'resumen de', 'frase de voz', 'frase de ',
    'una sola frase', 'una linea', 'una línea', 'sin comillas', 'traduce al espanol',
    'traduce al español', 'traduce este', 'traduce el', 'devuelve solo', 'responde solo',
    'solo el titular', 'solo la frase', 'solo el resumen', 'formato pedido',
    'ejemplo de la forma', 'ejemplo:', 'resultado:', 'traduccion:', 'traducción:',
    'instruccion:', 'instrucción:', 'title_es', 'summary_es', 'frase_audio',
    'original:', 'texto a traducir', 'ahora traduce', 'ahora resume', 'ahora escribe',
    'la respuesta anterior', 'no valia', 'no valía',
)

# Ejemplos de la FORMA deseada. Neutros y de otro tema (un puente en un puerto) a proposito:
# un ejemplo cientifico o politico se cuela como contenido en las noticias del briefing.
EJEMPLO_TITULAR_ORIG = 'A new bridge opens over the old harbor'
EJEMPLO_TITULAR_RES = 'Un nuevo puente abre sobre el viejo puerto'
EJEMPLO_RESUMEN_ORIG = 'The city opened a new bridge over the old harbor on Friday to ease downtown traffic.'
EJEMPLO_RESUMEN_RES = 'La ciudad abrio un nuevo puente sobre el viejo puerto el viernes para aliviar el trafico del centro.'
EJEMPLO_FRASE_TEXTO = 'La ciudad abrio un nuevo puente sobre el viejo puerto para aliviar el trafico.'
EJEMPLO_FRASE_RES = 'La ciudad abre un nuevo puente sobre el viejo puerto para aliviar el trafico.'

# Palabras de contenido propias del ejemplo que NO existen en espanol: si reaparecen en la
# respuesta (y no estan en la fuente), el modelo copio el ejemplo.
TOKENS_EJEMPLO = {'bridge', 'opens', 'opened', 'harbor', 'traffic', 'downtown', 'friday'}

# Referencias por campo (original + resultado) para detectar copias literales del ejemplo.
REFERENCIAS_EJEMPLO = {
    'titular': (EJEMPLO_TITULAR_ORIG, EJEMPLO_TITULAR_RES),
    'resumen': (EJEMPLO_RESUMEN_ORIG, EJEMPLO_RESUMEN_RES),
    'frase': (EJEMPLO_FRASE_TEXTO, EJEMPLO_FRASE_RES),
}

# Palabras funcionales (para quedarnos con el CONTENIDO al buscar fugas del ejemplo).
_PALABRAS_VACIAS = set((
    'el la los las un una de del que en se por con para al y o es son ha han su sus no lo mas pero '
    'sobre entre tras si como este esta estos estas tambien segun desde hasta sin cada nuevo nueva '
    'ser ante bajo cabe contra e ni durante mediante fue fueron era eran esta estan al del'
).split())

# ==================== CONTADORES DE LA PASADA ====================

CONTADORES = {
    'items_total': 0,
    'items_ok': 0,          # los dos campos (titular+resumen) salieron limpios
    'items_con_fallo': 0,   # algun campo se quedo con respaldo tras agotar reintentos
    'llamadas': 0,          # peticiones HTTP con respuesta valida (traduccion)
    'llamadas_calibracion': 0,  # llamadas gastadas en decidir la estrategia
    'reintentos': 0,        # llamadas extra (a partir de la 2a por campo/bloque)
    'por_campo': {'titular': 0, 'resumen': 0, 'frase': 0, 'voz': 0, 'bloque': 0},
    'calibracion': {},      # estrategia -> resultado de la prueba
    'porteros': {},         # motivo -> veces que hizo repetir la llamada
    'residuos': {'titular': 0, 'resumen': 0, 'bloque': 0},  # campos sin resolver al final
    'estrategia_usada': '', # agrupada | dos_campos | bloque
}


def registrar_portero(motivo):
    CONTADORES['porteros'][motivo] = CONTADORES['porteros'].get(motivo, 0) + 1


# ==================== LIMPIEZA Y PORTEROS ====================

def _plegar(texto):
    """Quita acentos y pasa a minusculas, para comparar de forma robusta."""
    if texto is None:
        return ''
    sin_acentos = ''.join(c for c in unicodedata.normalize('NFD', texto)
                          if unicodedata.category(c) != 'Mn')
    return sin_acentos.lower()


def limpiar_respuesta(texto, campo):
    """Quita ruido obvio: fences de codigo, etiquetas iniciales, comillas envolventes."""
    t = (texto or '').strip()
    t = re.sub(r'^```[a-zA-Z]*\s*', '', t)
    t = re.sub(r'```$', '', t).strip()
    # etiquetas tipo "Resultado:", "Traduccion:", "Titular:", "Original:" al principio
    t = re.sub(r'^(resultado|traduccion|traducción|titular|resumen|espanol|español|salida|frase|'
               r'original|texto|entrada|respuesta)\s*:\s*', '', t, flags=re.IGNORECASE)
    t = t.strip().strip('"').strip('\u201c\u201d').strip("'").strip()
    if campo in ('titular', 'frase'):
        # el titular y la frase de voz van en una sola linea
        for linea in t.splitlines():
            if linea.strip():
                t = linea.strip()
                break
    t = re.sub(r'\s+', ' ', t).strip()
    # la frase de voz no debe acabar en dos puntos (resto de "Resultado:")
    t = t.rstrip(':').strip()
    # resumen, frase de voz y voz deben cerrar la frase: si el modelo omitio el punto, se anade.
    if campo in ('resumen', 'frase', 'voz') and t and t[-1] not in '.!?»"\'':
        t += '.'
    return t


def limpiar_fuente(texto):
    """Limpia la FUENTE antes de darsela al modelo: quita prefijos de arXiv y restos de HTML."""
    t = texto or ''
    t = re.sub(r'<[^>]+>', ' ', t)
    t = re.sub(r'^arXiv:\S+\s*', '', t)
    t = re.sub(r'Announce Type:\s*\w+\s*', '', t)
    t = re.sub(r'^ABSTRACT:\s*', '', t, flags=re.IGNORECASE)
    t = re.sub(r'^\s*Abstract:\s*', '', t, flags=re.IGNORECASE)
    t = re.sub(r'\s+', ' ', t).strip()
    return t


# ==================== LIMPIEZA DEL GUION (parrafos que se locutan) ====================
# El guion de la v1 salio con parentesis («(CDU)»), con un posesivo ingles («Elon Musk's SpaceX»),
# con una palabra duplicada («de quinta generacion de la generacion») y con un teletipo leido en
# alto («Conflicto sobre la jubilacion, entrevista a...»). Nada de eso se dice en voz alta. Se
# limpia aqui, en codigo, para no depender del modelo.

# Conectores que, entre dos apariciones de la MISMA palabra, delatan una duplicacion accidental
# («generacion de la generacion»). Se excluye «a» y «y» para no romper «poco a poco» / «dia a dia».
_CONECTORES_DUPLICACION = 'de|del|la|el|los|las|un|una|que|al|en'


def _quitar_parentesis(texto):
    """Elimina los parentesis y su contenido: en un podcast no se leen.

    «Hubertus Heil (SPD), se lanzo...» -> «Hubertus Heil, se lanzo...» (con las comas arregladas).
    """
    t = re.sub(r'\s*\([^)]*\)', '', texto)
    t = re.sub(r'\s+([,.;:])', r'\1', t)          # espacio antes de un signo
    t = re.sub(r'([,;:])\s*[,;:]+', r'\1', t)      # signos duplicados
    t = re.sub(r'([,;])\s*\.', '.', t)
    return re.sub(r'\s{2,}', ' ', t).strip()


def _arreglar_posesivo_ingles(texto):
    """«Elon Musk's SpaceX» -> «SpaceX, de Elon Musk».

    Solo actua sobre posesivos de nombres propios y simula una aposicion, que es como se dice en
    voz alta. No toca «Kim's second meeting» (cabeza en minuscula), donde romperia la frase.
    """
    palabra = r'[A-ZÁÉÍÓÚÑÜ][\w\-]*'
    patron = re.compile(rf"((?:{palabra}\s+)*{palabra})'s\s+((?:{palabra}\s+)*{palabra})")
    return patron.sub(r'\2, de \1', texto)


def _quitar_repeticion_palabra(texto):
    """Colapsa una palabra repetida de inmediato con solo conectores en medio.

    «de quinta generacion de la generacion» -> «de quinta generacion».
    """
    patron = re.compile(
        r'\b(\w{4,})\b(?:\s+(?:' + _CONECTORES_DUPLICACION + r'))+\s+\1\b', re.IGNORECASE)
    anterior = None
    while anterior != texto:
        anterior = texto
        texto = patron.sub(r'\1', texto)
    return texto


# Marca de apartado de una lista numerada: «1.)», «2)», «3.» ... seguida de mayuscula.
_ITEM_RE = re.compile(r'\b\d{1,2}\s*[.)]\s*(?:[.)]\s*)?(?=[A-ZÁÉÍÓÚÑÜ¿«])')


def _es_lista_de_temas(texto):
    """True si el texto es un teletipo numerado (>=2 apartados «1.)», «2)», ...)."""
    return len(_ITEM_RE.findall(texto)) >= 2


def _convertir_lista_en_frase(texto):
    """Convierte un teletipo numerado en una frase con verbo.

    «Berlin Directo... con los siguientes temas: 1.) Conflicto sobre la jubilacion, 2.) Entrevistar
    a Johannes Winkel (CDU), ...» -> «Berlin Directo... se ocupó de la disputa por la jubilacion,
    la entrevista con Johannes Winkel y la falta de liderazgo del SPD».
    """
    marcas = list(_ITEM_RE.finditer(texto))
    if len(marcas) < 2:
        return texto
    cabecera = texto[:marcas[0].start()].strip()
    cabecera = re.sub(r'(?i)[,;:]?\s*(con\s+)?(los\s+)?(siguientes\s+)?temas\s*:?\s*$',
                      '', cabecera).strip(' ,;:.')
    apartados = []
    for i, mk in enumerate(marcas):
        fin = marcas[i + 1].start() if i + 1 < len(marcas) else len(texto)
        apartado = texto[mk.end():fin].strip(' ,;:.')
        if apartado:
            apartados.append(apartado)
    if not apartados:
        return texto
    reescritos = []
    for a in apartados:
        a = re.sub(r'(?i)^entrevistas?r?\s+a\b', 'la entrevista con', a)
        a = re.sub(r'(?i)^entrevista\s+a\b', 'la entrevista con', a)
        a = re.sub(r'(?i)^falta\s+de\b', 'la falta de', a)
        a = a[0].lower() + a[1:] if a else a           # va dentro de una enumeracion, tras «de»
        if re.match(r'(?i)^(el|la|los|las|un|una|este|esta|mi|su)\b', a) is None \
                and re.search(r'(?i)(a|e|ión|dad|tad|ud|umbre)$', a.split()[0]):
            a = 'la ' + a
        reescritos.append(a)
    cuerpo = reescritos[0] if len(reescritos) == 1 else ', '.join(reescritos[:-1]) + ' y ' + reescritos[-1]
    sujeto = cabecera if cabecera else 'El programa'
    return f"{sujeto} se ocupó de {cuerpo}."


def _recortar_frases(texto, maximo=3):
    """Deja como mucho «maximo» frases."""
    frases = re.split(r'(?<=[.!?])\s+', texto.strip())
    return ' '.join(frases[:maximo]).strip() if len(frases) > maximo else texto.strip()


def limpiar_guion(texto):
    """Deja un parrafo del guion locutable: sin parentesis, sin posesivos ingleses, sin duplicados,
    con las listas de temas convertidas en frases con verbo y con una longitud de podcast."""
    t = texto or ''
    t = _quitar_parentesis(t)
    t = _arreglar_posesivo_ingles(t)
    t = _quitar_repeticion_palabra(t)
    if _es_lista_de_temas(t):
        t = _convertir_lista_en_frase(t)
    t = re.sub(r'\s+', ' ', t).strip()
    return _recortar_frases(t)


def _prelimpiar_fuente_guion(texto):
    """Limpia la FUENTE del bloque ANTES de darsela al modelo (solo lo que no depende del idioma)."""
    t = _quitar_parentesis(texto or '')
    t = _arreglar_posesivo_ingles(t)
    t = _quitar_repeticion_palabra(t)
    return re.sub(r'\s+', ' ', t).strip()


def quitar_frases_ejemplo(texto, campo):
    """Elimina del resultado las frases que son copia del ejemplo."""
    if not texto:
        return texto
    referencias = [_plegar(r) for r in REFERENCIAS_EJEMPLO.get(campo, [])]
    frases = re.split(r'(?<=[.!?])\s+', texto)
    conservadas = [fr for fr in frases
                   if not any(difflib.SequenceMatcher(None, _plegar(fr), ref).ratio() >= 0.7
                              for ref in referencias)]
    return ' '.join(conservadas).strip()


def contiene_orden(texto):
    p = _plegar(texto)
    return any(frase in p for frase in FRASES_DE_ORDEN)


def parece_json(texto):
    if '{' in texto or '}' in texto or '[' in texto and ']' in texto:
        return True
    if texto.count('"') >= 4 or texto.count("'") >= 6:
        return True
    return False


def tiene_bucle(texto):
    """Detecta repeticiones: si un bloque de 6 palabras aparece dos veces, es un bucle."""
    palabras = _plegar(texto).split()
    if len(palabras) < 12:
        return False
    vistos = set()
    for i in range(len(palabras) - 5):
        gramo = ' '.join(palabras[i:i + 6])
        if gramo in vistos:
            return True
        vistos.add(gramo)
    return False


def se_parece_a_ejemplo(texto, campo, fuente=''):
    """Detecta fugas del ejemplo: copia literal (original o resultado) o palabras de contenido
    propias del ejemplo que reaparecen en la respuesta y no estan en la fuente."""
    if campo not in REFERENCIAS_EJEMPLO:
        return False
    for ref in REFERENCIAS_EJEMPLO[campo]:
        if difflib.SequenceMatcher(None, _plegar(texto), _plegar(ref)).ratio() >= 0.6:
            return True
    contenido_out = _contenido(texto)
    comunes = contenido_out & TOKENS_EJEMPLO
    contenido_fuente = _contenido(fuente)
    return len(comunes) >= 2 and len(comunes) > len(contenido_out & contenido_fuente)


def _contenido(texto):
    """Conjunto de palabras de contenido (>=5 letras, sin funcionales) de un texto."""
    return {w for w in re.findall(r'[a-z]+', _plegar(texto))
            if w not in _PALABRAS_VACIAS and len(w) >= 5}


def en_espanol(texto):
    palabras = re.findall(r'[a-z]+', _plegar(texto))
    if not palabras:
        return True
    otros = sum(1 for w in palabras if w in PALABRAS_OTRO_IDIOMA)
    espan = sum(1 for w in palabras if w in PALABRAS_ES)
    return not (otros >= 2 and otros > espan)


def sin_traducir(texto, fuente):
    """El texto se parece demasiado al original y el original tiene palabras de otro idioma."""
    if not fuente:
        return False
    hay_otro = any(w in PALABRAS_OTRO_IDIOMA for w in re.findall(r'[a-z]+', _plegar(fuente)))
    if not hay_otro:
        return False
    ratio = difflib.SequenceMatcher(None, _plegar(texto), _plegar(fuente)).ratio()
    return ratio >= 0.85


def revisar(campo, texto, fuente):
    """Devuelve la lista de motivos (codigos) por los que la respuesta no vale. Vacia = vale."""
    fallos = []
    minimo, maximo = LONGITUD[campo]
    if not texto:
        return ['vacio']
    if len(texto) < minimo:
        fallos.append('corto')
    if len(texto) > maximo:
        fallos.append('largo')
    if contiene_orden(texto):
        fallos.append('orden')
    if parece_json(texto):
        fallos.append('json')
    if tiene_bucle(texto):
        fallos.append('bucle')
    if se_parece_a_ejemplo(texto, campo, fuente):
        fallos.append('ejemplo')
    if not en_espanol(texto):
        fallos.append('idioma')
    if campo != 'voz' and sin_traducir(texto, fuente):
        fallos.append('sin_traducir')
    if campo in ('resumen', 'frase', 'voz', 'bloque'):
        if texto.lower().rstrip('.').rstrip().endswith(COLAS_COLGADAS):
            fallos.append('sin_cerrar')
    return fallos


# ==================== ENCARGOS POR CAMPO SUELTO (base del respaldo) ====================

def orden_titular(titulo, con_ejemplo=True):
    ejemplo = (f"Ejemplo:\nOriginal: {EJEMPLO_TITULAR_ORIG}\n"
               f"Resultado: {EJEMPLO_TITULAR_RES}\n\n") if con_ejemplo else ''
    return (
        "Traduce al espanol el titular de una noticia. Devuelve solo el titular traducido, "
        "en una linea y sin comillas.\n\n"
        f"{ejemplo}"
        f"Ahora traduce este titular:\nOriginal: {titulo}\nResultado:"
    )


def orden_resumen(descripcion, con_ejemplo=True):
    ejemplo = (f"Ejemplo:\nOriginal: {EJEMPLO_RESUMEN_ORIG}\n"
               f"Resultado: {EJEMPLO_RESUMEN_RES}\n\n") if con_ejemplo else ''
    return (
        "Resume en espanol, en una o dos frases completas, esta noticia. Devuelve solo el resumen, "
        "sin comillas.\n\n"
        f"{ejemplo}"
        f"Ahora resume esta noticia:\nOriginal: {descripcion}\nResultado:"
    )


def orden_frase(resumen_es, con_ejemplo=True):
    ejemplo = (f"Ejemplo:\nTexto: {EJEMPLO_FRASE_TEXTO}\n"
               f"Frase: {EJEMPLO_FRASE_RES}\n\n") if con_ejemplo else ''
    return (
        "Escribe en espanol UNA sola frase corta, de menos de 25 palabras, para leer en voz alta. "
        "Devuelve solo la frase, sin comillas.\n\n"
        f"{ejemplo}"
        f"Ahora escribe la frase para este texto:\nTexto: {resumen_es}\nFrase:"
    )


def construir_orden(campo, fuente, con_ejemplo=True):
    if campo == 'titular':
        return orden_titular(fuente, con_ejemplo)
    if campo == 'resumen':
        return orden_resumen(fuente, con_ejemplo)
    return orden_frase(fuente, con_ejemplo)


def traducir_campo(campo, fuente):
    """Traduce un UNICO campo. Devuelve (texto, ok). Respaldo de la estrategia de bloque."""
    if not (fuente or '').strip():
        return '', False
    params = PARAMS[campo]
    for intento in range(1, REINTENTOS + 1):
        orden_base = construir_orden(campo, fuente, con_ejemplo=(intento == 1))
        CONTADORES['por_campo'][campo] += 1
        if intento > 1:
            CONTADORES['reintentos'] += 1
        try:
            respuesta = completar_plano(orden_base, temperature=params['temperature'],
                                        max_tokens=params['max_tokens'])
        except LLMError as e:
            registrar_portero('error_llm')
            print(f"      intento {intento}/{REINTENTOS} [{campo}]: la llamada fallo ({e})")
            continue
        CONTADORES['llamadas'] += 1
        limpio = quitar_frases_ejemplo(limpiar_respuesta(respuesta, campo), campo)
        fallos = revisar(campo, limpio, fuente)
        if not fallos:
            return limpio, True
        for f in fallos:
            registrar_portero(f)
        print(f"      intento {intento}/{REINTENTOS} [{campo}]: {', '.join(fallos)}")
    return '', False


# ==================== ESTRATEGIA 1: BLOQUE (titular + resumen en UNA llamada) ====================
# Es la que aguanta de verdad un modelo de 2B: se le da UN texto "titular. resumen" y se le pide
# traducirlo entero. La respuesta empieza por el titular traducido y sigue con el resumen; la
# separacion en dos campos se hace en codigo, cortando en la primera frase.

def limpiar_bloque(texto):
    """Limpia el bloque traducido: fences, etiquetas que el modelo antepone y comillas."""
    t = (texto or '').strip()
    t = re.sub(r'^```[a-zA-Z]*\s*', '', t)
    t = re.sub(r'```$', '', t).strip()
    # «El titular es:», «El titular y el resumen son:», «Titular en espanol:» ... fuera.
    t = re.sub(r'(?i)\b(?:el\s+)?(?:titular|el\s+titular)\s*(?:y\s+el\s+resumen)?\s*'
               r'(?:es|son|en\s+espa[ñn]ol)?\s*:\s*', '', t)
    t = re.sub(r'(?i)\b(?:el\s+)?resumen\s*(?:es|en\s+espa[ñn]ol)?\s*:\s*', '', t)
    # comillas de todo tipo (en un podcast no se leen)
    t = re.sub(r'["“”«»\'`]', '', t)
    t = re.sub(r'\s+', ' ', t).strip()
    if t and t[-1] not in '.!?»"\'':
        t += '.'
    return t


def separar_titular_resumen(bloque):
    """Corta el bloque en (titular, resumen) en la primera frase. Si vino fusionado, resumen=''."""
    bloque = (bloque or '').strip()
    frases = re.split(r'(?<=[.!?])\s+', bloque)
    if len(frases) <= 1:
        return bloque, ''
    return frases[0].strip(), ' '.join(frases[1:]).strip()


def orden_bloque(titulo, descripcion):
    """Orden de UNA llamada que traduce titular y resumen juntos (sin etiquetas que el modelo copie)."""
    return (
        "Traduce al espanol el texto de abajo. El texto tiene un titular y un resumen. "
        "Traduce primero el titular y despues el resumen, en frases completas. "
        "Devuelve solo la traduccion.\n\n"
        f"Texto: {titulo}. {descripcion}\nTraduccion:"
    )


def traducir_bloque(titulo_orig, desc_orig):
    """Traduce titular+resumen en UNA llamada. Devuelve (bloque_es, ok)."""
    fuente = f"{titulo_orig}. {desc_orig}".strip() if desc_orig else titulo_orig
    fuente = _prelimpiar_fuente_guion(fuente)
    for intento in range(1, REINTENTOS_BLOQUE + 1):
        CONTADORES['por_campo']['bloque'] += 1
        if intento > 1:
            CONTADORES['reintentos'] += 1
        temperatura = TEMPERATURAS_BLOQUE[min(intento - 1, len(TEMPERATURAS_BLOQUE) - 1)]
        try:
            respuesta = completar_plano(orden_bloque(titulo_orig, desc_orig),
                                        temperature=temperatura,
                                        max_tokens=PARAMS['bloque']['max_tokens'])
        except LLMError as e:
            registrar_portero('error_llm')
            print(f"      intento {intento}/{REINTENTOS_BLOQUE} [bloque]: la llamada fallo ({e})")
            continue
        CONTADORES['llamadas'] += 1
        limpio = limpiar_bloque(respuesta)
        fallos = revisar('bloque', limpio, fuente)
        if not fallos:
            return limpio, True
        for f in fallos:
            registrar_portero(f)
        print(f"      intento {intento}/{REINTENTOS_BLOQUE} [bloque]: {', '.join(fallos)}")
    return '', False


# ==================== ESTRATEGIA 2: AGRUPADA POR CATEGORIA ====================
# UNA llamada por categoria que devuelve los titulares y resumenes de las DOS noticias, en formato
# numerado. Medido el 01.12.2026: el modelo de 2B NO lo sostiene (copia el enunciado o devuelve la
# plantilla), pero se deja implementado y se prueba primero.

_LABEL_RE = re.compile(r'(?i)(TITULAR|RESUMEN)\s*(\d{1,2})?\s*[:.)]\s*')


def parsear_agrupada(texto, n_noticias):
    """Extrae [(titular, resumen)] por noticia de una respuesta con etiquetas numeradas."""
    matches = list(_LABEL_RE.finditer(texto))
    pares = {}
    contador = {}
    for i, m in enumerate(matches):
        tipo = m.group(1).upper()
        num = m.group(2)
        fin = matches[i + 1].start() if i + 1 < len(matches) else len(texto)
        valor = limpiar_bloque(texto[m.end():fin])
        if not num:
            contador[tipo] = contador.get(tipo, 0) + 1
            num = contador[tipo]
        pares[(int(num), tipo)] = valor
    return [(pares.get((k, 'TITULAR'), ''), pares.get((k, 'RESUMEN'), ''))
            for k in range(1, n_noticias + 1)]


def orden_categoria(items):
    """Orden agrupado: las dos noticias en una sola llamada, con salida numerada."""
    orden = (
        "Traduce al espanol los titulares y los resumenes de estas dos noticias. Para cada una, "
        "escribe primero el titular traducido y despues el resumen traducido en una o dos frases. "
        "Devuelve EXACTAMENTE estas cuatro lineas, sin nada mas:\n"
        "TITULAR 1: (titular de la noticia 1 en espanol)\n"
        "RESUMEN 1: (resumen de la noticia 1 en espanol)\n"
        "TITULAR 2: (titular de la noticia 2 en espanol)\n"
        "RESUMEN 2: (resumen de la noticia 2 en espanol)\n\n"
    )
    for i, it in enumerate(items, 1):
        titulo = limpiar_fuente((it.get('title') or '').strip())
        desc = limpiar_fuente(it.get('description') or '')[:1200]
        orden += (f"NOTICIA {i}:\nTitular original: {titulo}\nTexto original: {desc}\n\n")
    return orden


def traducir_categoria_agrupada(items):
    """UNA llamada para las dos noticias de la categoria. Devuelve (resultados, ok)."""
    fuentes = [(limpiar_fuente((it.get('title') or '').strip()),
                limpiar_fuente(it.get('description') or '')[:1200]) for it in items]
    for intento in range(1, REINTENTOS + 1):
        CONTADORES['por_campo']['bloque'] += 1
        if intento > 1:
            CONTADORES['reintentos'] += 1
        try:
            respuesta = completar_plano(orden_categoria(items), temperature=0.2, max_tokens=600)
        except LLMError as e:
            registrar_portero('error_llm')
            continue
        CONTADORES['llamadas'] += 1
        resultados = parsear_agrupada(respuesta, len(items))
        ok = True
        for k, (t, s) in enumerate(resultados):
            tit_f, desc_f = fuentes[k]
            if revisar('titular', t, tit_f):
                ok = False
            if revisar('resumen', s, desc_f):
                ok = False
        if ok:
            return resultados, True
        registrar_portero('agrupada_formato')
    return [], False


# ==================== ESTRATEGIA 3: DOS CAMPOS POR LLAMADA ====================
# UNA llamada por noticia que devuelve titular y resumen con etiquetas fijas. Medido el 01.12.2026:
# el modelo de 2B tampoco lo sostiene (copia el titular original sin traducir), pero se implementa
# como segunda opcion del usuario antes de caer al bloque.

def parsear_dos_campos(texto):
    """Extrae (titular, resumen) de una respuesta con etiquetas TITULAR:/RESUMEN:."""
    m_t = re.search(r'(?i)TITULAR\s*[:.)]\s*(.+?)(?=(?i)\bRESUMEN\s*[:.)]|$)', texto, re.S)
    m_s = re.search(r'(?i)RESUMEN\s*[:.)]\s*(.+)$', texto, re.S)
    titulo = limpiar_bloque(m_t.group(1)) if m_t else limpiar_bloque(texto.splitlines()[0] if texto else '')
    resumen = limpiar_bloque(m_s.group(1)) if m_s else ''
    return titulo, resumen


def orden_dos_campos(titulo, descripcion):
    return (
        "Traduce al espanol esta noticia. Devuelve el titular traducido en una linea y el resumen "
        "traducido en una o dos frases. Devuelve exactamente dos lineas, cada una empezando por su "
        "etiqueta (TITULAR: o RESUMEN:). No copies el ingles, traducelo.\n\n"
        f"Titular original: {titulo}\nResumen original: {descripcion}\nTITULAR:"
    )


def traducir_dos_campos_noticia(titulo_orig, desc_orig):
    """UNA llamada que devuelve titular+resumen etiquetados. Devuelve ((titulo, resumen), ok)."""
    for intento in range(1, REINTENTOS + 1):
        CONTADORES['por_campo']['bloque'] += 1
        if intento > 1:
            CONTADORES['reintentos'] += 1
        try:
            respuesta = completar_plano(orden_dos_campos(titulo_orig, desc_orig),
                                        temperature=0.3, max_tokens=300)
        except LLMError as e:
            registrar_portero('error_llm')
            continue
        CONTADORES['llamadas'] += 1
        titulo, resumen = parsear_dos_campos(respuesta)
        fallos = revisar('titular', titulo, titulo_orig) + revisar('resumen', resumen, desc_orig)
        if not fallos:
            return (titulo, resumen), True
        for f in fallos:
            registrar_portero(f)
    return ('', ''), False


# ==================== CALIBRACION DE ESTRATEGIA ====================
# Prueba la agrupada y la de dos campos en la PRIMERA categoria/noticia; si ninguna la sostiene,
# usa el bloque. Asi la escalada pedida esta de verdad en el flujo, y el informe dice cual gano.

def calibrar_estrategia(items_calibracion):
    n0 = len(CONTADORES_LLAMADAS_BASE())
    print("   Calibrando estrategia (agrupada -> dos_campos -> bloque)...")
    _, ok_agrupada = traducir_categoria_agrupada(items_calibracion)
    CONTADORES['calibracion']['agrupada'] = ok_agrupada
    if ok_agrupada:
        CONTADORES['llamadas_calibracion'] += CONTADORES['llamadas'] - n0
        return 'agrupada'
    it = items_calibracion[0]
    _, ok_dos = traducir_dos_campos_noticia(
        limpiar_fuente((it.get('title') or '').strip()),
        limpiar_fuente(it.get('description') or '')[:1200])
    CONTADORES['calibracion']['dos_campos'] = ok_dos
    if ok_dos:
        CONTADORES['llamadas_calibracion'] += CONTADORES['llamadas'] - n0
        return 'dos_campos'
    CONTADORES['calibracion']['bloque'] = True
    CONTADORES['llamadas_calibracion'] += CONTADORES['llamadas'] - n0
    return 'bloque'


def CONTADORES_LLAMADAS_BASE():
    return ()


# ==================== TRADUCIR UNA NOTICIA ====================

def traducir_noticia(item, estrategia):
    """Traduce UNA noticia segun la estrategia elegida. Devuelve (resultado, ok)."""
    titulo_orig = limpiar_fuente((item.get('title') or '').strip())
    desc_orig = limpiar_fuente(item.get('description') or '')[:1200]
    url = item.get('url', '')

    titulo_es = resumen_es = ''

    if estrategia == 'dos_campos':
        (titulo_es, resumen_es), ok = traducir_dos_campos_noticia(titulo_orig, desc_orig)
    else:
        bloque, ok = traducir_bloque(titulo_orig, desc_orig)
        if ok:
            titulo_es, resumen_es = separar_titular_resumen(bloque)

    if not ok or not titulo_es:
        # Respaldo honesto: llamadas de un solo campo (la vieja manera, fiable pero lenta).
        print("      respaldo: titular y resumen por separado (una llamada por campo)")
        CONTADORES['residuos']['bloque'] += 1
        t2, ok_t = traducir_campo('titular', titulo_orig)
        s2, ok_s = traducir_campo('resumen', desc_orig or titulo_orig)
        titulo_es = t2 if ok_t else titulo_es
        resumen_es = s2 if ok_s else resumen_es
        if not titulo_es:
            titulo_es = titulo_orig
            CONTADORES['residuos']['titular'] += 1

    # La limpieza del guion (parentesis, posesivos, duplicados, listas) se aplica al montar el
    # guion, no aqui: aqui solo se guardan la traduccion y sus dos mitades.
    return {'url': url, 'title_es': titulo_es, 'summary_es': resumen_es}, bool(ok)


# ==================== MONTAJE DEL GUION (codigo, no modelo) ====================

def numero_en_palabras(valor, apocope=False):
    try:
        n = int(round(float(str(valor).replace(',', '.').replace('°C', '').strip())))
    except (TypeError, ValueError):
        return str(valor)
    if n < 0:
        return 'menos ' + numero_en_palabras(abs(n), apocope)
    if apocope and n == 1:
        return 'un'
    if apocope and n == 21:
        return 'veintiún'
    if n < 30:
        return UNIDADES_ES[n]
    if n < 100:
        d, u = (n // 10) * 10, n % 10
        return DECENAS[d] if u == 0 else f'{DECENAS[d]} y {UNIDADES_ES[u]}'
    return str(n)


def _minuscula_inicial(frase, fuente=''):
    if not frase:
        return frase
    primera = frase.split(' ')[0].strip(',;:')
    if primera.lower() in INICIOS_MINUSCULA:
        return frase[0].lower() + frase[1:]
    return frase


def fecha_en_espanol(date_str):
    dias = {'Monday': 'Lunes', 'Tuesday': 'Martes', 'Wednesday': 'Miércoles', 'Thursday': 'Jueves',
            'Friday': 'Viernes', 'Saturday': 'Sábado', 'Sunday': 'Domingo'}
    meses = {'January': 'enero', 'February': 'febrero', 'March': 'marzo', 'April': 'abril',
             'May': 'mayo', 'June': 'junio', 'July': 'julio', 'August': 'agosto',
             'September': 'septiembre', 'October': 'octubre', 'November': 'noviembre',
             'December': 'diciembre'}
    obj = datetime.strptime(date_str, '%Y%m%d')
    return (f"{dias.get(obj.strftime('%A'), obj.strftime('%A'))}, {obj.day} de "
            f"{meses.get(obj.strftime('%B'), obj.strftime('%B'))} de {obj.year}")


def _texto_guion_noticia(it):
    """Parrafo locutable de una noticia: el titular en espanol DELANTE, y despues el resumen.

    Asi cada noticia se cuenta entera y con contexto: quien escucha sabe de que se habla desde la
    primera palabra (defecto de la v1: el guion saltaba directo al resumen). Todo se cose en
    codigo; no hay ninguna llamada al modelo para esto.
    """
    titulo = (it.get('title_es') or '').strip()
    resumen = (it.get('summary_es') or '').strip()
    if titulo and resumen and _plegar(titulo) != _plegar(resumen):
        return limpiar_guion(f"{titulo} {resumen}")
    return limpiar_guion(titulo or resumen)


def montar_guion(categorias, date_es, weather):
    """Monta el guion de audio en codigo, para que no dependa del modelo."""
    temps = {k: numero_en_palabras(weather.get(k), apocope=True)
             for k in ('temp', 'temp_max', 'temp_min')}

    def con_grados(valor, articulo=''):
        if valor == 'un':
            return 'un grado'
        return f"{articulo} {valor} grados".strip()

    fecha_media = date_es[0].lower() + date_es[1:] if date_es else date_es
    partes = [
        f"Buenos días. Es {fecha_media}. En Jülich tenemos {con_grados(temps['temp'])} "
        f"y {weather.get('condition', '')}. La máxima alcanzará {con_grados(temps['temp_max'], 'los')} "
        f"y la mínima bajará hasta {con_grados(temps['temp_min'], 'los')}.",
        "Estas son las principales noticias en el mundo a día de hoy.",
    ]

    orden = [c for c in ORDEN_CATEGORIAS if c in categorias] + \
            [c for c in categorias if c not in ORDEN_CATEGORIAS]
    enlaces_usados = 0  # cursor de conectores: se recorre en orden, sin repetir el anterior
    for categoria in orden:
        items = categorias[categoria]
        frases = [it for it in items if _texto_guion_noticia(it)]
        if not frases:
            continue
        entradilla = GUION_ENTRADILLAS.get(categoria, f"En {categoria.lower()}, ")
        for i, it in enumerate(frases):
            frase = _texto_guion_noticia(it).strip().rstrip('.')
            fuente = f"{it.get('title_es', '')} {it.get('summary_es', '')}"
            if i == 0:
                prefijo = entradilla
            else:
                prefijo = GUION_TRANSICIONES[enlaces_usados % len(GUION_TRANSICIONES)]
                enlaces_usados += 1
            partes.append(prefijo + _minuscula_inicial(frase, fuente) + '.')

    partes.append("Estas han sido las principales noticias del día de hoy. Que pases un buen día y "
                  "que disfrutes mucho de tu familia.")
    return ' '.join(partes)


# ==================== MAIN ====================

def _escribir_salidas(date_str, salida, script_txt: str, informe_extra: dict):
    out_path = BASE_DIR / 'data' / 'translated' / f"{date_str}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(salida, indent=2, ensure_ascii=False), encoding='utf-8')

    script_path = BASE_DIR / 'output' / 'audio' / f"script_{date_str}.txt"
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(script_txt, encoding='utf-8')

    informe = {
        'date': date_str,
        'hora': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'modelo': 'salamandra-2b (llama-server 127.0.0.1:8092)',
        'diseño': 'traduccion agrupada + guion montado en codigo (sin llamada de voz)',
        'contadores': CONTADORES,
        'salida': str(out_path),
        'salida_guion': str(script_path),
    }
    informe.update(informe_extra)
    log_path = BASE_DIR / 'data' / 'logs' / f"translate_local_{date_str}.json"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(json.dumps(informe, indent=2, ensure_ascii=False), encoding='utf-8')
    return out_path, script_path, log_path


def regenerar_guion(date_str):
    """Rehace SOLO el guion desde el JSON ya traducido. Ahora es puro codigo: CERO llamadas.

    Antes, este modo hacia una llamada 'voz' por noticia; con el diseno nuevo el guion se cose
    con el titular y el resumen ya traducidos, asi que no toca el modelo.
    """
    trad_path = BASE_DIR / 'data' / 'translated' / f"{date_str}.json"
    if not trad_path.exists():
        print(f"   ERROR: no existe {trad_path}. Ejecuta antes el paso 2 completo.")
        return 1
    datos = json.loads(trad_path.read_text(encoding='utf-8'))
    datos['audio_script'] = montar_guion(datos['categories'], datos['date_es'],
                                         datos.get('weather') or {})
    out_path, script_path, log_path = _escribir_salidas(
        date_str, datos, datos['audio_script'],
        {'modo': 'solo-guion (montaje en codigo; CERO llamadas al modelo; sin TTS)'})
    print(f"   Guion regenerado (sin modelo): {script_path}")
    print(f"   Informe: {log_path}")
    return 0


def main():
    parser = argparse.ArgumentParser(description='Paso 2 (local): traducir con modelo pequeno')
    parser.add_argument('--date', type=str, default=datetime.now().strftime('%Y%m%d'),
                        help='Fecha a procesar (YYYYMMDD). Default: hoy')
    parser.add_argument('--limite', type=int, default=MAX_NEWS_POR_CATEGORIA,
                        help='Noticias por categoria (default 2)')
    parser.add_argument('--estrategia', choices=['auto', 'agrupada', 'dos_campos', 'bloque'],
                        default='auto',
                        help='auto (por defecto): prueba agrupada, luego dos_campos, cae a bloque.')
    parser.add_argument('--solo-guion', action='store_true',
                        help='Rehace SOLO el guion desde el JSON traducido (puro codigo, sin modelo).')
    args = parser.parse_args()
    date_str = args.date

    print("=" * 70)
    print("news-local - Paso 2: Traducir (modelo local pequeno) - v2 menos llamadas")
    print(f"   Fecha: {date_str}   Hora: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 70)

    raw_path = BASE_DIR / 'data' / 'raw' / f"{date_str}.json"
    if not raw_path.exists():
        print(f"   ERROR: no existe {raw_path}. Ejecuta antes 01_fetch_news.py")
        return 1
    raw = json.loads(raw_path.read_text(encoding='utf-8'))

    if args.solo_guion:
        return regenerar_guion(date_str)

    if not servidor_vivo():
        print("   ERROR: llama-server no responde en 127.0.0.1:8092.")
        print("   Arrancalo con: scripts/lanzar_servidor.sh")
        return 1

    date_es = fecha_en_espanol(date_str)
    weather = raw.get('weather') or {'temp': 'N/A', 'condition': 'desconocido',
                                     'temp_max': 'N/A', 'temp_min': 'N/A'}

    # Noticias elegidas (2 por categoria), en el orden del JSON crudo.
    elegidas_por_cat = {}
    for cat, items in raw['categories'].items():
        recorte = items[:args.limite]
        if recorte:
            elegidas_por_cat[cat] = recorte

    estrategia = args.estrategia
    if estrategia == 'auto':
        print("\nEstrategia: AUTO")
        primera_cat = next(iter(elegidas_por_cat))
        estrategia = calibrar_estrategia(elegidas_por_cat[primera_cat])
    CONTADORES['estrategia_usada'] = estrategia
    print(f"   Estrategia a usar: {estrategia}")

    print(f"\nCargando datos crudos: {raw_path.name}")
    categorias = {}
    detalle = []
    for cat, elegidas in elegidas_por_cat.items():
        print(f"\n[{cat}] {len(elegidas)} noticia(s)")
        traducidas = []
        if estrategia == 'agrupada':
            resultados, ok_cat = traducir_categoria_agrupada(elegidas)
            for j, it in enumerate(elegidas):
                titulo_orig = limpiar_fuente((it.get('title') or '').strip())
                desc_orig = limpiar_fuente(it.get('description') or '')[:1200]
                if ok_cat and j < len(resultados):
                    t, s = resultados[j]
                else:
                    t, s, ok2 = _respaldo_un_campo(titulo_orig, desc_orig)
                CONTADORES['items_total'] += 1
                traducidas.append({'url': it.get('url', ''), 'title_es': t, 'summary_es': s})
                detalle.append({'categoria': cat, 'titulo_original': titulo_orig[:120],
                                'titular_ok': bool(t), 'resumen_ok': bool(s)})
            categorias[cat] = traducidas
            continue
        for it in elegidas:
            CONTADORES['items_total'] += 1
            print(f"   - {(it.get('title') or '')[:70]}")
            trad, ok = traducir_noticia(it, estrategia)
            if ok and trad['title_es'] and trad['summary_es']:
                CONTADORES['items_ok'] += 1
            else:
                CONTADORES['items_con_fallo'] += 1
            detalle.append({'categoria': cat,
                            'titulo_original': (it.get('title') or '')[:120],
                            'titular_ok': bool(trad['title_es']),
                            'resumen_ok': bool(trad['summary_es'])})
            traducidas.append(trad)
        categorias[cat] = traducidas

    ordenadas = {c: categorias[c] for c in ORDEN_CATEGORIAS if c in categorias}
    ordenadas.update({c: v for c, v in categorias.items() if c not in ORDEN_CATEGORIAS})

    audio_script = montar_guion(ordenadas, date_es, weather)
    salida = {
        'date': date_str,
        'date_es': date_es,
        'weather': weather,
        'categories': ordenadas,
        'audio_script': audio_script,
    }

    out_path, script_path, log_path = _escribir_salidas(
        date_str, salida, audio_script, {'detalle_por_noticia': detalle})

    print("\n" + "=" * 70)
    print("RESUMEN DE LLAMADAS, PORTEROS Y REINTENTOS")
    print(f"   Estrategia usada: {estrategia}   (calibracion: {CONTADORES['calibracion']})")
    print(f"   Noticias procesadas: {CONTADORES['items_total']}")
    print(f"   Noticias con titular y resumen limpios: {CONTADORES['items_ok']}")
    print(f"   Noticias con algun campo de respaldo: {CONTADORES['items_con_fallo']}")
    print(f"   LLAMADAS AL MODELO (traduccion): {CONTADORES['llamadas']}")
    print(f"   LLAMADAS AL MODELO (calibracion): {CONTADORES['llamadas_calibracion']}")
    print(f"   LLAMADAS AL MODELO (total): {CONTADORES['llamadas'] }")
    print(f"   Reintentos incluidos: {CONTADORES['reintentos']}")
    print(f"   Porteros que hicieron repetir: {CONTADORES['porteros'] or 'ninguno'}")
    print(f"   Campos sin resolver: {CONTADORES['residuos']}")
    print(f"   Guion ({len(audio_script.split())} palabras): {script_path}")
    print(f"   Traduccion: {out_path}")
    print(f"   Informe: {log_path}")
    print("=" * 70)
    return 0


def _respaldo_un_campo(titulo_orig, desc_orig):
    """Respaldo: titular y resumen por separado. Devuelve (titulo, resumen, ok)."""
    CONTADORES['residuos']['bloque'] += 1
    t, ok_t = traducir_campo('titular', titulo_orig)
    s, ok_s = traducir_campo('resumen', desc_orig or titulo_orig)
    if not t:
        t = titulo_orig
        CONTADORES['residuos']['titular'] += 1
    return t, s, bool(ok_t and ok_s)


if __name__ == '__main__':
    sys.exit(main())
