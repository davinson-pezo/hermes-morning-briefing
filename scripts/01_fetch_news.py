#!/usr/bin/env python3
# ---------------------------------------------------------------------------
# PROCEDENCIA: copiado de ~/Hermes_docs/news/scripts/01_fetch_news.py
#   Reutilizado TAL CUAL (recogida RSS + clima open-meteo). Este paso NO usa el
#   modelo, por eso se copia sin cambios de logica. Solo se han ajustado BASE_DIR
#   (ahora apunta a news-local) y se han quitado los emojis de los mensajes.
#   El proyecto antiguo no se modifica.
# ---------------------------------------------------------------------------
#!/usr/bin/env python3
"""
Paso 1: Obtener noticias RSS + clima.

Entrada: --date YYYYMMDD (o fecha actual por defecto)
Salida: data/raw/YYYYMMDD.json

Ejecutar:
  python3 scripts/01_fetch_news.py --date 20260528
  python3 scripts/01_fetch_news.py  # usa fecha actual
"""

import os
import sys
import json
import re
import time
import argparse
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

# ==================== CONFIGURACIÓN ====================

BASE_DIR = Path(__file__).parent.parent

# Frescura máxima de items (en días). Si un item tiene pubDate más viejo,
# se descarta para que el briefing NO publique noticias añejas cuando
# un feed quede congelado. Default 7d.
MAX_ITEM_AGE_DAYS = 2

# Feeds RSS por categoría (desde config.yaml)
# Estructura: {'category': {'feeds': [...], 'sentiment': 'mixed' | 'positive' | 'negative'}}
RSS_FEEDS = {
    'INTERNACIONALES': {
        'feeds': [
            'https://feeds.bbci.co.uk/news/world/rss.xml',
            'https://rss.nytimes.com/services/xml/rss/nyt/World.xml',
        ],
        'sentiment': 'mixed',  # Balance 50/50
    },
    'ALEMANIA': {
        # Sustituidos 2026-06-30 (2º intento): tras verificar, Deutschlandfunk Nachrichten
        # cubre política internacional desde Alemania, no política interna alemana.
        # Cambio a fuentes dedicadas a política/economía/sociedad de Alemania:
        # - ZDF Politik: política alemana pura (CDU, SPD, Grüne, Bundestag, etc.), 20 items, sin fútbol
        # - n-tv: generalista alemán (economía, política, justicia, crimen) — fútbol filtrado por EXCLUDE_KEYWORDS
        'feeds': [
            'https://www.zdf.de/rss/zdf/politik',
            'https://www.n-tv.de/rss',
        ],
        'sentiment': 'mixed',
    },
    'CIENCIA': {
        'feeds': [
            # Phys.org - noticias generales de ciencia (fresco, 30 items/día)
            'https://phys.org/rss-feed/',
            # arXiv q-bio - preprints biología/molecular
            'https://export.arxiv.org/rss/q-bio',
            # ScienceDaily health/medicine (verificado OK 2026-06-15)
            'https://www.sciencedaily.com/rss/health_medicine.xml',
        ],
        'sentiment': 'positive',  # La ciencia suele ser positiva (descubrimientos, avances)
    },
    'BIOTECNOLOGÍA': {
        # Feeds dedicados biotech + arXiv sub-categorías biológicas
        # (los 3 son OK, verificado 2026-06-15 con 00_validate_feeds.py)
        'feeds': [
            'https://export.arxiv.org/rss/q-bio.QM',  # Quantitative Biology - molecular
            'https://export.arxiv.org/rss/q-bio.NC',  # Quantitative Biology - neurons/cognition
            'https://www.sciencedaily.com/rss/health_medicine.xml',
        ],
        'sentiment': 'positive',
        'filter_keywords': [  # al menos 1 debe matchear (case-insensitive)
            'biotecnología', 'biotechnology', 'genoma', 'genome', 'genomic',
            'crispr', 'células madre', 'stem cell', 'stem-cell',
            'proteína', 'protein', 'proteomic', 'proteómica',
            'arn', 'adn', 'rna', 'dna', 'mrna', 'sirna',
            'microbioma', 'microbiome', 'fármaco', 'farmaco', 'pharmaceutical',
            'vacuna', 'vaccine', 'anticuerpo', 'antibody', 'monoclonal',
            'biología molecular', 'molecular biology', 'biomolecular',
            'terapia génica', 'gene therapy', 'genetic',
            'biología sintética', 'synthetic biology',
            'cultivo celular', 'cell culture', 'cell biology',
            'bioproces', 'bioreactor', 'biomarker', 'biomarcador',
            'cell', 'cellular', 'tissue', 'tejido',
            'organoid', 'órgano', 'organ',
            'enzyme', 'enzima', 'metabol', 'fermentat',
        ],
    },
    'TECNOLOGÍA': {
        'feeds': [
            'https://es.gizmodo.com/rss',
            'https://www.theverge.com/rss/index.xml',
        ],
        'sentiment': 'mixed',
    },
    'IA / MACHINE LEARNING': {
        'feeds': [
            'https://arxiv.org/rss/cs.AI',
            'https://huggingface.co/blog/feed.xml',
        ],
        'sentiment': 'positive',  # Avances técnicos, no noticias negativas
    },
    'DESARROLLO': {
        'feeds': [
            'https://github.blog/feed/',
            'https://stackoverflow.blog/feed/',
        ],
        'sentiment': 'positive',  # Herramientas, tutoriales, lanzamientos
    },
    'POLONIA / SEGURIDAD': {
        # Seguimiento de la tensión Rusia-Polonia-OTAN (añadido 2026-10-03 a petición de Davin).
        # Feeds verificados ese día: defence24 50 items, tvn24 21, rp.pl 20, notesfrompoland 12.
        # Preferencia 'negative' porque el objetivo es detectar escaladas (violaciones de
        # espacio aéreo, sabotaje, alertas), no buenas noticias. Si ninguna noticia coincide
        # con las palabras clave, el script cae a los items frescos sin filtrar (no deja la
        # sección vacía).
        'feeds': [
            'https://defence24.pl/feed',          # defensa polaca, especializado
            'https://tvn24.pl/najnowsze.xml',     # última hora en Polonia
            'https://www.rp.pl/rss_main',         # Rzeczpospolita, política y seguridad
            'https://notesfrompoland.com/feed/',  # Polonia en inglés
        ],
        'sentiment': 'negative',
        'filter_keywords': [  # al menos 1 debe matchear (case-insensitive)
            # polaco
            'wojn', 'wojsk', 'obron', 'bezpieczeństw', 'granic', 'rakiet', 'dron',
            'rosyjsk', 'rosj', 'putin', 'kaliningrad', 'nato', 'otan', 'armi',
            'manewr', 'alarm', 'sabota', 'dywersj', 'migrac',
            # inglés
            'war', 'military', 'defence', 'defense', 'security', 'border', 'missile',
            'drone', 'russia', 'russian', 'airspace', 'troops', 'sabotage', 'nuclear',
        ],
    },
}

# ==================== BALANCE 50/50 ====================

# Fuentes EXCLUSIVAS de noticias positivas (Good News)
# Verificado OK 2026-06-15:
#   - goodnewsnetwork.org  → 50 items/día, fresco
#   - positive.news        → 10 items, 2d
# Eliminado: solutionsjournalism.org/feed/ (404 desde 2026-06-15)
POSITIVE_NEWS_SOURCES = [
    # Good News Network - noticias positivas verificadas
    'https://www.goodnewsnetwork.org/feed/',
    # Positive News - periodismo constructivo
    'https://www.positive.news/feed/',
]

# Palabras clave para excluir (ruido, no noticias relevantes)
EXCLUDE_KEYWORDS = [
    'celebrity', 'sport', 'fußball', 'bundesliga',
    'mord', 'unfall', 'wetter', 'lotto',
    # Deportes/streaming en vivo (detectado en Gizmodo ES, 2026-06-15)
    'dónde ver', 'donde ver', 'en directo', 'en vivo',
    'premier league', 'la liga', 'champions league',
    # Entretenimiento puro
    'reality show', 'reality', 'telenovela',
]

# Palabras clave para filtrar noticias ALEMANIA (deben mencionar al menos una)
# Esto evita que noticias internacionales se cuelen en esta categoría
ALEMANIA_INCLUDE_KEYWORDS = [
    # Países y gentilicios
    'alemania', 'alemán', 'alemana', 'alemanes', 'germany', 'german',
    # Ciudades principales
    'berlín', 'berlin', 'múnich', 'munich', 'hamburgo', 'hamburg',
    'fráncfort', 'frankfurt', 'colonia', 'cologne', 'stuttgart',
    'düsseldorf', 'dortmund', 'essen', 'leipzig', 'dresden',
    'bonn', 'nuremberg', 'nürnberg',
    # Instituciones y políticos
    'bundestag', 'bundesrat', 'canciller', 'chancellor', 'merkel',
    'scholz', 'merz', 'baerbock', 'habek', 'lauterbach', 'spahn',
    'cdu', 'spd', 'grüne', 'fdp', 'afd', 'die linke',
    # Temas específicos
    'energiewende', 'autobahn', 'volkswagen', 'bmw', 'mercedes',
    'siemens', 'deutsche bank', 'lufthansa',
]

# Palabras clave para detectar noticias POSITIVAS
POSITIVE_KEYWORDS = [
    # Logros y avances
    'descubre', 'descubren', 'descubrimiento', 'breakthrough', 'advance', 'advances',
    'innovación', 'innovation', 'innovative', 'nuevo método', 'new method',
    'mejora', 'improves', 'improvement', 'optimiza', 'optimizes',
    # Éxitos y soluciones
    'éxito', 'success', 'successful', 'logra', 'achieves', 'achievement',
    'solución', 'solution', 'resuelve', 'solves', 'resolve',
    'cura', 'cure', 'treatment', 'therapy', 'vacuna', 'vaccine',
    # Impacto positivo
    'beneficio', 'benefit', 'beneficial', 'ayuda', 'helps', 'helpful',
    'protege', 'protects', 'conserva', 'conserves', 'sostenible', 'sustainable',
    'reduce', 'reduces', 'disminuye', 'decreases', 'eficiente', 'efficient',
    # Colaboración y progreso
    'colaboración', 'collaboration', 'partnership', 'alianza', 'alliance',
    'inversión', 'investment', 'funding', 'financia', 'funds',
    'lanza', 'launches', 'lanzamiento', 'launch', 'inaugura', 'inaugurates',
    # Emociones positivas
    'esperanza', 'hope', 'hopeful', 'optimista', 'optimistic', 'inspirador', 'inspiring',
    'récord', 'record', 'histórico', 'historic', 'sin precedentes', 'unprecedented',
]

# Palabras clave para detectar noticias NEGATIVAS
NEGATIVE_KEYWORDS = [
    # Conflictos y violencia
    'guerra', 'war', 'conflicto', 'conflict', 'violencia', 'violence',
    'ataque', 'attack', 'bombardeo', 'bombing', 'tiroteo', 'shooting',
    'muerte', 'death', 'muerto', 'dead', 'víctima', 'victim', 'fatal',
    'asesinato', 'murder', 'homicidio', 'homicide', 'crimen', 'crime',
    # Desastres y accidentes
    'desastre', 'disaster', 'terremoto', 'earthquake', 'huracán', 'hurricane',
    'inundación', 'flood', 'incendio', 'fire', 'accidente', 'accident',
    'choque', 'crash', 'colisión', 'collision', 'derrumbe', 'collapse',
    # Crisis y problemas
    'crisis', 'crac', 'colapso', 'collapse', 'quiebra', 'bankruptcy',
    'escasez', 'shortage', 'hambruna', 'famine', 'pobreza', 'poverty',
    'corrupción', 'corruption', 'fraude', 'fraud', 'escándalo', 'scandal',
    # Enfermedades y salud negativa
    'epidemia', 'epidemic', 'pandemia', 'pandemic', 'brote', 'outbreak',
    'cáncer', 'cancer', 'tumor', 'enfermedad', 'disease', 'virus',
    # Política negativa
    'demanda', 'lawsuit', 'demanda judicial', 'sanción', 'sanction',
    'prohibición', 'ban', 'prohibe', 'bans', 'condena', 'condemns', 'condena', 'conviction',
    'renuncia', 'resignation', 'dimisión', 'resigns', 'despido', 'fired',
]

# ==================== CLIMA: TRADUCCIÓN ====================

# wttr.in devuelve la descripción del tiempo EN INGLÉS (vocabulario de World Weather Online).
# Sin traducir, el briefing publicaba cosas como «Clima: 8.0°C - overcast» (visto el 15.10.2026).
# Las reglas van por orden y la primera que coincide manda (las más específicas primero).
CONDICION_ES = [
    ('thunder', 'tormenta'),
    ('blizzard', 'ventisca'),
    ('heavy snow', 'nevada fuerte'),
    ('light snow', 'nevada débil'),
    ('snow', 'nieve'),
    ('freezing rain', 'lluvia helada'),
    ('sleet', 'aguanieve'),
    ('heavy rain', 'lluvia fuerte'),
    ('moderate rain', 'lluvia moderada'),
    ('light rain', 'lluvia débil'),
    ('patchy rain', 'lluvia intermitente'),
    ('rain shower', 'chubascos'),
    ('rain', 'lluvia'),
    ('drizzle', 'llovizna'),
    ('mist', 'neblina'),
    ('fog', 'niebla'),
    ('overcast', 'cielo cubierto'),
    ('partly cloudy', 'intervalos nubosos'),
    ('cloudy', 'nublado'),
    ('patchy', 'parcialmente nuboso'),
    ('sunny', 'soleado'),
    ('clear', 'despejado'),
    ('clean', 'despejado'),  # wttr.in lo usa para cielo limpio
]

# Códigos WMO que usa Open-Meteo (weathercode) -> español. Determinista, nunca en inglés.
WMO_ES = {
    0: 'despejado', 1: 'mayormente despejado', 2: 'parcialmente nuboso', 3: 'cielo cubierto',
    45: 'niebla', 48: 'niebla helada',
    51: 'llovizna débil', 53: 'llovizna moderada', 55: 'llovizna intensa',
    56: 'llovizna helada', 57: 'llovizna helada intensa',
    61: 'lluvia débil', 63: 'lluvia moderada', 65: 'lluvia fuerte',
    66: 'lluvia helada', 67: 'lluvia helada intensa',
    71: 'nevada débil', 73: 'nevada moderada', 75: 'nevada fuerte', 77: 'granos de nieve',
    80: 'chubascos débiles', 81: 'chubascos moderados', 82: 'chubascos fuertes',
    85: 'chubascos de nieve', 86: 'chubascos de nieve fuertes',
    95: 'tormenta', 96: 'tormenta con granizo', 99: 'tormenta fuerte con granizo',
}


def traducir_condicion(descripcion):
    """Traduce al español la descripción del tiempo de wttr.in.

    Si no reconoce el texto, devuelve un término genérico EN ESPAÑOL en lugar de dejar
    pasar el inglés: es preferible «condiciones variables» a «overcast» en el briefing.
    """
    if not descripcion:
        return 'sin datos'
    d = str(descripcion).lower()
    for ingles, espanol in CONDICION_ES:
        if ingles in d:
            return espanol
    return 'condiciones variables'


# ==================== FUNCIONES ====================

def get_weather():
    """Obtiene clima actual de Jülich intentando varias fuentes (fallback).
    
    Fuentes:
    1. wttr.in (JSON)
    2. Open-Meteo (API gratuita, sin key)
    
    Si todas fallan, devuelve None.
    """
    # Coordenadas aprox Jülich: Lat 50.99, Lon 6.41
    sources = [
        {
            'name': 'wttr.in',
            'url': 'https://wttr.in/Juelich?format=j1',
            'parser': lambda data: {
                'temp': float(data['current_condition'][0]['temp_C']),
                'temp_max': float(data['weather'][0]['maxtempC']),
                'temp_min': float(data['weather'][0]['mintempC']),
                'condition': traducir_condicion(data['current_condition'][0]['weatherDesc'][0]['value']),
            }
        },
        {
            'name': 'Open-Meteo',
            'url': 'https://api.open-meteo.com/v1/forecast?latitude=50.99&longitude=6.41&current_weather=true&daily=temperature_2m_max,temperature_2m_min&timezone=auto',
            'parser': lambda data: {
                'temp': float(data['current_weather']['temperature']),
                'temp_max': float(data['daily']['temperature_2m_max'][0]),
                'temp_min': float(data['daily']['temperature_2m_min'][0]),
                'condition': WMO_ES.get(int(data['current_weather'].get('weathercode', -1)),
                                        'condiciones variables'),
            }
        }
    ]
    
    for source in sources:
        try:
            result = subprocess.run(
                ['curl', '-s', '-L', '-A', 'HermesBriefing/1.0', source['url']],
                capture_output=True, text=True, timeout=15
            )
            if result.returncode == 0:
                data = json.loads(result.stdout)
                return source['parser'](data)
        except Exception as e:
            print(f"  Fuente {source['name']} falló: {e}")
            
    return None
def fetch_rss_feed(url):
    """Descarga y parsea un feed RSS."""
    try:
        result = subprocess.run(
            [
                'curl', '-s', '-L',
                '-A', 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
                '--connect-timeout', '10',
                '--max-time', '15',
                url
            ],
            capture_output=True, text=True, timeout=20
        )
        
        if result.returncode != 0:
            return None
        
        return result.stdout
    
    except Exception as e:
        print(f"  Error fetching {url}: {e}")
        return None

def parse_rss(xml_content, limit=10):
    """Extrae items de un feed RSS."""
    items = []
    
    try:
        root = ET.fromstring(xml_content.strip())
        
        # Encontrar el channel (puede estar en root o anidado)
        channel = root.find('channel')
        if channel is None:
            channel = root
        
        for item in channel.findall('item')[:limit]:
            title_elem = item.find('title')
            link_elem = item.find('link')
            desc_elem = item.find('description')
            # Intentar varios tags de fecha (RSS 2.0, Dublin Core, Atom)
            pub_date = None
            for date_tag in ('pubDate', 'dc:date', 'date',
                             '{http://purl.org/dc/elements/1.1/}date'):
                el = item.find(date_tag)
                if el is not None and el.text:
                    pub_date = el.text.strip()
                    break

            if title_elem is not None and link_elem is not None:
                title = (title_elem.text or '').strip()
                link = (link_elem.text or '').strip()
                description = (desc_elem.text or '') if desc_elem is not None else ''

                # Limpiar HTML del description
                description = clean_html(description)

                items.append({
                    'title': title,
                    'description': description[:500],  # Truncar a 500 chars
                    'url': link,
                    'pub_date': pub_date,  # None si no hay fecha
                })
    
    except ET.ParseError as e:
        print(f"  Error parseando XML: {e}")
    except Exception as e:
        print(f"  Error procesando RSS: {e}")
    
    return items

def clean_html(text):
    """Limpia tags HTML básicos de un texto."""
    if not text:
        return ''
    
    # Reemplazar tags comunes
    replacements = [
        ('<p>', ''), ('</p>', '\n'),
        ('<br>', '\n'), ('<br/>', '\n'), ('<br />', '\n'),
        ('<strong>', ''), ('</strong>', ''),
        ('<b>', ''), ('</b>', ''),
        ('<em>', ''), ('</em>', ''),
        ('<i>', ''), ('</i>', ''),
        ('<a href="[^"]*">', ''), ('</a>', ''),
    ]
    
    import re
    for pattern, replacement in replacements:
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    
    # Eliminar tags restantes
    text = re.sub(r'<[^>]+>', '', text)
    
    # Decodir entidades HTML
    text = text.replace('&nbsp;', ' ')
    text = text.replace('&amp;', '&')
    text = text.replace('&lt;', '<')
    text = text.replace('&gt;', '>')
    text = text.replace('&quot;', '"')
    text = text.replace('&#39;', "'")
    
    # Limpiar espacios múltiples
    text = re.sub(r'\s+', ' ', text).strip()
    
    return text

def is_fresh(item, max_age_days=MAX_ITEM_AGE_DAYS):
    """
    Devuelve True si el item es más reciente que max_age_days días,
    o si no se puede parsear su fecha (asumimos fresco: no descartar
    un item por no tener pubDate — sólo descartamos si sabemos que es viejo).
    """
    pub = item.get('pub_date')
    if not pub:
        return True  # sin fecha -> asumir fresco, no penalizar
    try:
        # RFC 822 (pubDate típico)
        d = parsedate_to_datetime(pub)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        d = d.astimezone(timezone.utc)
    except Exception:
        try:
            # ISO 8601 fallback
            d = datetime.fromisoformat(pub.replace('Z', '+00:00'))
        except Exception:
            return True  # fecha no parseable -> asumir fresco
    age_days = (datetime.now(timezone.utc) - d).days
    return age_days <= max_age_days


def matches_keywords(item, keywords):
    """Devuelve True si item.title+description contiene al menos 1 keyword (case-insensitive)."""
    if not keywords:
        return True
    text = (item.get('title', '') + ' ' + item.get('description', '')).lower()
    return any(kw.lower() in text for kw in keywords)


def is_relevant(title, description, category):
    """Filtra noticias irrelevantes o spam."""
    text = (title + ' ' + description).lower()
    
    # Excluir por palabras clave
    for keyword in EXCLUDE_KEYWORDS:
        if keyword.lower() in text:
            return False
    
    # FILTRO ESPECIAL PARA ALEMANIA: debe mencionar algo específicamente alemán
    if category == 'ALEMANIA':
        if not any(kw.lower() in text for kw in ALEMANIA_INCLUDE_KEYWORDS):
            print(f"     Excluida (no es sobre Alemania): {title[:60]}...")
            return False
    
    # Excluir títulos muy cortos o muy largos
    if len(title) < 10 or len(title) > 200:
        return False
    
    return True

def classify_sentiment(title, description):
    """
    Clasifica una noticia como POSITIVA, NEGATIVA o NEUTRA.
    
    Retorna: 'positive', 'negative', o 'neutral'
    """
    text = (title + ' ' + description).lower()
    
    positive_score = 0
    negative_score = 0
    
    # Contar coincidencias con palabras positivas
    for keyword in POSITIVE_KEYWORDS:
        if keyword.lower() in text:
            positive_score += 1
    
    # Contar coincidencias con palabras negativas
    for keyword in NEGATIVE_KEYWORDS:
        if keyword.lower() in text:
            negative_score += 1
    
    # Clasificar
    if positive_score > 0 and negative_score == 0:
        return 'positive'
    elif negative_score > 0 and positive_score == 0:
        return 'negative'
    elif positive_score > negative_score:
        return 'positive'
    elif negative_score > positive_score:
        return 'negative'
    else:
        return 'neutral'


def fetch_all_news():
    """
    Obtiene noticias de todas las categorías con balance 50/50.
    
    Para categorías 'mixed': 50% positivas, 50% negativas
    Para categorías 'positive': prioriza positivas (80%+)
    Para categorías 'negative': prioriza negativas (noticias de última hora)
    """
    all_news = {}
    
    for category, config in RSS_FEEDS.items():
        feeds = config.get('feeds', [])
        sentiment_preference = config.get('sentiment', 'mixed')
        
        print(f"    {category} (balance: {sentiment_preference})...")
        
        all_items = []
        positive_items = []
        negative_items = []
        neutral_items = []
        
        for feed_url in feeds:
            xml_content = fetch_rss_feed(feed_url)

            if xml_content:
                items = parse_rss(xml_content, limit=15)  # Obtener más para filtrar

                # Filtro de frescura: descarta items más viejos que MAX_ITEM_AGE_DAYS
                fresh_items = [it for it in items if is_fresh(it)]
                stale_count = len(items) - len(fresh_items)
                if stale_count > 0:
                    print(f"      ⏰ {feed_url.split('/')[2]}: {stale_count}/{len(items)} items descartados (> {MAX_ITEM_AGE_DAYS}d)")

                # Rescate: los feeds de bajo volumen (p.ej. github.blog) pueden no traer
                # nada en 48 h. Sin esto, la sección quedaría vacía; con el tope antiguo
                # de 7 días para TODO, el briefing salía con posts de hace casi una semana
                # (visto el 21.10.2026: DESARROLLO con noticias de 5-7 días). Se cogen solo
                # los 2 más recientes dentro de la semana, no todo lo viejo.
                if not fresh_items:
                    rescate = [it for it in items if is_fresh(it, max_age_days=7)][:2]
                    if rescate:
                        print(f"       {feed_url.split('/')[2]}: nada <{MAX_ITEM_AGE_DAYS}d; rescate de los {len(rescate)} más recientes (≤7d)")
                        fresh_items = rescate
                        stale_count = 0

                # Filtro de keywords (sólo si la categoría las define)
                filter_kw = config.get('filter_keywords')
                if filter_kw:
                    kw_items = [it for it in fresh_items if matches_keywords(it, filter_kw)]
                    # Si ninguna matchea, fallback a los fresh sin filtrar (no dejar sección vacía)
                    items_after_kw = kw_items if kw_items else fresh_items
                    if not kw_items and fresh_items:
                        print(f"       {category}: 0/{len(fresh_items)} matchean keywords biotech, fallback")
                else:
                    items_after_kw = fresh_items

                # Clasificar cada noticia
                for item in items_after_kw:
                    if is_relevant(item['title'], item['description'], category):
                        sentiment = classify_sentiment(item['title'], item['description'])
                        item['sentiment'] = sentiment

                        if sentiment == 'positive':
                            positive_items.append(item)
                        elif sentiment == 'negative':
                            negative_items.append(item)
                        else:
                            neutral_items.append(item)
        
        # Aplicar balance según preferencia de la categoría
        if sentiment_preference == 'mixed':
            # Balance 50/50: mitad positivas, mitad negativas
            # Si no hay suficientes de un tipo, usar neutrales como comodín
            target_per_sentiment = 5  # 5 positivas + 5 negativas = 10 total
            
            selected_positive = positive_items[:target_per_sentiment]
            selected_negative = negative_items[:target_per_sentiment]
            
            # Si faltan positivas, rellenar con neutrales
            if len(selected_positive) < target_per_sentiment:
                needed = target_per_sentiment - len(selected_positive)
                selected_positive.extend(neutral_items[:needed])
            
            # Si faltan negativas, rellenar con neutrales
            if len(selected_negative) < target_per_sentiment:
                needed = target_per_sentiment - len(selected_negative)
                selected_negative.extend(neutral_items[:needed])
            
            all_items = selected_positive + selected_negative
            
        elif sentiment_preference == 'positive':
            # Priorizar positivas (80%), resto neutrales
            target_positive = int(10 * 0.8)  # 8 positivas
            selected_positive = positive_items[:target_positive]
            selected_neutral = neutral_items[:10 - len(selected_positive)]
            all_items = selected_positive + selected_neutral
            
        else:  # negative
            # Para categorías negativas (última hora), priorizar negativas
            target_negative = int(10 * 0.7)  # 7 negativas
            selected_negative = negative_items[:target_negative]
            selected_neutral = neutral_items[:10 - len(selected_negative)]
            all_items = selected_negative + selected_neutral
        
        # Limitar a 10 noticias por categoría
        all_items = all_items[:10]

        # Deduplicación final: por URL normalizada y por título normalizado
        # (algunos feeds repiten el mismo item con URL ligeramente distinta)
        seen_urls = set()
        seen_titles = set()
        unique_items = []
        for it in all_items:
            url = (it.get('url') or '').split('?')[0].split('#')[0].rstrip('/').lower()
            title_key = re.sub(r'\s+', ' ', (it.get('title') or '').lower()).strip()[:80]
            if url in seen_urls or title_key in seen_titles:
                continue
            seen_urls.add(url)
            seen_titles.add(title_key)
            unique_items.append(it)
        if len(unique_items) < len(all_items):
            print(f"       {len(all_items) - len(unique_items)} duplicados eliminados")
        all_items = unique_items

        # Contar por sentimiento para el reporte
        pos_count = sum(1 for item in all_items if item.get('sentiment') == 'positive')
        neg_count = sum(1 for item in all_items if item.get('sentiment') == 'negative')
        neu_count = sum(1 for item in all_items if item.get('sentiment') == 'neutral')
        
        all_news[category] = all_items
        print(f"       {len(all_items)} noticias ({pos_count} {neg_count} {neu_count})")
    
    # Agregar noticias EXCLUSIVAS de fuentes positivas (Good News)
    # Estas se distribuyen en categorías existentes o crean una nueva
    print(f"    Obteniendo buenas noticias adicionales...")
    good_news_items = []
    
    for feed_url in POSITIVE_NEWS_SOURCES:  # sólo 2 fuentes (2026-06-15)
        xml_content = fetch_rss_feed(feed_url)
        if xml_content:
            items = parse_rss(xml_content, limit=5)
            for item in items:
                item['sentiment'] = 'positive'
                good_news_items.append(item)
    
    # Si hay buenas noticias, agregarlas a la categoría más apropiada
    if good_news_items:
        # Preferentemente a CIENCIA o TECNOLOGÍA
        if 'CIENCIA' in all_news:
            all_news['CIENCIA'].extend(good_news_items[:3])
            all_news['CIENCIA'] = all_news['CIENCIA'][:10]  # Mantener límite
            print(f"      + Buenas noticias agregadas a CIENCIA")
    
    # --- Filtros de calidad (añadidos el 05.11.2026) ---
    all_news = aplicar_filtros(all_news)

    return all_news

# ==================== FILTROS DE CALIDAD ====================
# Motivo de cada uno, con la fecha en que se vieron los fallos:
#  · Ofrecer contenido comercial: el 04 y el 05.11.2026 la sección de tecnología trajo dos
#    ofertas de auriculares rebajados en Amazon dos días seguidos (como las de LEGO, Anker,
#    Roborock o Pixel de los días anteriores). La fuente es el RSS de Gizmodo ES, que mezcla
#    noticias con posts de afiliación, y no había ningún filtro.
#  · Repetir lo de ayer: mismo problema de fondo, se corta comparando con el crudo anterior.
#  · Duplicados entre categorías: el 05.11.2026 dos noticias de ScienceDaily entraron a la vez
#    en CIENCIA y BIOTECNOLOGÍA. La deduplicación de más arriba se reinicia en cada categoría
#    (seen_urls/seen_titles viven dentro del bucle), así que solo limpiaba dentro de la misma.
#  · arXiv reemplazos: el 05.11.2026 apareció un paper de mayo porque el feed trae anuncios
#    de tipo 'replace' (versión nueva de un trabajo viejo), no solo papers nuevos.

RUTA_RAW = Path(__file__).resolve().parent.parent / 'data' / 'raw'

# Señales inequívocas de contenido comercial. Deliberadamente NO se usa la palabra 'precio'
# a secas: una noticia legítima puede hablar de precios.
PATRON_COMERCIAL = re.compile(
    r'mínimo histórico|minimo historico|casi gratis|en amazon|oferta de amazon|'
    r'descuento del|rebajad|más barat|mas barat|precio más bajo|precio mas bajo|'
    r'black friday|chollo|cup[oó]n|ahorr[aá]',
    re.I,
)

PATRON_ARXIV_VIEJO = re.compile(r'announce type:\s*replace', re.I)

# De lo específico a lo general: si una noticia aparece en dos categorías, se queda en la
# primera de esta lista. BIOTECNOLOGÍA antes que CIENCIA (comparten fuente), y ALEMANIA o
# POLONIA antes que INTERNACIONALES, que es el cajón de sastre.
PRIORIDAD_CATEGORIAS = [
    'BIOTECNOLOGÍA',
    'POLONIA / SEGURIDAD',
    'ALEMANIA',
    'IA / MACHINE LEARNING',
    'DESARROLLO',
    'TECNOLOGÍA',
    'CIENCIA',
    'INTERNACIONALES',
]


def _norm_url(u):
    return (u or '').split('?')[0].split('#')[0].rstrip('/').lower()


def _norm_titulo(t):
    return re.sub(r'\s+', ' ', (t or '').lower()).strip()[:80]


def aplicar_filtros(all_news):
    """Limpia el resultado del recolector antes de guardarlo."""
    total_inicial = sum(len(v) for v in all_news.values())

    # 1. arXiv: fuera los anuncios que no sean papers nuevos
    quitados = 0
    for cat, items in all_news.items():
        limpios = []
        for it in items:
            texto = f"{it.get('title', '')} {it.get('description', '')}"
            if PATRON_ARXIV_VIEJO.search(texto):
                quitados += 1
                continue
            limpios.append(it)
        all_news[cat] = limpios
    if quitados:
        print(f"       {quitados} anuncio(s) de arXiv descartados (no eran papers nuevos)")

    # 2. TECNOLOGÍA: fuera el contenido comercial
    if 'TECNOLOGÍA' in all_news:
        antes = len(all_news['TECNOLOGÍA'])
        all_news['TECNOLOGÍA'] = [
            it for it in all_news['TECNOLOGÍA']
            if not PATRON_COMERCIAL.search(f"{it.get('title', '')} {it.get('description', '')}")
        ]
        fuera = antes - len(all_news['TECNOLOGÍA'])
        if fuera:
            print(f"       {fuera} oferta(s) comercial(es) descartadas en TECNOLOGÍA")

    # 3. Nada que ya saliera ayer (misma URL o mismo titular)
    try:
        ayer = (datetime.now() - timedelta(days=1)).strftime('%Y%m%d')
        fichero = RUTA_RAW / f"{ayer}.json"
        if fichero.exists():
            previo = json.loads(fichero.read_text(encoding='utf-8'))
            urls_ayer, titulos_ayer = set(), set()
            for items in previo.get('categories', {}).values():
                for it in items:
                    urls_ayer.add(_norm_url(it.get('url')))
                    titulos_ayer.add(_norm_titulo(it.get('title')))
            quitados = 0
            for cat, items in all_news.items():
                limpios = []
                for it in items:
                    if (_norm_url(it.get('url')) in urls_ayer
                            or _norm_titulo(it.get('title')) in titulos_ayer):
                        quitados += 1
                        continue
                    limpios.append(it)
                all_news[cat] = limpios
            if quitados:
                print(f"       {quitados} noticia(s) que ya salieron ayer")
        else:
            print(f"      (sin crudo de ayer: {fichero.name}; no se comprueba repetición)")
    except Exception as e:
        print(f"        no se pudo comprobar el día anterior: {e}")

    # 4. Duplicados entre categorías: se queda la más específica
    vistas_url, vistas_titulo = set(), set()
    quitados = 0
    orden = PRIORIDAD_CATEGORIAS + [c for c in all_news if c not in PRIORIDAD_CATEGORIAS]
    for cat in orden:
        if cat not in all_news:
            continue
        limpios = []
        for it in all_news[cat]:
            u, t = _norm_url(it.get('url')), _norm_titulo(it.get('title'))
            if u in vistas_url or t in vistas_titulo:
                quitados += 1
                continue
            vistas_url.add(u)
            vistas_titulo.add(t)
            limpios.append(it)
        all_news[cat] = limpios
    if quitados:
        print(f"       {quitados} noticia(s) repetida(s) entre categorías")

    total_final = sum(len(v) for v in all_news.values())
    print(f"       filtros aplicados: {total_inicial} → {total_final} noticias")
    return all_news

# ==================== MAIN ====================

def main():
    parser = argparse.ArgumentParser(description='Paso 1: Fetch RSS + clima')
    parser.add_argument(
        '--date',
        type=str,
        default=datetime.now().strftime('%Y%m%d'),
        help='Fecha para el output (YYYYMMDD). Default: hoy'
    )
    parser.add_argument(
        '--output-dir',
        type=Path,
        default=BASE_DIR / 'data' / 'raw',
        help='Directorio de output'
    )
    parser.add_argument(
        '--verbose',
        action='store_true',
        help='Mostrar output detallado'
    )
    args = parser.parse_args()
    
    date_str = args.date
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    
    timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    
    print("=" * 70)
    print(f" Hermes Morning Briefing - Paso 1: Fetch RSS + Clima")
    print(f"   Fecha: {date_str}")
    print(f"   Hora: {timestamp}")
    print("=" * 70)
    
    # 1. Obtener clima
    print("\n  Obteniendo clima...")
    weather = get_weather()
    if weather:
        print(f"   {weather['temp']}°C, {weather['condition']}")
        print(f"   Máx: {weather['temp_max']}°C | Mín: {weather['temp_min']}°C")
    else:
        print("     No se pudo obtener el clima, omitiendo sección.")
    
    # 2. Obtener noticias RSS
    print("\n Obteniendo noticias RSS...")
    news = fetch_all_news()
    
    total_news = sum(len(items) for items in news.values())
    print(f"\n   TOTAL: {total_news} noticias obtenidas")
    
    # 3. Guardar JSON
    output_data = {
        'date': date_str,
        'generated_at': timestamp,
        'weather': weather,
        'categories': news,
    }
    
    output_file = output_dir / f"{date_str}.json"
    
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(output_data, f, indent=2, ensure_ascii=False)
    
    print(f"\n Guardado en: {output_file}")
    print(f"   Tamaño: {output_file.stat().st_size / 1024:.1f} KB")
    
    # 4. Validar output
    if output_file.stat().st_size < 100:
        print("\n Error: Archivo output demasiado pequeño")
        return 1
    
    print("\n Paso 1 completado exitosamente")
    print("=" * 70)
    
    return 0

if __name__ == '__main__':
    sys.exit(main())
