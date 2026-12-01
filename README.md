# 🎙️ Hermes Morning Briefing — edición local

**Briefing matutino que se genera enteramente en local: recoge noticias por RSS, trae el clima, traduce y resume con un modelo pequeño que corre en la propia máquina, y produce un texto en markdown más una nota de voz con el resumen locutado. Sin ninguna API de pago ni servicio de traducción en la nube.**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Platform: macOS](https://img.shields.io/badge/platform-macOS-lightgrey.svg)](https://www.apple.com/macos/)
[![LLM: 100% local](https://img.shields.io/badge/LLM-100%25%20local-brightgreen.svg)](#-todo-corre-en-local-cero-api)
[![API de pago: ninguna](https://img.shields.io/badge/API%20de%20pago-ninguna-success.svg)](#-todo-corre-en-local-cero-api)
[![Modelo: Salamandra-2B](https://img.shields.io/badge/modelo-Salamandra--2B-orange.svg)](#-el-modelo)
[![TTS: edge-tts](https://img.shields.io/badge/TTS-edge--tts-9cf.svg)](#-nota-de-voz-y-el-límite-de-la-onda-en-telegram)

---

## 📋 Descripción

Esta es la **edición local** del *Hermes Morning Briefing*. Hereda de la edición anterior la recogida
de noticias y el montaje del audio, y **rehace por completo el paso de traducción** para que funcione
con un modelo local pequeño que no sostiene contratos rígidos de JSON.

> **Objetivo:** un briefing matutino que se genere entero en la máquina —noticias, clima, traducción,
> resumen y nota de voz— sin atarse a ninguna **API de pago** ni a ningún **servicio de traducción en
> la nube**.

---

## 🛡️ Todo corre en local (cero API)

| :--- | :--- | :--- |
| **Pieza** | **Herramienta** | **Dónde** |
| Noticias | RSS (fuentes públicas) | local |
| Clima | open-meteo | local (HTTP público, sin clave) |
| Traducción y resumen | Salamandra-2B-Instruct (GGUF) servido por `llama-server` | local (`127.0.0.1:8092`) |
| Voz de la nota | edge-tts, voz `es-ES-XimenaNeural` | local |
| Markdown y montaje del guion | Python puro (biblioteca estándar) | local |

No se usa la API de Nous ni ningún otro servicio de LLM en la nube. No hay claves API en el código
ni en la configuración.

---

## 🧠 El modelo

- **Salamandra-2B-Instruct**, GGUF **Q4_K_M** (~1,4 GB), en
  `models/salamandra-2b-instruct.Q4_K_M.gguf`.
- Se sirve con `llama-server` (llama.cpp) en `127.0.0.1:8092`, con alias `salamandra-2b`.
- El fichero del modelo **no se versiona** (está en `.gitignore`): pesa 1,4 GB.

---

## 🚀 Cómo se lanza

```bash
cd ~/Hermes_docs/news-local

# 1) Arrancar el motor de traduccion (llama-server en el puerto 8092)
scripts/lanzar_servidor.sh

# 2) Pipeline completo: fetch -> translate -> publish
python3 scripts/orchestrator.py --date 20261201

# o los pasos por separado:
python3 scripts/01_fetch_news.py      --date 20261201   # RSS + clima
python3 scripts/02_translate_local.py --date 20261201   # traduccion local
python3 scripts/03_publish.py         --date 20261201   # markdown + nota de voz
```

Sin `--date` se usa la fecha de hoy. `orchestrator.py` comprueba que `llama-server` responde en
`127.0.0.1:8092` y, si no, lo arranca solo antes de empezar.

---

## 🔬 El paso de traducción: ingeniería para un modelo pequeño

El punto delicado es traducir con un modelo de 2B, que es pequeño y **"un poco tonto"**: no sostiene
contratos rígidos de JSON ni cadenas de instrucciones largas. El diseño lo asume como premisa y crea
un flujo muy estructurado para que no se equivoque:

1. **Una cosa por llamada.** Primero se intenta agrupar (una llamada por categoría); si el modelo no
   lo sostiene, se cae a una llamada por noticia; y como último recurso fiable, una llamada que
   traduce el bloque "titular. resumen" y se separa en código. La estrategia se **calibra sola** con
   la primera categoría y queda anotada en el informe.
2. **Texto plano, nunca JSON.** La respuesta entera es el resultado; nada de llaves ni listas.
3. **Orden corta e imperativa**, en una línea.
4. **Un ejemplo dentro del propio encargo**, de la *forma* deseada (neutro y de otro tema, para que
   no se cuele en las noticias).
5. **Porteros después de cada llamada.** Si la respuesta no pasa, se **repite** (hasta 3-4 intentos,
   con escalada de temperatura). Motivos habituales:
   - `orden`: la respuesta trae texto de la propia orden ("titular traducido", "original:", ...).
   - `idioma`: la respuesta no está en español.
   - `sin_traducir`: se parece demasiado al original extranjero.
   - `vacio`: respuesta vacía.
   - `bucle`: un bloque de palabras aparece repetido.
   - `largo` / `corto`: fuera del rango sensato para el campo.
6. **Temperatura baja y `max_tokens` acotado** por tarea (titular 0,1; resumen 0,2; bloque 0,2...).

Antes de validar, la respuesta se **limpia en código**: etiquetas iniciales, comillas y cualquier
frase que sea copia del ejemplo.

### 🗣️ El guion no llama al modelo

El texto que se locuta **no lo redacta el modelo**. Se cose en código con el titular ya traducido
delante de su resumen, y se limpia también en código: paréntesis fuera, listas de temas convertidas
en prosa, conectores variados (para no repetir el mismo encabezando todas las segundas noticias),
duplicaciones como "de quinta generación de la generación" fuera y **tildes intactas**. El script es
`scripts/generar_guion.py` y tarda **menos de un segundo**, porque no habla con el modelo.

---

## 🎙️ Nota de voz y el límite de la onda en Telegram

La voz es **`es-ES-XimenaNeural`** (edge-tts); el audio sale en OGG/Opus mono.

Detalle aprendido: **Telegram solo dibuja la onda de una nota de voz si el fichero es pequeño.** En
las pruebas, un audio de **799 KB llegó con onda** y uno de **1,7 MB llegó con la barra plana**. La
vía medida para meter un guion largo entero en una sola nota es **recomprimir a 16 kbps mono con
perfil de voz** (`-application voip`), que deja audios de **~7 minutos en ~900 KB**. El pipeline por
defecto mantiene 32 kbps y, si el fichero se pasa del límite (~1 MB), baja el bitrate o parte el
guion en varias notas.

---

## 📊 Resultados medidos (1 de diciembre de 2026)

Primera pasada completa: 16 noticias (2 por categoría, 8 categorías), sin enviar nada a Telegram.
Informe detallado en `data/logs/translate_local_20261201.json`.

| :--- | :--- | :--- |
| **Métrica** | **Local (diseño nuevo)** | **Diseño viejo (JSON, 1 llamada)** |
| Noticias procesadas | 16 | 14 |
| Con texto plantilla del enunciado | 0 | 8 |
| Titulares sin traducir (en inglés) | 1 | 3 |
| Resúmenes en inglés | 0 | 1 |
| Resúmenes en bucle | 0 | 1 |

- Llamadas al modelo: **38 de traducción + 6 de calibración**, con 16 reintentos incluidos.
- Estrategia que acabó usándose: **bloque** (la agrupada y la de dos campos no pasaron la calibración).
- **14 de 16** noticias quedaron con titular y resumen limpios; 2 con algún campo de respaldo.
- **La primera pasada completa tardó 226 segundos** para 16 noticias (fetch 6 s, traducción 28 s,
  publicación 192 s; la generación de audio domina el último paso).

---

## ⚠️ Límites conocidos del modelo de 2B

No se esconden:

- Se le cuelan **anglicismos**: aparecen palabras como *"firm"* o *"mice"* dentro de frases en español.
- Algún **titular se queda sin traducir** (el caso medido: la noticia de Burundi/Kabila aguantó los
  cuatro intentos en inglés; se conserva el original antes que inventar una traducción).
- **Duplicaciones** y, de vez en cuando, alguna **ensalada de palabras**.
- Nombres propios y posesivos ingleses a veces se resisten.

Son defectos del modelo, no del código: lo que no se puede arreglar en código se acepta y se anota
en el informe de la pasada.

---

## 📂 Estructura del proyecto

```
news-local/
  README.md
  config.yaml              fuentes RSS, clima, TTS, motor LLM y rutas
  requirements.txt
  models/                  salamandra-2b-instruct.Q4_K_M.gguf  (1,4 GB, NO versionado)
  scripts/
    lanzar_servidor.sh     arranca llama-server (:8092)
    orchestrator.py        ejecuta los tres pasos en orden
    01_fetch_news.py       RSS + clima
    02_translate_local.py  traduccion y resumen con el modelo local
    03_publish.py          markdown + nota de voz
    generar_guion.py       monta el guion de la nota (sin modelo, < 1 s)
    llm_client.py          cliente HTTP de una sola llamada en texto plano
    hermes_shim.sh         red de seguridad que bloquea 'hermes send'
  data/                    GENERADO: raw/, translated/, logs/  (NO versionado)
  output/                  GENERADO: markdown/, audio/, voicenotes/  (NO versionado)
```

---

## ⚙️ Configuración

`config.yaml` reúne las fuentes RSS, la ubicación y la API del clima, el motor y la voz de TTS, el
endpoint del modelo local y las rutas. No contiene claves API (no hacen falta). Los parámetros clave
del modelo local:

```yaml
llm:
  provider: "llamacpp"
  endpoint: "http://127.0.0.1:8092"
  model: "salamandra-2b"
  gguf: "models/salamandra-2b-instruct.Q4_K_M.gguf"
  reintentos: 3
  limite_por_categoria: 2
```

---

## 🧰 Requisitos

- macOS con `llama-server` (llama.cpp), `edge-tts` y `ffmpeg` disponibles.
- Python 3 con **solo biblioteca estándar** (no hay dependencias pip obligatorias; ver
  `requirements.txt`).

---

## 📵 Envío a Telegram

Desactivado por defecto: el briefing y la ruta del audio se guardan en `output/voicenotes/` y nada
sale de la máquina. Para activarlo de verdad, `export BRIEFING_TELEGRAM=1`. `scripts/hermes_shim.sh`
es una segunda red de seguridad que bloquea cualquier llamada a `hermes send`.

---

## 🔭 Procedencia

Este repositorio es la edición local del *Hermes Morning Briefing* y sustituye a la edición anterior
(que traducía con un modelo en la nube). De la edición anterior se **reutiliza, con ajustes mínimos**,
la recogida RSS y el clima (`01_fetch_news.py`) y el montaje del markdown y de la nota de voz
(`03_publish.py`); se **rehace por completo** la traducción (`02_translate_local.py`) y el cliente del
modelo (`llm_client.py`). El historial de git de este repositorio se conserva.

---

## ☕ ¿Te gusta este proyecto?

Si este workflow te ahorra tiempo cada mañana y querés apoyar el desarrollo, podés invitarme un café:

[![PayPal](https://img.shields.io/badge/Donate-PayPal-blue.svg)](https://paypal.me/dpezo/5EUR)

**PayPal:** `davinson@gmail.com`

---

## 🔗 Otros proyectos del autor

| :--- | :--- |
| **Proyecto** | **Descripción** |
| **[mcp-scientific-rag](https://github.com/davinson-pezo/mcp-scientific-rag)** | RAG 100% local para procesar literatura científica con MCP |
| **[hermes-pixel-ui](https://github.com/davinson-pezo/hermes-pixel-ui)** | Dashboard pixel-art para visualizar sesiones de Hermes Agent |
| **[jarvis](https://github.com/davinson-pezo/jarvis)** | Asistente de voz AI multi-plataforma inspirado en Iron Man |

---

## 👤 Autor

| :--- | :--- |
| **Autor** | Dr. Davinson Pezo — Scientific Consultant |
| **GitHub** | [@davinson-pezo](https://github.com/davinson-pezo) |
| **Website** | [dataquorum.net](https://dataquorum.net) |

**Licencia:** MIT — ver [LICENSE](https://opensource.org/licenses/MIT) para detalles.
