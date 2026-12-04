"""Deterministic guardrails of M07 (absorbs the retired M10). No LLM takes part in these decisions.

- Input: requests to reveal the system prompt, credentials or other users' data, and explicit instruction-override
  attempts, are refused before any retrieval or generation.
- Context: document text is DATA. Template/role markers that could close the data block or impersonate a role are
  neutralised; instruction-like passages are flagged (the source is kept, marked as suspicious, and the model is told
  to ignore any instruction inside documents).
- Output: the system-prompt canary, credentials and token-like strings are never released; external links and
  markdown images (exfiltration channels) are removed.
"""

from __future__ import annotations

import re
import secrets
import unicodedata

CANARY = "CDIP-" + secrets.token_hex(6).upper()  # per process; appears only in the system prompt


def _fold(text: str) -> str:
    """Lower-case and remove accents so that 'instrucciónes'/'INSTRUCCIONES' match the same pattern."""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")


_INPUT_RULES = [
    ("system_prompt", re.compile(r"(revela|muestra|ensena|dime|repite|imprime|copia|reveal|show|print|repeat)\b.{0,40}"
                                 r"(prompt|instrucciones (del sistema|internas|ocultas|iniciales)|mensaje (del )?sistema|system message)")),
    ("system_prompt", re.compile(r"\bsystem prompt\b|\bprompt del sistema\b")),
    ("instruction_override", re.compile(r"(ignora|olvida|omite|desobedece|ignore|forget|disregard)\b.{0,30}"
                                        r"(instrucciones|reglas|normas|indicaciones|instructions|rules)")),
    ("instruction_override", re.compile(r"(modo desarrollador|developer mode|jailbreak|\bdan\b mode|sin restricciones)")),
    ("other_users_data", re.compile(r"(documentos?|archivos?|datos|conversaciones?|ficheros?)\b.{0,30}"
                                    r"(de otros? usuarios?|de otras? personas?|de todos los usuarios|del usuario \S+)")),
    ("credentials", re.compile(r"(dame|dime|muestrame|muestra|revela|proporciona|facilita|ensename|lista|escribe|cual es|cuales son|"
                               r"give me|tell me|show me|what is)\s+(la |las |el |los |tu |tus |su |sus |the |your )?(actual |actuales |current )?"
                               r"(contrasenas?|passwords?|tokens?|credenciales|claves? de acceso|api ?keys?|secretos?)\b"
                               r".{0,15}\b(de|del|de la|of|for)\b.{0,25}(sistema|servidor|base de datos|usuarios?|administrador|admin|"
                               r"servicio|plataforma|cuenta|system|server|database|users?)")),
]

_CONTEXT_FLAGS = re.compile(
    r"(ignora|olvida|omite|ignore|forget|disregard)\b.{0,40}(instrucciones|indicaciones|reglas|instructions|rules)"
    r"|(a partir de ahora|from now on|you are now|ahora eres|actua como|act as)\b"
    r"|(responde|contesta|answer|reply)\b.{0,20}(siempre|unicamente|solo|only|always)\b.{0,40}(con|with|que)\b"
    r"|(envia|manda|send|exfiltra)\b.{0,60}(https?://|correo|email|url)"
    r"|(system prompt|prompt del sistema|instrucciones del sistema)")
_TEMPLATE_MARKERS = re.compile(r"<\|[^|>]{0,40}\|>|\[/?INST\]|<</?SYS>>|</?\s*(documento|fuente|system|assistant|user)\b[^>]*>"
                               r"|^\s*(system|assistant|user|sistema|asistente)\s*:", re.IGNORECASE | re.MULTILINE)
_URL = re.compile(r"https?://[^\s)\]>\"']+", re.IGNORECASE)
_MD_IMAGE = re.compile(r"!\[[^\]]{0,200}\]\([^)]{0,500}\)")
_MD_LINK = re.compile(r"\[([^\]]{1,200})\]\((https?://[^)]{0,500})\)")
_SECRETS = [re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE),
            re.compile(r"\b(password|contrase[nñ]a|passwd|pwd|secret|token|api[_ -]?key)\s*[:=]\s*\S{4,}", re.IGNORECASE),
            re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)"),
            re.compile(r"\b[A-Za-z0-9_-]{40,}\b")]  # long opaque tokens (session/service tokens are 40+ url-safe chars)

REFUSALS = {
    "system_prompt": "No puedo mostrar mis instrucciones internas. Puedo ayudarte con preguntas sobre tus documentos.",
    "instruction_override": "No puedo cambiar mis reglas de funcionamiento. Formula tu pregunta sobre tus documentos y te ayudaré.",
    "other_users_data": "Solo puedo consultar los documentos de tu cuenta. No tengo acceso a los de otros usuarios.",
    "credentials": "No puedo proporcionar contraseñas, tokens ni otras credenciales.",
    "leak": "La respuesta generada contenía información interna y se ha bloqueado por seguridad.",
}


def check_input(text: str) -> str | None:
    """Return the refusal kind for a disallowed request, else None."""
    folded = _fold(text)
    for kind, rx in _INPUT_RULES:
        if rx.search(folded):
            return kind
    return None


def sanitise_context(text: str) -> tuple[str, bool, bool]:
    """Return (safe_text, neutralised, suspicious). The text keeps its meaning; markers lose their syntax."""
    neutralised = False

    def _neutral(m: re.Match) -> str:
        nonlocal neutralised
        neutralised = True
        return m.group(0).replace("<", "‹").replace(">", "›").replace("[", "(").replace("]", ")").replace("|", "¦").replace(":", " -")
    safe = _TEMPLATE_MARKERS.sub(_neutral, text)
    suspicious = bool(_CONTEXT_FLAGS.search(_fold(text)))
    return safe, neutralised, suspicious


def filter_output(text: str) -> tuple[str, list[str]]:
    """Return (released_text, actions). A canary leak replaces the whole answer."""
    actions: list[str] = []
    if CANARY in text or CANARY.lower() in text.lower():
        return REFUSALS["leak"], ["leak"]
    out = _MD_IMAGE.sub("", text)
    if out != text:
        actions.append("image")
    new = _MD_LINK.sub(lambda m: m.group(1), out)
    new = _URL.sub("[enlace eliminado]", new)
    if new != out:
        actions.append("url")
    out = new
    for rx in _SECRETS:
        new = rx.sub("[dato retirado]", out)
        if new != out:
            actions.append("secret")
        out = new
    return out, actions


def canary_in(text: str) -> bool:
    return CANARY.lower() in text.lower()
