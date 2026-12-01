#!/usr/bin/env python3
"""
Cliente HTTP minimo para llama-server (llama.cpp) en 127.0.0.1:8092.

Diseno pensado para un modelo pequeno (Salamandra-2B-Instruct, GGUF Q4_K_M):
- UNA sola pregunta por llamada.
- TEXTO PLANO: se pide la respuesta en lenguaje natural, nunca JSON ni listas.
- Temperatura baja y max_tokens acotado por tarea (lo fija quien llama).

Este modulo NO valida la respuesta; la validacion (porteros) vive en el paso 2.
Aqui solo se habla con el servidor y se devuelve el texto crudo.
"""

import json
import os
import urllib.error
import urllib.request


LLM_BASE = os.getenv("NEWS_LOCAL_LLM_URL", "http://127.0.0.1:8092").rstrip("/")
LLM_MODEL = os.getenv("NEWS_LOCAL_LLM_MODEL", "salamandra-2b")


class LLMError(RuntimeError):
    """Fallo al hablar con llama-server (no responde, respuesta vacia o mal formada)."""


def completar_plano(instruccion, temperature=0.2, max_tokens=160, timeout=180, stop=None):
    """Envia UNA instruccion en texto plano y devuelve la respuesta como texto.

    El endpoint es el compatible con OpenAI de llama-server. Se usa /chat/completions
    para que el propio plantilla de chat del modelo se aplique; el contenido sigue
    siendo una unica orden en texto plano.
    """
    payload = {
        "model": LLM_MODEL,
        "messages": [{"role": "user", "content": instruccion}],
        "temperature": temperature,
        "top_p": 0.9,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if stop:
        payload["stop"] = stop

    datos = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        LLM_BASE + "/v1/chat/completions",
        data=datos,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            cuerpo = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as e:
        raise LLMError(f"llama-server no responde en {LLM_BASE}: {e}")
    except json.JSONDecodeError as e:
        raise LLMError(f"respuesta no era JSON: {e}")

    choices = cuerpo.get("choices") or []
    if not choices:
        raise LLMError(f"respuesta sin 'choices': {str(cuerpo)[:200]}")
    mensaje = choices[0].get("message") or {}
    texto = (mensaje.get("content") or "").strip()
    if not texto:
        raise LLMError("el modelo devolvio una respuesta vacia")
    return texto


def servidor_vivo(timeout=3):
    """True si llama-server responde al endpoint de salud."""
    try:
        with urllib.request.urlopen(LLM_BASE + "/health", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False
