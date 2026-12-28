"""Búsqueda de disposiciones en el Boletín Oficial de la Junta de Andalucía (BOJA).

Usa la API de búsqueda que la Junta enlaza desde sus conjuntos «BOJA - Disposiciones
del año ...» del catálogo (``contentapi/search/boja.json``). Es un Elasticsearch con
consulta en sintaxis Lucene (parámetro ``q``). Particularidades medidas:

* Responde ``{"numResultados": N, "resultado": [...]}``; los errores llegan con 200 y
  ``"resultado": "Error 400 - ..."``. ``numResultados`` se queda en 10.000 como máximo.
* ``_source`` es obligatorio (sin él da error 400) y admite campos sueltos separados
  por comas; ``from`` y ``size`` paginan; ``sort`` ordena (``data.d_dateUTC:desc``).
* La búsqueda de texto analiza las palabras en castellano (raíces, sin tildes): una
  frase entre comillas encuentra también variantes («olivo centenario» devuelve
  «olivar centenario» u «olivos centenarios»). Por eso la frase exacta se comprueba aquí, sobre el texto.
* Hay texto completo desde 1979: sumario (``t_asumarioNoHtml``) y cuerpo
  (``t_bodyNoHtml``), además del organismo, la sección y el PDF.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import httpx

from . import config
from .client import ApiError

log = logging.getLogger("datosgob_mcp")

SEARCH_URL = "https://www.juntadeandalucia.es/ssdigitales/datasets/contentapi/search/boja.json"
WEB_URL = "https://www.juntadeandalucia.es/boja"
SOURCE = "Fuente: Boletín Oficial de la Junta de Andalucía (BOJA), API de búsqueda de la Junta de Andalucía."

MAX_TOTAL = 10_000  # numResultados nunca pasa de aquí
BATCH = 25  # disposiciones por petición al comprobar frases exactas
MAX_CANDIDATES = 200  # disposiciones revisadas como máximo para una frase exacta
MAX_RESPONSE_BYTES = 12_000_000  # 25 textos completos pueden pasar de 2 MB
SUMMARY_CHARS = 400
SNIPPET_CHARS = 220
MAX_SNIPPETS = 2
MAX_WORDS = 8
MAX_TEXT_CHARS = 200

FIELDS = {
    "todo": ("data.t_asumarioNoHtml", "data.t_bodyNoHtml"),
    "sumario": ("data.t_asumarioNoHtml",),
    "texto": ("data.t_bodyNoHtml",),
}
_SOURCE_FIELDS = ",".join(
    "data." + name
    for name in (
        "t_year", "t_number", "t_dispositionNumber", "d_date", "t_organisation",
        "t_sectionN1", "t_typeDisposition", "t_asumarioNoHtml", "t_bodyNoHtml",
        "l_pdf.t_publicUrl",
    )
)
_LUCENE_SPECIAL = re.compile(r'([+\-=&|><!(){}\[\]^"~*?:\\/])')


class InputError(ValueError):
    """Argumentos no válidos, con un mensaje que dice cómo corregirlos."""


# --- Consulta -----------------------------------------------------------------


def _words(text: str) -> list[str]:
    """Palabras del texto sin signos de Lucene, para combinarlas con AND."""
    cleaned = unicodedata.normalize("NFC", text)
    return [w for w in re.split(r"[\s" + re.escape('+-=&|><!(){}[]^"~*?:\\/,;') + r"]+", cleaned) if w]


def _phrase(text: str) -> str:
    return '"' + re.sub(r'(["\\])', r"\\\1", re.sub(r"\s+", " ", text).strip()) + '"'


def build_query(
    texto: str,
    *,
    exact: bool,
    campo: str,
    organismo: str | None,
    desde: date | None,
    hasta: date | None,
) -> tuple[str, list[str]]:
    """Consulta Lucene para ``q`` y las palabras buscadas (para los fragmentos)."""
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFC", texto or "")).strip().strip('"«»“”')
    text = "".join(c for c in text if unicodedata.category(c) not in ("Cc", "Cf")).strip()
    if not text:
        raise InputError("Indica en 'texto' las palabras o la frase que quieres buscar.")
    if len(text) > MAX_TEXT_CHARS:
        raise InputError(f"'texto' admite como máximo {MAX_TEXT_CHARS} caracteres.")
    words = _words(text)
    if not words:
        raise InputError("'texto' no contiene ninguna palabra que buscar.")
    if len(words) > MAX_WORDS:
        raise InputError(f"Usa como máximo {MAX_WORDS} palabras en 'texto'.")
    if campo not in FIELDS:
        raise InputError("'campo' debe ser 'todo', 'sumario' o 'texto'.")
    if exact:
        value = _phrase(" ".join(words))
    else:
        value = "(" + " AND ".join(_LUCENE_SPECIAL.sub(r"\\\1", w) for w in words) + ")"
    parts = ["(" + " OR ".join(f"{f}:{value}" for f in FIELDS[campo]) + ")"]
    if organismo and organismo.strip():
        org_words = _words(organismo)
        if org_words:
            parts.append(
                "data.t_organisation:(" + " AND ".join(_LUCENE_SPECIAL.sub(r"\\\1", w) for w in org_words[:MAX_WORDS]) + ")"
            )
    if desde or hasta:
        if desde and hasta and desde > hasta:
            raise InputError("'desde' es posterior a 'hasta'.")
        start = f"{desde.isoformat()}T00:00:00Z" if desde else "*"
        end = f"{hasta.isoformat()}T23:59:59Z" if hasta else "*"
        parts.append(f"data.d_dateUTC:[{start} TO {end}]")
    return " AND ".join(parts), words


# --- Texto --------------------------------------------------------------------


def _fold_with_map(text: str) -> tuple[str, list[int]]:
    """Texto en minúsculas y sin tildes, con espacios compactados, y la posición
    original de cada carácter (para recortar fragmentos del texto real)."""
    out: list[str] = []
    pos: list[int] = []
    last_space = True
    for i, ch in enumerate(text):
        base = "".join(c for c in unicodedata.normalize("NFKD", ch.casefold()) if not unicodedata.combining(c))
        for b in base:
            if b.isalnum():
                out.append(b)
                pos.append(i)
                last_space = False
            elif not last_space:
                out.append(" ")
                pos.append(i)
                last_space = True
    return "".join(out), pos


def _fold(text: str) -> str:
    return _fold_with_map(text)[0].strip()


def _snippet(text: str, start: int, end: int) -> str:
    half = max(40, (SNIPPET_CHARS - (end - start)) // 2)
    a, b = max(0, start - half), min(len(text), end + half)
    piece = re.sub(r"\s+", " ", text[a:b]).strip()
    return ("…" if a > 0 else "") + piece + ("…" if b < len(text) else "")


def find_matches(text: str, needles: list[str], *, phrase: bool) -> list[str]:
    """Fragmentos del texto donde aparece la frase (o cada palabra, como comienzo)."""
    if not text:
        return []
    folded, pos = _fold_with_map(text)
    snippets: list[str] = []
    if phrase:
        target = _fold(" ".join(needles))
        patterns = [re.compile(r"(?<![a-z0-9])" + re.escape(target) + r"(?![a-z0-9])")] if target else []
    else:
        patterns = [re.compile(r"(?<![a-z0-9])" + re.escape(_fold(w))) for w in needles if _fold(w)]
    for pattern in patterns:
        for m in pattern.finditer(folded):
            snippets.append(_snippet(text, pos[m.start()], pos[max(m.start(), m.end() - 1)] + 1))
            if phrase and len(snippets) < MAX_SNIPPETS:
                continue
            break
        if len(snippets) >= MAX_SNIPPETS:
            break
    return snippets


def _iso_date(value: Any) -> str | None:
    if isinstance(value, str):
        m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", value.strip())
        if m:
            return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
        return value.strip()[:10] or None
    return None


def _short(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = re.sub(r"\s+", " ", value).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def summarize(hit: dict[str, Any], needles: list[str], *, phrase: bool) -> dict[str, Any]:
    data = (hit.get("_source") or {}).get("data") or {}
    year, number, order = data.get("t_year"), data.get("t_number"), data.get("t_dispositionNumber")
    url = f"{WEB_URL}/{year}/{number}/{order}" if all(isinstance(v, int) for v in (year, number, order)) else None
    pdfs = data.get("l_pdf") if isinstance(data.get("l_pdf"), list) else []
    pdf = next((p.get("t_publicUrl") for p in pdfs if isinstance(p, dict) and isinstance(p.get("t_publicUrl"), str)), None)
    summary = data.get("t_asumarioNoHtml")
    body = data.get("t_bodyNoHtml")
    snippets = find_matches(summary or "", needles, phrase=phrase) if phrase else []
    if len(snippets) < MAX_SNIPPETS:
        snippets += find_matches(body or "", needles, phrase=phrase)[: MAX_SNIPPETS - len(snippets)]
    item: dict[str, Any] = {
        "fecha": _iso_date(data.get("d_date")),
        "boja": number,
        "disposicion": order,
        "organismo": _short(data.get("t_organisation"), 200),
        "seccion": _short(data.get("t_sectionN1"), 120),
        "tipo": _short(data.get("t_typeDisposition"), 80),
        "sumario": _short(summary, SUMMARY_CHARS),
        "url": url,
        "pdf": pdf,
        "fragmentos": snippets,
    }
    if phrase:
        item["frase_exacta_encontrada"] = bool(snippets)
    return {k: v for k, v in item.items() if v is not None}


# --- Cliente ------------------------------------------------------------------


@dataclass
class BojaPage:
    total: int
    hits: list[dict[str, Any]] = field(default_factory=list)


class BojaClient:
    """Cliente asíncrono de solo lectura de la API de búsqueda del BOJA."""

    def __init__(
        self,
        *,
        url: str = SEARCH_URL,
        transport: httpx.AsyncBaseTransport | None = None,
        retries: int = config.HTTP_RETRIES,
        backoff: float = config.HTTP_BACKOFF,
    ) -> None:
        self._url = url
        self._transport = transport
        self._retries = retries
        self._backoff = backoff
        self._client: httpx.AsyncClient | None = None

    def _ensure(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                transport=self._transport,
                timeout=httpx.Timeout(config.HTTP_TIMEOUT, connect=config.HTTP_CONNECT_TIMEOUT),
                headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"},
                follow_redirects=True,
            )
        return self._client

    async def search(self, q: str, *, start: int, size: int) -> BojaPage:
        params = {
            "q": q,
            "_source": _SOURCE_FIELDS,
            "sort": "data.d_dateUTC:desc,data.t_number:desc,data.t_dispositionNumber:asc",
            "from": str(start),
            "size": str(size),
        }
        client = self._ensure()
        last_error = "error desconocido"
        for attempt in range(self._retries + 1):
            if attempt:
                await asyncio.sleep(self._backoff * attempt)
            try:
                response = await client.get(self._url, params=params)
            except httpx.ConnectTimeout:
                last_error = "la API del BOJA no respondió a tiempo"
                continue
            except httpx.TimeoutException:
                raise ApiError("La API del BOJA tardó demasiado en responder; acota la búsqueda (fechas, campo 'sumario').", timeout=True) from None
            except httpx.HTTPError as exc:
                last_error = f"no se pudo conectar con la API del BOJA ({type(exc).__name__})"
                continue
            if response.status_code in (502, 503, 504):
                last_error = f"la API del BOJA devolvió un error temporal (HTTP {response.status_code})"
                continue
            if response.status_code != 200:
                raise ApiError(f"La API del BOJA devolvió un estado inesperado (HTTP {response.status_code}).", response.status_code)
            if len(response.content) > MAX_RESPONSE_BYTES:
                raise ApiError("La API del BOJA devolvió una respuesta demasiado grande; pide menos resultados por página.")
            try:
                payload = json.loads(response.content)
            except (ValueError, RecursionError):
                raise ApiError("La API del BOJA respondió con contenido que no es JSON; puede estar caída o haber cambiado.") from None
            result = payload.get("resultado") if isinstance(payload, dict) else None
            if isinstance(result, str):
                # Los errores de Elasticsearch llegan con 200 y el texto en 'resultado'.
                raise ApiError(f"La API del BOJA rechazó la consulta ({result[:120]}). Revisa el texto: evita signos raros.")
            if not isinstance(result, list):
                raise ApiError("La API del BOJA devolvió una respuesta con un formato inesperado.")
            total = payload.get("numResultados")
            return BojaPage(
                total=total if isinstance(total, int) else len(result),
                hits=[h for h in result if isinstance(h, dict)],
            )
        log.warning("Petición al BOJA fallida tras reintentos: %s", last_error)
        raise ApiError(f"{last_error[0].upper()}{last_error[1:]}. Inténtalo de nuevo más tarde.")

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None


# --- Búsqueda -----------------------------------------------------------------


async def search(
    client: BojaClient,
    *,
    texto: str,
    frase_exacta: bool,
    campo: str,
    organismo: str | None,
    desde: date | None,
    hasta: date | None,
    pagina: int,
    por_pagina: int,
) -> dict[str, Any]:
    q, words = build_query(texto, exact=frase_exacta, campo=campo, organismo=organismo, desde=desde, hasta=hasta)
    consulta: dict[str, Any] = {
        "texto": " ".join(words),
        "frase_exacta": frase_exacta,
        "campo": campo,
    }
    if organismo and organismo.strip():
        consulta["organismo"] = organismo.strip()
    if desde:
        consulta["desde"] = desde.isoformat()
    if hasta:
        consulta["hasta"] = hasta.isoformat()
    payload: dict[str, Any] = {"consulta": consulta}

    if not frase_exacta:
        start = pagina * por_pagina
        if start + por_pagina > MAX_TOTAL:
            raise InputError("La API del BOJA no pagina más allá de 10.000 resultados: acota con fechas u organismo.")
        page = await client.search(q, start=start, size=por_pagina)
        payload["total"] = page.total
        if page.total >= MAX_TOTAL:
            payload["total_es_minimo"] = True
        payload.update(pagina=pagina, por_pagina=por_pagina)
        payload["resultados"] = [summarize(h, words, phrase=False) for h in page.hits]
        payload["hay_mas"] = start + len(page.hits) < page.total
        if not page.hits:
            payload["nota"] = "Sin resultados. Prueba menos palabras, otro 'campo' o quita filtros."
        payload["fuente"] = SOURCE
        return payload

    # Frase exacta: la API devuelve también variantes de las palabras, así que se revisan
    # los candidatos en orden y se quedan los que contienen la frase literal.
    wanted = (pagina + 1) * por_pagina
    exact: list[dict[str, Any]] = []
    checked = 0
    total = None
    more_exact = False
    while checked < MAX_CANDIDATES:
        page = await client.search(q, start=checked, size=BATCH)
        total = page.total if total is None else total
        for hit in page.hits:
            item = summarize(hit, words, phrase=True)
            checked += 1
            if item["frase_exacta_encontrada"]:
                if len(exact) < wanted:
                    exact.append(item)
                else:
                    more_exact = True
                    break
        if more_exact or not page.hits or checked >= (total or 0):
            break
    total = total or 0
    complete = checked >= total
    results = exact[pagina * por_pagina : wanted]
    payload.update(
        candidatos_api=total,
        candidatos_revisados=checked,
        pagina=pagina,
        por_pagina=por_pagina,
        resultados=results,
        hay_mas=more_exact or not complete,
    )
    if complete and not more_exact:
        payload["total"] = len(exact)
    if not complete and not more_exact:
        payload["nota"] = (
            f"La API dio {total} candidatos (incluye variantes de las palabras) y se han revisado "
            f"los {checked} más recientes. Acota con 'desde'/'hasta' u 'organismo' para revisar el resto."
        )
    elif not results:
        payload["nota"] = "Ninguna disposición contiene la frase literal (sin distinguir mayúsculas ni tildes)."
    payload["fuente"] = SOURCE
    return payload
