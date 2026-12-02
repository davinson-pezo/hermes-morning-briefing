#!/usr/bin/env python3
"""Genera el guion de la nota de voz a partir del markdown del brief.

No llama al modelo: el titular y el resumen ya vienen traducidos en el
markdown. Este script solo cose, limpia y da forma de podcast.

Uso:  python3 scripts/generar_guion.py [fecha AAAAMMDD]
Salida: output/audio/script_<fecha>.txt
"""
import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Encabezado hablado de cada categoria. Frase completa, nunca un trozo.
ENCABEZADO = {
    "INTERNACIONALES": "Vamos con las noticias internacionales.",
    "ALEMANIA": "Repasamos ahora la actualidad alemana.",
    "POLONIA / SEGURIDAD": "En Polonia y el flanco este de la OTAN.",
    "CIENCIA": "Turno para la ciencia.",
    "BIOTECNOLOGÍA": "En biotecnología y salud.",
    "TECNOLOGÍA": "En tecnología.",
    "IA / MACHINE LEARNING": "En inteligencia artificial.",
    "DESARROLLO": "Y en el mundo del desarrollo de software.",
}
CONECTORES = ["También", "Por otro lado", "En la misma línea", "Y además", "Asimismo"]

# Primera palabra que sí se baja a minuscula detras de un conector: articulos,
# demostrativos y similares. Un nombre propio («China», «México») nunca se toca.
MINUSCULA_INICIAL = {"El", "La", "Los", "Las", "Un", "Una", "Unos", "Unas",
                     "Este", "Esta", "Estos", "Estas", "Ese", "Esa", "Su", "Sus",
                     "Nuevo", "Nueva", "Nuevos", "Nuevas", "Así", "Cómo", "Qué",
                     "Cuando", "Cuándo", "Dónde", "Quién", "Por", "Para", "Tras",
                     "Según", "Solo", "Hasta", "Desde", "Entre", "Con", "Sin",
                     "Cada", "Todo", "Toda", "Todos", "Todas", "Gran", "Primer",
                     "Primera", "Mientras", "Aunque", "Pero", "Además", "Nunca",
                     "Siempre", "Antes", "Después", "Ahora", "Aquí", "Más", "Menos"}

# Palabras que delatan un texto en ingles sin traducir. Ojo: no se incluye «a»
# porque en español es una preposicion corriente y daria falsos positivos.
INGLES = {"the", "and", "of", "to", "as", "with", "from", "for", "in", "on", "at",
          "by", "is", "are", "was", "were", "it", "that", "this", "not", "you",
          "your", "we", "our", "what", "how", "why", "when", "who", "which",
          "there", "their", "more", "less", "fewer", "up", "out", "about"}

# Colas de los agregadores que no se leen en voz alta.
COLAS = re.compile(r"apareci[oó] primero en|appeared first on|leer m[aá]s|read more", re.I)

# Simbolos que la voz lee mal: subindices, superindices y demas.
SIMBOLOS = str.maketrans("₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺", "01234567890123456789-+")

MAX_FRASES_RESUMEN = 2     # el podcast no lee el resumen entero, solo su arranque
MAX_ITEMS = 2              # noticias por categoria


def es_ingles(texto):
    def proporcion(t):
        palabras = re.findall(r"[a-záéíóúñ]+", t.lower())
        if len(palabras) < 3:
            return 0.0
        return sum(1 for p in palabras if p in INGLES) / len(palabras)

    if proporcion(texto) > 0.18:
        return True
    # Titulares mixtos del tipo «English headline: resto en español»: si la parte
    # de delante de los dos puntos viene en inglés, el titular no se lee.
    if ":" in texto:
        return proporcion(texto.split(":", 1)[0]) > 0.18
    return False


def acortar_resumen(t):
    """Deja solo las primeras frases: leer el resumen entero rompe el ritmo."""
    frases = [f.strip() for f in re.split(r"(?<=[.!?])\s+", t) if f.strip()]
    frases = [f for f in frases if not COLAS.search(f)]
    if len(frases) <= MAX_FRASES_RESUMEN:
        return " ".join(frases)
    return " ".join(frases[:MAX_FRASES_RESUMEN])


def limpiar(t):
    t = t.translate(SIMBOLOS)
    t = re.sub(r"\[→\]\([^)]*\)", "", t)          # enlaces
    t = re.sub(r"\*\*|\*|#", "", t)               # marcas de markdown
    t = re.sub(r"\s*\([^)]*\)", "", t)             # parentesis y su contenido
    t = re.sub(r"\s{2,}", " ", t)
    t = re.sub(r"^[-–—\s]+", "", t)
    t = t.strip()

    # Listas numeradas -> prosa: "1) A, 2) B" pasa a "A, B y C"
    if re.match(r"^\s*1\)", t):
        trozos = [x.strip(" .;") for x in re.split(r"\s*\d+\)\s*", t) if x.strip(" .;")]
        if len(trozos) > 1:
            trozos = [re.sub(r"[,;]\s*$", "", x) for x in trozos]
            t = ", ".join(trozos[:-1]) + " y " + trozos[-1]

    # Duplicaciones tipo "de la generacion de la generacion"
    t = re.sub(r"\b(de la|de los|de las|del)\s+(\w+(?:\s+\w+)?)\s+\1\s+\2\b", r"\1 \2", t)
    t = re.sub(r"\b(\w{4,})\s+\1\b", r"\1", t)

    t = re.sub(r"\s*[.,;]\s*$", "", t)
    return t.strip()


def frase(t):
    """Devuelve el texto con mayuscula inicial y punto final."""
    if not t:
        return ""
    t = t[0].upper() + t[1:]
    if t[-1] not in ".!?":
        t += "."
    return t


def parsear(md):
    categorias, actual = [], None
    for linea in md.splitlines():
        s = linea.strip()
        m = re.match(r"^📌\s+\*\*(.+?)\*\*$", s)
        if m:
            actual = {"nombre": m.group(1).strip(), "items": []}
            categorias.append(actual)
            continue
        m = re.match(r"^\d+\.\s+\*\*(.*?)\*\*\s*$", s)
        if m and actual is not None:
            actual["items"].append({"titular": m.group(1).strip(), "resumen": ""})
            continue
        m = re.match(r"^\*(.+?)\*\s*(\[→\]\(.*\))?$", s)
        if m and actual and actual["items"] and not actual["items"][-1]["resumen"]:
            actual["items"][-1]["resumen"] = m.group(1).strip()
    return categorias


def titular_valido(tit):
    """Un titular sin traducir o que es solo una fecha no se lee."""
    if not tit or len(tit.split()) < 3:
        return False
    if es_ingles(tit):
        return False
    if re.match(r"^[\w\s/]+,\s*(del?|desde)\s", tit):
        return False
    return True


def elegir_items(items):
    """Prefiere las noticias con resumen; las de solo titular son el respaldo.

    Evita que una categoria suene a titular suelto si tiene algo mejor, y que
    se anuncie una seccion sin nada que contar.
    """
    con_resumen, solo_titular = [], []
    for it in items:
        tit, res = limpiar(it["titular"]), limpiar(it["resumen"])
        # Un titular sin traducir o que es solo una fecha no se lee nunca: si la
        # noticia tiene resumen, se cuenta con el resumen y se tira el titular.
        if not titular_valido(tit):
            tit = ""
        if not tit and not res:
            continue
        if res:
            con_resumen.append((tit, res))
        elif tit:
            solo_titular.append((tit, ""))
    elegidos = con_resumen[:MAX_ITEMS]
    if not elegidos and solo_titular:
        elegidos = solo_titular[:1]
    return elegidos


def construir(categorias, cabecera, despedida):
    parrafos = [cabecera, "Estas son las principales noticias de hoy."]
    usados = []
    for cat in categorias:
        elegidos = elegir_items(cat["items"])
        if not elegidos:
            continue
        frases = [ENCABEZADO.get(cat["nombre"], "En %s." % cat["nombre"].lower())]
        for i, (tit, res) in enumerate(elegidos):
            if i == 0:
                if tit:
                    frases.append(frase(tit))
            else:
                conector = next((c for c in CONECTORES if c not in usados[-3:]), "También")
                usados.append(conector)
                # El conector abre la frase. El titular va detras tal cual salvo si
                # empieza por articulo o demostrativo, que entonces se baja: bajarlo
                # todo destrozaba los nombres propios («También, china probó»).
                if tit:
                    tit_min = tit
                    if tit.split()[0] in MINUSCULA_INICIAL:
                        tit_min = tit[0].lower() + tit[1:]
                    frases.append(frase("%s, %s" % (conector, tit_min)))
                elif res:
                    # Sin titular utilizable (por ejemplo, sin traducir): el conector
                    # abre el resumen directamente, para no soltar un «También.» seco.
                    partes = [f.strip() for f in re.split(r"(?<=[.!?])\s+", res) if f.strip()]
                    if partes:
                        primera = partes[0]
                        if primera.split()[0] in MINUSCULA_INICIAL:
                            primera = primera[0].lower() + primera[1:]
                        frases.append(frase("%s, %s" % (conector, primera.rstrip("."))))
                        res = " ".join(partes[1:])
            if res:
                frases.append(frase(acortar_resumen(res)))
        parrafos.append(" ".join(frases))
    parrafos.append(despedida)
    return parrafos


def main():
    fecha = sys.argv[1] if len(sys.argv) > 1 else "20261201"
    md_path = os.path.join(BASE, "output", "markdown", "briefing_%s.md" % fecha)
    if not os.path.exists(md_path):
        raise SystemExit("No encuentro el markdown: %s" % md_path)
    md = open(md_path, encoding="utf-8").read()

    # Cabecera hablada: fecha, ciudad y clima
    fecha_larga, ciudad = "1 de diciembre de 2026", "Jülich"
    m = re.search(r"^(.+?)\s*\|\s*(.+)$", md.splitlines()[2].strip() if len(md.splitlines()) > 2 else "")
    if m:
        fecha_larga, ciudad = m.group(1).strip(), m.group(2).strip()
    # El dia de la semana va en minuscula cuando cae a mitad de frase.
    fecha_larga = re.sub(r"^(Lunes|Martes|Miércoles|Jueves|Viernes|Sábado|Domingo)\b",
                         lambda x: x.group(1).lower(), fecha_larga)
    clima = "intervalos nubosos"
    m = re.search(r"Clima:\*\*\s*([\d.,]+)\s*°C\s*-\s*([^\n|]+)", md)
    if m:
        clima = "%s grados, %s" % (m.group(1).replace(".", ","), m.group(2).strip().rstrip("."))
    cabecera = "Buenos días. Hoy es %s. En %s tenemos %s." % (fecha_larga, ciudad, clima)

    despedida = ("Estas han sido las noticias de hoy. Que tengas un buen día "
                 "y que disfrutes de tu familia.")

    parrafos = construir(parsear(md), cabecera, despedida)
    guion = "\n\n".join(parrafos)

    # Repaso final: puntuacion limpia y sin repeticiones inmediatas de conector
    guion = re.sub(r"\?\s*\.", "?", guion)
    guion = re.sub(r"([.!?])\s*\1+", r"\1", guion)
    guion = re.sub(r"[ \t]{2,}", " ", guion).strip()

    out = os.path.join(BASE, "output", "audio", "script_%s.txt" % fecha)
    open(out, "w", encoding="utf-8").write(guion + "\n")
    print("guion escrito: %s" % out)
    print("parrafos: %d | palabras: %d" % (len(parrafos), len(guion.split())))


if __name__ == "__main__":
    main()
