"""Cliente HTTP de la API del catálogo de datos.gob.es.

La API es una Linked Data API (Elda): toda respuesta correcta es JSON con la forma
``{"result": {"items": [...], "page": 0, "itemsPerPage": 10, "next": "..."}}``.
Particularidades que este cliente absorbe:

* Un recurso inexistente o un filtro sin coincidencias devuelve 200 con ``items: []``.
* Los errores (400, 403, 500) llegan como páginas HTML, a veces de cientos de KB.
* El enlace ``next`` usa http y pierde ``_pageSize``: nunca se sigue, la paginación
  se construye aquí. Además ``next`` puede aparecer aunque no queden resultados.
* Solo se reintentan los fallos transitorios (conexión y 502/503/504), no una consulta
  que el portal tarda demasiado en resolver.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import quote

import httpx

from . import config

log = logging.getLogger("datosgob_mcp")


class ApiError(Exception):
    """Fallo al consultar la API, con un mensaje corto apto para mostrar al modelo.

    ``status`` es el código HTTP cuando el fallo es una respuesta de error de la API y
    ``timeout`` indica que la consulta se abandonó porque el portal tardaba demasiado.
    """

    def __init__(self, message: str, status: int | None = None, *, timeout: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.timeout = timeout


@dataclass(frozen=True)
class Page:
    items: list[Any]
    page: int
    page_size: int
    has_next: bool


def build_path(*segments: str) -> str:
    """Une segmentos de ruta codificando cada uno por completo (incluida '/')."""
    return "/" + "/".join(quote(str(s), safe="") for s in segments) + ".json"


_RETRY_STATUS = {502, 503, 504}


class DatosGobClient:
    """Cliente asíncrono de solo lectura. Reutiliza una única conexión por proceso."""

    def __init__(
        self,
        *,
        base_url: str = config.API_BASE,
        sparql_url: str = config.SPARQL_URL,
        transport: httpx.AsyncBaseTransport | None = None,
        retries: int = config.HTTP_RETRIES,
        backoff: float = config.HTTP_BACKOFF,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._sparql_url = sparql_url
        self._transport = transport
        self._retries = retries
        self._backoff = backoff
        self._client: httpx.AsyncClient | None = None
        self._semaphore: asyncio.Semaphore | None = None

    def _ensure(self) -> tuple[httpx.AsyncClient, asyncio.Semaphore]:
        if self._client is None:
            self._client = httpx.AsyncClient(
                transport=self._transport,
                timeout=httpx.Timeout(config.HTTP_TIMEOUT, connect=config.HTTP_CONNECT_TIMEOUT),
                headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"},
                follow_redirects=True,
            )
        if self._semaphore is None:
            self._semaphore = asyncio.Semaphore(config.MAX_CONCURRENCY)
        return self._client, self._semaphore

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def get_page(
        self,
        path: str,
        *,
        page: int = 0,
        page_size: int = config.DEFAULT_PAGE_SIZE,
        params: dict[str, str] | None = None,
        on_send: Callable[[], None] | None = None,
    ) -> Page:
        """Pide una página de una ruta de la API y devuelve sus elementos.

        ``on_send`` se llama cuando la petición sale de la cola de concurrencia y se
        envía de verdad (una vez por intento).
        """
        query: dict[str, str] = {"_pageSize": str(page_size), "_page": str(page)}
        if params:
            query.update(params)
        payload = await self._get_json(self._base_url + path, query, on_send)
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, dict):
            raise ApiError("datos.gob.es devolvió una respuesta con un formato inesperado.")
        items = result.get("items")
        if items is None:
            items = []
        elif not isinstance(items, list):
            items = [items]
        return Page(items=items, page=page, page_size=page_size, has_next=bool(result.get("next")))

    async def sparql(self, text: str) -> list[dict[str, dict[str, str]]]:
        """Ejecuta una consulta SELECT en el punto SPARQL del portal.

        Devuelve las filas tal como las da el formato JSON de resultados SPARQL
        (``{"var": {"type": ..., "value": ..., "xml:lang": ...}}``), descartando las
        que no tengan esa forma. Comparte conexión, cola y reintentos con la API.
        """
        payload = await self._get_json(
            self._sparql_url,
            {"query": text, "format": "application/sparql-results+json"},
            accept="application/sparql-results+json",
        )
        results = payload.get("results") if isinstance(payload, dict) else None
        rows = results.get("bindings") if isinstance(results, dict) else None
        if not isinstance(rows, list):
            raise ApiError("El punto SPARQL de datos.gob.es devolvió una respuesta con un formato inesperado.")
        clean: list[dict[str, dict[str, str]]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            cells = {
                name: cell for name, cell in row.items()
                if isinstance(name, str) and isinstance(cell, dict) and isinstance(cell.get("value"), str)
            }
            clean.append(cells)
        return clean

    async def _get_json(
        self,
        url: str,
        query: dict[str, str],
        on_send: Callable[[], None] | None = None,
        *,
        accept: str | None = None,
    ) -> Any:
        client, semaphore = self._ensure()
        last_error = "error desconocido"
        for attempt in range(self._retries + 1):
            if attempt:
                await asyncio.sleep(self._backoff * attempt)
            try:
                async with semaphore:
                    if on_send is not None:
                        on_send()
                    response = await client.get(
                        url, params=query, headers={"Accept": accept} if accept else None
                    )
            except httpx.ConnectTimeout:
                last_error = "datos.gob.es no respondió a tiempo"
                continue
            except httpx.TimeoutException:
                # La conexión se abrió pero la respuesta no llega: la consulta es pesada
                # para el portal y repetirla solo multiplicaría la espera.
                raise ApiError(
                    "datos.gob.es tardó demasiado en responder a esta consulta.", timeout=True
                ) from None
            except httpx.HTTPError as exc:
                last_error = f"no se pudo conectar con datos.gob.es ({type(exc).__name__})"
                continue

            status = response.status_code
            if status in _RETRY_STATUS:
                last_error = f"datos.gob.es devolvió un error temporal (HTTP {status})"
                continue
            if status != 200:
                raise ApiError(_status_message(status), status)
            body = response.content
            if len(body) > config.MAX_RESPONSE_BYTES:
                raise ApiError("datos.gob.es devolvió una respuesta demasiado grande; acota la consulta.")
            try:
                return json.loads(body)
            except (ValueError, RecursionError):
                # Un 200 que no es JSON suele ser una página del cortafuegos del portal. Un
                # JSON con miles de niveles de anidamiento tampoco es una respuesta de la API.
                raise ApiError(
                    "datos.gob.es respondió con contenido que no es JSON (posible bloqueo "
                    "temporal del portal). Espera unos minutos antes de reintentar."
                ) from None
        log.warning("Petición fallida tras reintentos: %s", last_error)
        raise ApiError(f"{last_error[0].upper()}{last_error[1:]}. Inténtalo de nuevo más tarde.")


def _status_message(status: int) -> str:
    """Mensaje neutro: vale para cualquier herramienta, tenga o no texto de búsqueda."""
    if status == 400:
        return (
            "datos.gob.es rechazó la consulta (HTTP 400); puede que la API haya cambiado "
            "y ya no admita alguno de los filtros."
        )
    if status in (403, 429):
        return (
            f"datos.gob.es denegó el acceso (HTTP {status}), posiblemente por exceso de "
            "peticiones. Espera unos minutos antes de reintentar."
        )
    if status == 404:
        return "datos.gob.es no reconoce esa ruta (HTTP 404); puede que la API haya cambiado."
    if status == 414:
        return "datos.gob.es rechazó la consulta por ser demasiado larga (HTTP 414)."
    if status >= 500:
        return f"datos.gob.es falló al procesar la consulta (HTTP {status}). Inténtalo más tarde."
    return f"datos.gob.es devolvió un estado inesperado (HTTP {status})."
