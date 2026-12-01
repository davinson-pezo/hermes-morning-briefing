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

# Palabras que delatan un texto en ingles sin traducir.
INGLES = {"the", "and", "of", "to", "as", "with", "from", "for", "in", "a"}


def es_ingles(texto):
    palabras = re.findall(r"[a-záéíóúñ]+", texto.lower())
    if len(palabras) < 4:
        return False
    return sum(1 for p in palabras if p in INGLES) / len(palabras) > 0.18


def limpiar(t):
    t = re.sub(r"\[→\]\([^)]*\)", "", t)          # enlaces
    t = re.sub(r"\*\*|\*|#", "", t)               # marcas de markdown
    t = re.sub(r"\s*\([^)]*\)", "", t)            # parentesis y su contenido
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
        m = re.match(r"^\d+\.\s+\*\*(.+?)\*\*\s*$", s)
        if m and actual is not None:
            actual["items"].append({"titular": m.group(1).strip(), "resumen": ""})
            continue
        m = re.match(r"^\*(.+?)\*\s*(\[→\]\(.*\))?$", s)
        if m and actual and actual["items"] and not actual["items"][-1]["resumen"]:
            actual["items"][-1]["resumen"] = m.group(1).strip()
    return categorias


def construir(categorias, cabecera):
    parrafos = [cabecera, "Estas son las principales noticias de hoy."]
    usados = []
    for cat in categorias:
        items = cat["items"]
        if not items:
            continue
        frases = [ENCABEZADO.get(cat["nombre"], "En %s." % cat["nombre"].lower())]
        for i, it in enumerate(items[:2]):
            tit = limpiar(it["titular"])
            res = limpiar(it["resumen"])
            # Si el titular no se tradujo (ingles) o es una fecha suelta, se omite:
            # el resumen ya cuenta la noticia.
            tit_valido = bool(tit) and not es_ingles(tit) and not re.match(r"^[\w\s/]+,\s*(del?|desde)\s", tit)
            if i > 0:
                conector = next((c for c in CONECTORES if c not in usados[-3:]), "También")
                usados.append(conector)
                if tit_valido:
                    frases.append("%s, %s" % (conector, tit[0].lower() + tit[1:]))
                else:
                    frases.append(conector + ".")
            elif tit_valido:
                frases.append(frase(tit))
            if i > 0 and tit_valido and not frases[-1].endswith(tit):
                pass
            if i > 0 and tit_valido and frases[-1].endswith(tit):
                pass
            if res:
                frases.append(frase(res))
        parrafos.append(" ".join(frases))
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
    clima = "intervalos nubosos"
    m = re.search(r"Clima:\*\*\s*([\d.,]+)\s*°C\s*-\s*([^\n|]+)", md)
    if m:
        clima = "%s grados, %s" % (m.group(1).replace(".", ","), m.group(2).strip().rstrip("."))
    cabecera = "Buenos días. Es %s. En %s tenemos %s." % (fecha_larga, ciudad, clima)

    parrafos = construir(parsear(md), cabecera)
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
