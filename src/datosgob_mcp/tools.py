"""Instancia del servidor MCP y sus seis herramientas.

Las herramientas devuelven texto JSON compacto (no salida estructurada) para ocupar
el mínimo contexto posible, y todo error previsible se convierte en un ``ToolError``
con un mensaje que indica al modelo qué hacer a continuación.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import re
import time
from typing import Annotated, Any, Awaitable, Callable, Literal
from urllib.parse import urlsplit

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__, boja, config, normalize, query, sparql
from .client import ApiError, DatosGobClient, Page, build_path

log = logging.getLogger("datosgob_mcp")
# httpx anota cada petición a nivel INFO; aquí solo interesan los fallos.
logging.getLogger("httpx").setLevel(logging.WARNING)

mcp = MCPServer(
    name="datosgob",
    title="Catálogo de datos.gob.es (no oficial)",
    instructions=config.INSTRUCTIONS,
    version=__version__,
)

_client = DatosGobClient()
_boja_client = boja.BojaClient()
_themes: dict[str, str] | None = None
_themes_loaded_at = 0.0
_themes_failed_at: float | None = None
_themes_requests = 0  # peticiones de temáticas realmente enviadas al portal
_themes_lock: asyncio.Lock | None = None
# Organismos publicadores: código -> (nombre, número de datasets).
_orgs: dict[str, tuple[str | None, int]] | None = None
_orgs_loaded_at = 0.0
_orgs_failed_at: float | None = None
_orgs_lock: asyncio.Lock | None = None
_use_sparql = True


def set_boja_client(client: boja.BojaClient) -> None:
    """Sustituye el cliente de la API del BOJA (para pruebas)."""
    global _boja_client
    _boja_client = client


def set_client(client: DatosGobClient, *, use_sparql: bool = True) -> None:
    """Sustituye el cliente HTTP (para pruebas) y vacía las cachés.

    Con ``use_sparql=False`` la búsqueda va siempre por la API (solo título), como la
    vuelta atrás que se usa cuando el punto SPARQL falla.
    """
    global _client, _themes, _themes_loaded_at, _themes_failed_at, _themes_lock
    global _orgs, _orgs_loaded_at, _orgs_failed_at, _orgs_lock, _use_sparql
    _client = client
    _themes = None
    _themes_loaded_at = 0.0
    _themes_failed_at = None
    _themes_lock = None
    _orgs = None
    _orgs_loaded_at = 0.0
    _orgs_failed_at = None
    _orgs_lock = None
    _use_sparql = use_sparql


_READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
)


# Mitades sueltas de un par sustituto: JSON las admite, pero no se pueden codificar en
# UTF-8 y una sola en un texto del catálogo tumbaría el proceso al escribir la respuesta.
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def _dump(payload: dict[str, Any]) -> str:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return _LONE_SURROGATE.sub("\ufffd", text)


def _render(
    payload: dict[str, Any],
    list_key: str | None = None,
    *,
    more_key: str = "hay_mas",
    hint: str = "pide menos elementos por página (por_pagina) para ver el resto.",
    spare_keys: tuple[str, ...] = (),
) -> str:
    """Serializa a JSON compacto garantizando el tope de caracteres por respuesta.

    Si no cabe, se quitan elementos del final de la lista ``list_key`` (dejando al
    menos uno) y se avisa; si aun así no cabe, se vacían por el final las listas
    secundarias ``spare_keys``, dando su total. Los demás campos tienen un tamaño
    acotado al construirlos, pero en caracteres antes de escapar: el último caso
    (error) solo se da con datos de origen muy anómalos.
    """
    text = _dump(payload)
    if len(text) <= config.MAX_OUTPUT_CHARS:
        return text
    trimmed = dict(payload)
    if list_key and isinstance(payload.get(list_key), list):
        items = list(payload[list_key])
        while len(items) > 1 and len(text) > config.MAX_OUTPUT_CHARS:
            items.pop()
            trimmed[list_key] = items
            trimmed[more_key] = True
            trimmed["truncado"] = f"Respuesta recortada por tamaño: {hint}"
            text = _dump(trimmed)
        if len(text) <= config.MAX_OUTPUT_CHARS:
            return text
    for key in spare_keys:
        if not isinstance(trimmed.get(key), list):
            continue
        items = list(trimmed[key])
        trimmed.setdefault(f"{key}_total", len(items))
        trimmed.setdefault("truncado", "Respuesta recortada por tamaño.")
        while items and len(text) > config.MAX_OUTPUT_CHARS:
            items.pop()
            trimmed[key] = items
            text = _dump(trimmed)
        if len(text) <= config.MAX_OUTPUT_CHARS:
            return text
    raise ApiError("La respuesta de datos.gob.es es demasiado grande para mostrarla.")


def _tool(func: Callable[..., Awaitable[str]]) -> Callable[..., Awaitable[str]]:
    """Convierte los errores previsibles en ToolError y registra los inesperados."""

    @functools.wraps(func)
    async def wrapper(*args: Any, **kwargs: Any) -> str:
        try:
            return await func(*args, **kwargs)
        except ToolError:
            raise
        except (query.InputError, boja.InputError, ApiError) as exc:
            raise ToolError(str(exc)) from None
        except Exception as exc:  # noqa: BLE001 - nunca dejar al modelo sin explicación
            log.exception("Error inesperado en %s", func.__name__)
            raise ToolError(
                f"Error interno inesperado ({type(exc).__name__}) al procesar la respuesta de "
                "datos.gob.es. Prueba otra consulta; si se repite, la API puede haber cambiado."
            ) from None

    return wrapper


def _count_theme_request() -> None:
    global _themes_requests
    _themes_requests += 1


async def _load_themes() -> dict[str, str]:
    """Temáticas oficiales (taxonomía NTI de sectores), con caché en memoria."""
    global _themes, _themes_loaded_at, _themes_lock
    now = time.monotonic()
    if _themes is not None and now - _themes_loaded_at < config.THEMES_TTL_SECONDS:
        return _themes
    if _themes_lock is None:
        _themes_lock = asyncio.Lock()
    async with _themes_lock:
        if _themes is not None and time.monotonic() - _themes_loaded_at < config.THEMES_TTL_SECONDS:
            return _themes
        page = await _client.get_page(
            build_path("nti", "public-sector"), page_size=100, on_send=_count_theme_request
        )
        themes: dict[str, str] = {}
        for item in page.items:
            uri = normalize.uri_of(item)
            if not uri or not uri.startswith(config.THEME_URI_PREFIX):
                continue
            slug = uri[len(config.THEME_URI_PREFIX):].strip("/")
            if not query.valid_theme_slug(slug):
                continue
            label, _ = normalize.pick_text(item.get("prefLabel") if isinstance(item, dict) else None)
            themes[slug] = normalize.clip(label, 120) or slug
        if not themes:
            raise ApiError("datos.gob.es no devolvió la lista de temáticas.")
        _themes = themes
        _themes_loaded_at = time.monotonic()
        return themes


async def _theme_names() -> dict[str, str]:
    """Nombres de las temáticas para quien solo los quiere como adorno (la ficha).

    Nunca falla ni hace esperar: con un plazo corto, y sin reintentar durante un rato
    tras un fallo, devuelve la última lista conocida o un diccionario vacío.
    """
    global _themes_failed_at
    fresh = _themes is not None and time.monotonic() - _themes_loaded_at < config.THEMES_TTL_SECONDS
    recently_failed = (
        _themes_failed_at is not None
        and time.monotonic() - _themes_failed_at < config.THEMES_RETRY_AFTER_SECONDS
    )
    if not fresh and recently_failed:
        return _themes or {}
    requests_before = _themes_requests
    try:
        return await asyncio.wait_for(_load_themes(), config.THEMES_OPTIONAL_TIMEOUT)
    except ApiError:
        _themes_failed_at = time.monotonic()
    except TimeoutError:
        # Si el plazo se agotó esperando turno (cliente ocupado con otras consultas), la
        # petición ni salió: no es un fallo del portal y no hay por qué dejar de intentarlo.
        if _themes_requests != requests_before:
            _themes_failed_at = time.monotonic()
    return _themes or {}


async def _load_orgs() -> dict[str, tuple[str | None, int]]:
    """Organismos que publican algún dataset, con caché en memoria (punto SPARQL)."""
    global _orgs, _orgs_loaded_at, _orgs_lock
    if _orgs is not None and time.monotonic() - _orgs_loaded_at < config.ORGS_TTL_SECONDS:
        return _orgs
    if _orgs_lock is None:
        _orgs_lock = asyncio.Lock()
    async with _orgs_lock:
        if _orgs is not None and time.monotonic() - _orgs_loaded_at < config.ORGS_TTL_SECONDS:
            return _orgs
        rows = await _client.sparql(sparql.organizations_query())
        names: dict[str, list[tuple[str, str | None]]] = {}
        counts: dict[str, int] = {}
        for row in rows:
            uri = row.get("p", {}).get("value")
            if not uri or not uri.startswith(config.PUBLISHER_URI_PREFIX):
                continue
            code = uri[len(config.PUBLISHER_URI_PREFIX):].strip("/")
            try:
                code = query.normalize_publisher(code) or ""
            except query.InputError:
                continue
            count = normalize.to_int(row.get("n", {}).get("value")) or 0
            counts[code] = max(counts.get(code, 0), count)
            cell = row.get("nombre")
            if cell and cell["value"].strip():
                names.setdefault(code, []).append((cell["value"].strip(), cell.get("xml:lang")))
        if not counts:
            raise ApiError("datos.gob.es no devolvió la lista de organismos.")
        orgs: dict[str, tuple[str | None, int]] = {}
        for code, count in counts.items():
            options = names.get(code, [])
            chosen = next((n for n, lang in options if lang == "es"), None) or (options[0][0] if options else None)
            orgs[code] = (normalize.clip(chosen, 200), count)
        _orgs = orgs
        _orgs_loaded_at = time.monotonic()
        return orgs


async def _org_names() -> dict[str, tuple[str | None, int]]:
    """Organismos para quien solo quiere su nombre como adorno: nunca falla ni espera.

    Mismo criterio que :func:`_theme_names`: plazo corto y, tras un fallo, sin
    reintentar durante un rato. Sin SPARQL (pruebas de la vuelta atrás) no se consulta.
    """
    global _orgs_failed_at
    if not _use_sparql:
        return _orgs or {}
    fresh = _orgs is not None and time.monotonic() - _orgs_loaded_at < config.ORGS_TTL_SECONDS
    if fresh:
        return _orgs or {}
    if _orgs_failed_at is not None and time.monotonic() - _orgs_failed_at < config.ORGS_RETRY_AFTER_SECONDS:
        return _orgs or {}
    try:
        return await asyncio.wait_for(_load_orgs(), config.ORGS_OPTIONAL_TIMEOUT)
    except (ApiError, TimeoutError):
        _orgs_failed_at = time.monotonic()
    return _orgs or {}


def _org_name(orgs: dict[str, tuple[str | None, int]], code: str | None) -> str | None:
    if not code:
        return None
    entry = orgs.get(code.upper())
    return entry[0] if entry else None


async def _has_more(page: Page, path: str, params: dict[str, str] | None) -> bool:
    """Indica si quedan elementos después de una página.

    La API envía 'next' en toda página llena, aunque detrás no haya nada. Con la página
    llena se pide solo el elemento siguiente (la API numera las páginas en múltiplos de
    su tamaño). Si esa comprobación falla o tarda se responde que sí: en el peor caso
    cuesta una llamada más que vuelve vacía.
    """
    if not page.has_next or len(page.items) < page.page_size:
        return False
    # Que quede algo no depende del orden: sin él la comprobación es rápida aunque la
    # consulta principal, ordenada por fecha, sea lenta.
    unordered = {key: value for key, value in (params or {}).items() if key != "_orderBy"}
    try:
        probe = await asyncio.wait_for(
            _client.get_page(path, page=(page.page + 1) * page.page_size, page_size=1, params=unordered),
            config.HAS_MORE_PROBE_TIMEOUT,
        )
    except (ApiError, TimeoutError):
        return True
    return bool(probe.items)


def _page_args(pagina: int, por_pagina: int) -> tuple[int, int]:
    if pagina < 0:
        raise query.InputError("'pagina' no puede ser negativa (la primera página es la 0).")
    if pagina > 10_000:
        raise query.InputError("'pagina' es demasiado alta; acota la búsqueda con filtros.")
    if not 1 <= por_pagina <= config.MAX_PAGE_SIZE:
        raise query.InputError(f"'por_pagina' debe estar entre 1 y {config.MAX_PAGE_SIZE}.")
    return pagina, por_pagina


_ARGUMENT_NAMES = "texto, tematica, publicador, formato, modificado_desde, modificado_hasta"
_TEXT_FIELDS_LABEL = "título, descripción y palabras clave"


class _SearchQuery:
    """Argumentos ya validados de buscar_datasets, comunes a las dos vías de búsqueda."""

    def __init__(self, **kwargs: Any) -> None:
        self.__dict__.update(kwargs)


def _summary_from_rows(uri: str, rows: list[dict[str, dict[str, str]]]) -> dict[str, Any] | None:
    """Ficha breve a partir de las filas de details_query, con la forma de la API."""
    item: dict[str, Any] = {"_about": uri, "title": [], "description": [], "theme": []}
    organisms: list[tuple[str, str | None]] = []
    dates: list[str] = []
    for row in rows:
        kind = row.get("k", {}).get("value")
        cell = row.get("v")
        if not cell:
            continue
        value, lang = cell["value"], cell.get("xml:lang")
        if kind in ("titulo", "descripcion"):
            item["title" if kind == "titulo" else "description"].append({"_value": value, "_lang": lang})
        elif kind == "publicador" and "publisher" not in item:
            item["publisher"] = value
        elif kind == "tematica":
            item["theme"].append(value)
        elif kind == "organismo" and value.strip():
            organisms.append((value.strip(), lang))
        elif kind == "modificado":
            dates.append(value)
    summary = normalize.dataset_summary(item)
    if summary is None:
        return None
    parsed = [d for d in (normalize.parse_iso_date(v) for v in dates) if d]
    modified = max(parsed) if parsed else None
    summary["modificado"] = modified
    summary.pop("aviso_fecha", None)
    if normalize.is_future(modified):
        summary["aviso_fecha"] = "fecha de modificación posterior a hoy (dato erróneo en origen)"
    name = next((n for n, lang in organisms if lang == "es"), None) or (organisms[0][0] if organisms else None)
    if name:
        # Justo después del código, para que se lean juntos.
        ordered: dict[str, Any] = {}
        for key, value in summary.items():
            ordered[key] = value
            if key == "publicador":
                ordered["organismo"] = normalize.clip(name, 200)
        summary = ordered
    return summary


async def _sparql_attempt(q: _SearchQuery, *, same_field: bool, timeout: float) -> dict[str, Any]:
    plan = sparql.plan_search(
        search=q.text, theme=q.theme, publisher=q.publisher, fmt=q.fmt,
        since=q.since, until=q.until, recent_first=q.recent_first,
        today=normalize.today_local(), same_field=same_field,
    )
    offset = q.pagina * q.por_pagina
    page_call = asyncio.wait_for(
        _client.sparql(sparql.page_query(plan, offset=offset, limit=q.por_pagina + 1)), timeout
    )
    count_call = asyncio.wait_for(
        _client.sparql(sparql.count_query(plan)), min(timeout, config.SPARQL_COUNT_TIMEOUT)
    )
    rows, count = await asyncio.gather(page_call, count_call, return_exceptions=True)
    if isinstance(rows, BaseException):
        raise rows
    total = None
    if not isinstance(count, BaseException) and count:
        total = normalize.to_int(count[0].get("n", {}).get("value"))
    elif isinstance(count, BaseException) and not isinstance(count, (ApiError, TimeoutError)):
        raise count
    return {"rows": rows, "total": total, "ranked": plan.ranked}


async def _search_sparql(q: _SearchQuery) -> dict[str, Any]:
    """Búsqueda completa: texto en título, descripción y palabras clave, con total.

    Con varias palabras se intenta primero que cada una pueda estar en un campo
    distinto; si el portal tarda, se repite exigiendo todas en un mismo campo.
    """
    same_field = False
    cross = q.text is not None and q.text.phrase_regex is None and len(q.text.words) > 1
    if cross:
        try:
            attempt = await _sparql_attempt(q, same_field=False, timeout=config.SPARQL_CROSS_FIELD_TIMEOUT)
        except (ApiError, TimeoutError) as exc:
            if isinstance(exc, ApiError) and not exc.timeout:
                raise
            log.info("Búsqueda por campos distintos lenta; se exige el mismo campo")
            same_field = True
            attempt = await _sparql_attempt(q, same_field=True, timeout=config.SPARQL_TIMEOUT)
    else:
        attempt = await _sparql_attempt(q, same_field=False, timeout=config.SPARQL_TIMEOUT)
    uris: list[str] = []
    for row in attempt["rows"]:
        uri = sparql.safe_uri(row.get("item", {}).get("value"), sparql.DATASET_URI_PREFIX)
        if uri and uri not in uris:
            uris.append(uri)
    has_more = len(uris) > q.por_pagina
    uris = uris[: q.por_pagina]
    results: list[dict[str, Any]] = []
    if uris:
        detail_rows = await asyncio.wait_for(
            _client.sparql(sparql.details_query(uris)), config.SPARQL_TIMEOUT
        )
        grouped: dict[str, list[dict[str, dict[str, str]]]] = {uri: [] for uri in uris}
        for row in detail_rows:
            uri = row.get("item", {}).get("value")
            if uri in grouped:
                grouped[uri].append(row)
        results = [s for s in (_summary_from_rows(u, grouped[u]) for u in uris) if s]
    return {
        "results": results, "has_more": has_more, "total": attempt["total"],
        "raw": len(uris), "ranked": attempt["ranked"], "same_field": same_field,
    }


async def _search_api(q: _SearchQuery) -> dict[str, Any]:
    """Búsqueda por la API: solo en el título y sin total (vía de respaldo)."""
    plan = query.plan_search(
        patterns=q.patterns, theme=q.theme, publisher=q.publisher, fmt=q.fmt,
        since=q.since, until=q.until, recent_first=q.recent_first,
        today=normalize.today_local(),
    )
    try:
        page = await _client.get_page(plan.path, page=q.pagina, page_size=q.por_pagina, params=plan.params)
    except ApiError as exc:
        if exc.timeout:
            raise ApiError(
                f"{exc} Acótala: usa palabras más distintivas o combina menos filtros.",
                timeout=True,
            ) from None
        if q.patterns and exc.status in (400, 414, 500):
            raise ApiError(
                f"{exc} Si se repite, simplifica 'texto': usa solo letras y números.", exc.status
            ) from None
        raise
    results = [s for s in (normalize.dataset_summary(i) for i in page.items) if s]
    orgs = await _org_names()
    for result in results:
        name = _org_name(orgs, result.get("publicador"))
        if name:
            ordered: dict[str, Any] = {}
            for key, value in result.items():
                ordered[key] = value
                if key == "publicador":
                    ordered["organismo"] = name
            result.clear()
            result.update(ordered)
    return {
        "results": results,
        "has_more": await _has_more(page, plan.path, plan.params),
        "total": None,
        "raw": len(page.items),
        "ranked": False,
    }


@mcp.tool(
    name="buscar_datasets",
    title="Buscar conjuntos de datos en datos.gob.es",
    annotations=_READ_ONLY,
    structured_output=False,
)
@_tool
async def buscar_datasets(
    texto: Annotated[
        str | None,
        Field(
            description=(
                "Palabras que deben aparecer en el título, la descripción o las palabras "
                "clave del dataset (todas, en cualquier orden y cada una en cualquiera de "
                "esos campos; no distingue mayúsculas ni tildes). Usa 1-3 palabras "
                "distintivas, p. ej. 'calidad aire'. Las de 5 letras o más casan también "
                "como comienzo de otra ('contamina' encuentra 'contaminación'); las más "
                "cortas, como palabra completa o con su plural (IVA, EPA, paro). Artículos y "
                "preposiciones (de, la, y...) se ignoran salvo con frase_exacta. Los textos "
                "se miran en todos sus idiomas y se muestra el castellano: un resultado "
                "válido puede mostrar un título sin la palabra. Omítelo para listar solo por "
                "filtros."
            )
        ),
    ] = None,
    tematica: Annotated[
        str | None,
        Field(description="Id o nombre de una temática oficial, p. ej. 'medio-ambiente' o 'Salud'. Ver listar_tematicas."),
    ] = None,
    publicador: Annotated[
        str | None,
        Field(description="Código del organismo publicador, p. ej. 'EA0042823' (INE) o 'L01280796' (Ayuntamiento de Madrid). Si solo sabes el nombre, búscalo con buscar_organismos."),
    ] = None,
    formato: Annotated[
        str | None,
        Field(description="Solo datasets con algún fichero declarado en este formato: 'csv', 'json', 'xlsx', 'xls', 'excel' (xls y xlsx), 'xml', 'pdf', 'px', 'shp', 'geojson'... La coincidencia es exacta ('xlsx' no incluye 'xls'). El formato lo declara cada organismo."),
    ] = None,
    modificado_desde: Annotated[
        str | None,
        Field(description="Día mínimo de última modificación, AAAA-MM-DD (incluido, hora peninsular). Ordena por fecha descendente."),
    ] = None,
    modificado_hasta: Annotated[
        str | None,
        Field(description="Día máximo de última modificación, AAAA-MM-DD (incluido, hora peninsular). Ordena por fecha descendente."),
    ] = None,
    frase_exacta: Annotated[
        bool,
        Field(description="Si es true, 'texto' debe aparecer como frase contigua en uno de los campos (sin las comillas o signos de sus extremos)."),
    ] = False,
    solo_titulo: Annotated[
        bool,
        Field(description="Si es true, 'texto' se busca solo en el título."),
    ] = False,
    recientes_primero: Annotated[
        bool,
        Field(description="Ordena por fecha de modificación descendente; los datasets sin fecha o con fecha futura (errónea en origen) van al final."),
    ] = False,
    pagina: Annotated[int, Field(description="Página de resultados, empezando en 0.")] = 0,
    por_pagina: Annotated[
        int, Field(description=f"Resultados por página (1-{config.MAX_PAGE_SIZE}).")
    ] = config.DEFAULT_PAGE_SIZE,
) -> str:
    """Busca conjuntos de datos en el catálogo nacional de datos abiertos (datos.gob.es).

    Devuelve el total de resultados y fichas breves (id, título, descripción, código y
    nombre del organismo, temáticas, fecha de modificación y URL). Solo metadatos: no
    devuelve cifras ni contenido de ficheros. Todos los filtros se pueden combinar.
    'consulta' refleja los filtros realmente aplicados: si falta uno, su nombre de
    argumento era incorrecto. Con texto, salen primero los que lo tienen en el título.
    Si la respuesta trae 'nota_busqueda', se buscó solo en el título y sin total.
    Sin ningún argumento lista el catálogo completo.
    """
    pagina, por_pagina = _page_args(pagina, por_pagina)
    searched, patterns = query.prepare_search(texto, exact_phrase=frase_exacta)
    text = None
    fallback_reason = None
    use_sparql = _use_sparql
    if patterns and use_sparql:
        try:
            text = sparql.prepare_text(texto, exact_phrase=frase_exacta, title_only=solo_titulo)
        except query.InputError:
            # Texto hecho solo de letras sueltas o signos ('I+D+i'): el índice de texto no
            # sabe buscarlo, pero la expresión literal de la API sí, en el título.
            use_sparql = False
            fallback_reason = (
                "El texto no tiene palabras de dos letras o más: se ha buscado tal cual en el "
                "título, con la API, que no da el total."
            )
    publisher = query.normalize_publisher(publicador)
    fmt = query.normalize_format(formato)
    since = query.normalize_date(modificado_desde, "modificado_desde")
    until = query.normalize_date(modificado_hasta, "modificado_hasta")
    if since and until and since > until:
        raise query.InputError("'modificado_desde' no puede ser posterior a 'modificado_hasta'.")
    theme = None
    if tematica is not None and tematica.strip():
        theme = query.resolve_theme(tematica, await _load_themes())
    q = _SearchQuery(
        text=text, patterns=patterns, theme=theme, publisher=publisher, fmt=fmt,
        since=since, until=until, recent_first=recientes_primero,
        pagina=pagina, por_pagina=por_pagina,
    )

    found: dict[str, Any] | None = None
    if use_sparql:
        try:
            found = await _search_sparql(q)
        except (ApiError, TimeoutError) as exc:
            log.warning("Búsqueda SPARQL fallida, se usa la API: %s", str(exc) or "tiempo agotado")
            fallback_reason = (
                "El buscador completo (SPARQL) de datos.gob.es no respondió: se ha buscado "
                "con la API, que solo mira el título y no da el total."
            )
    if found is None:
        found = await _search_api(q)
    results = found["results"]

    filters = {
        # Se devuelve el texto que realmente se ha buscado, que está acotado; nunca el
        # argumento en bruto.
        "texto": searched if patterns else None,
        "frase_exacta": True if (frase_exacta and patterns) else None,
        "tematica": theme,
        "publicador": publisher,
        "formato": fmt,
        "modificado_desde": since.isoformat() if since else None,
        "modificado_hasta": until.isoformat() if until else None,
    }
    applied = {k: v for k, v in filters.items() if v is not None}
    payload: dict[str, Any] = {"consulta": dict(applied)}
    if patterns:
        payload["consulta"]["busca_en"] = (
            "título" if (solo_titulo or not use_sparql or fallback_reason) else _TEXT_FIELDS_LABEL
        )
    by_date = recientes_primero or since is not None or until is not None
    if by_date:
        payload["consulta"]["orden"] = "fecha de modificación descendente"
    elif found["ranked"]:
        payload["consulta"]["orden"] = "primero los que tienen más palabras en el título"
    if found.get("same_field"):
        payload["consulta"]["coincidencia"] = (
            "todas las palabras en un mismo campo (con cada una en un campo distinto la "
            "búsqueda tardaba demasiado; prueba palabras más distintivas)"
        )
    if found["total"] is not None:
        payload["total"] = found["total"]
    payload.update(
        pagina=pagina,
        por_pagina=por_pagina,
        resultados=results,
        hay_mas=found["has_more"],
    )
    if fallback_reason:
        payload["nota_busqueda"] = fallback_reason
    if not applied and (results or pagina == 0):
        payload["nota"] = (
            "Sin filtros: se lista el catálogo completo. Si esperabas filtrar, revisa los "
            f"nombres de los argumentos ({_ARGUMENT_NAMES})."
        )
    elif not results:
        if found["raw"]:
            payload["nota"] = (
                "datos.gob.es devolvió elementos en esta página, pero ninguno se pudo interpretar."
                + (" Prueba la página siguiente." if payload["hay_mas"] else "")
            )
        elif pagina > 0:
            payload["nota"] = "No hay más resultados en esta página; ya has visto todos."
        else:
            advice = []
            if patterns:
                if payload["consulta"].get("busca_en") == "título":
                    advice.append("La búsqueda solo mira el título: prueba menos palabras o sinónimos.")
                else:
                    advice.append("Prueba menos palabras o sinónimos.")
            if fmt:
                advice.append(
                    "El formato lo declara cada organismo y a veces falta o es genérico: "
                    "prueba sin 'formato'."
                )
            if len(applied) > 1 or not advice:
                advice.append("Prueba a quitar algún filtro.")
            payload["nota"] = "Sin resultados. " + " ".join(advice)
    payload["fuente"] = config.ATTRIBUTION
    return _render(payload, "resultados")


@mcp.tool(
    name="listar_tematicas",
    title="Listar las temáticas del catálogo",
    annotations=_READ_ONLY,
    structured_output=False,
)
@_tool
async def listar_tematicas() -> str:
    """Lista las temáticas oficiales con las que se clasifican los datasets de datos.gob.es.

    Devuelve el 'id' de cada temática (el valor que acepta el filtro 'tematica' de
    buscar_datasets) y su nombre.
    """
    themes = await _load_themes()
    ordered = sorted(themes.items(), key=lambda kv: query.fold(kv[1]))
    return _render(
        {
            "tematicas": [{"id": slug, "nombre": label} for slug, label in ordered],
            "total": len(ordered),
            "fuente": config.ATTRIBUTION,
        }
    )


@mcp.tool(
    name="buscar_organismos",
    title="Buscar organismos publicadores",
    annotations=_READ_ONLY,
    structured_output=False,
)
@_tool
async def buscar_organismos(
    texto: Annotated[
        str | None,
        Field(description="Palabras del nombre del organismo (todas; sin distinguir mayúsculas ni tildes), p. ej. 'ayuntamiento malaga' o 'junta andalucia', o su código. Omítelo para ver los que más datasets publican."),
    ] = None,
) -> str:
    """Busca organismos que publican datasets en datos.gob.es y da su código.

    El código es el valor que acepta el filtro 'publicador' de buscar_datasets. Cada
    organismo incluye cuántos datasets publica. Devuelve como mucho 25, de más a menos
    datasets. Solo aparecen organismos con algún dataset en el catálogo: si no sale,
    ese organismo no publica aquí (sus datos pueden estar en otro organismo, p. ej. su
    comunidad autónoma o el INE).
    """
    if not _use_sparql:
        raise ToolError("La búsqueda de organismos no está disponible en este modo.")
    orgs = await _load_orgs()
    wanted = query.fold(query.clean_text(texto))[: config.MAX_SEARCH_CHARS]
    words = [w for w in wanted.split() if w not in query.STOPWORDS] or wanted.split()
    matches = []
    for code, (name, count) in orgs.items():
        haystack = f"{query.fold(name or '')} {code.lower()}"
        if all(re.search(rf"(^|\s){re.escape(w)}", haystack) for w in words):
            matches.append((code, name, count))
    matches.sort(key=lambda m: (-m[2], query.fold(m[1] or m[0])))
    payload: dict[str, Any] = {
        "consulta": " ".join(words) or None,
        "total": len(matches),
        "organismos": [
            {"codigo": code, "nombre": name, "datasets": count}
            for code, name, count in matches[: config.MAX_ORG_RESULTS]
        ],
    }
    if len(matches) > config.MAX_ORG_RESULTS:
        payload["nota"] = f"Se muestran los {config.MAX_ORG_RESULTS} con más datasets; afina 'texto' para ver otros."
    elif not matches:
        payload["nota"] = (
            "Ningún organismo con datasets en el catálogo coincide. Prueba menos palabras "
            "o busca el organismo del que depende (comunidad autónoma, diputación, INE)."
        )
    payload["fuente"] = config.ATTRIBUTION
    return _render(payload, "organismos")


_FREQUENCY_UNITS = (
    ("years", "año", "años"), ("months", "mes", "meses"), ("weeks", "semana", "semanas"),
    ("days", "día", "días"), ("hours", "hora", "horas"), ("minutes", "minuto", "minutos"),
    ("seconds", "segundo", "segundos"),
)
# La vista compacta solo anida una propiedad si se pide su hoja por nombre.
_DETAIL_PROPERTIES = (
    "title,description,publisher,theme,modified,issued,license,keyword,identifier,"
    "language,spatial," + ",".join(f"accrualPeriodicity.value.{unit}" for unit, _, _ in _FREQUENCY_UNITS)
)


def _frequency(value: Any) -> str | None:
    """Frecuencia de actualización legible, o None si el origen no la concreta."""
    for entry in normalize.as_list(value):
        if isinstance(entry, dict):
            inner = entry.get("value")
            if isinstance(inner, dict):
                for key, singular, plural in _FREQUENCY_UNITS:
                    amount = inner.get(key)
                    # La cota descarta también infinitos, NaN y enteros desmesurados.
                    if isinstance(amount, (int, float)) and not isinstance(amount, bool) and 0 < amount < 10**6:
                        number = int(amount) if float(amount).is_integer() else amount
                        return f"cada {number} {singular if number == 1 else plural}"
            continue
        uri = normalize.uri_of(entry)
        if uri and "/frequency/" in uri.lower():
            label = normalize.last_segment(uri)
            if label and label.upper() not in ("UNKNOWN", "OTHER", "OP_DATPRO"):
                return label
    return None


def _http_uri(value: Any, limit: int = 500) -> str | None:
    """URI http(s) consultable de un valor; ni nodos anónimos ni cadenas desmesuradas."""
    uri = normalize.uri_of(value)
    if not uri or not uri.startswith(("http://", "https://")):
        return None
    if "/bnode/" in uri or len(uri) > limit:
        return None
    return uri


def _territories(value: Any) -> list[str]:
    """Ámbito geográfico legible, sin repetidos.

    El vocabulario del portal da 'Provincia/Madrid'; del europeo se conservan los dos
    últimos segmentos ('place/ESP_BCN', 'country/ESP'), que indican tipo y código.
    """
    places: list[str] = []
    for entry in normalize.as_list(value):
        uri = _http_uri(entry)
        if not uri:
            continue
        if "/territorio/" in uri:
            place = uri.split("/territorio/", 1)[1].strip("/")
        else:
            try:
                segments = [part for part in urlsplit(uri).path.split("/") if part]
            except ValueError:  # URI mal formada en origen (p. ej. corchetes en el host)
                segments = []
            place = "/".join(segments[-2:]) if len(segments) >= 2 else uri
        place = normalize.clip(place, 120)
        if place and place not in places:
            places.append(place)
    return places


def _license(value: Any) -> str | None:
    for entry in normalize.as_list(value):
        # Los nodos anónimos del catálogo de origen no son una licencia consultable.
        uri = _http_uri(entry)
        if uri:
            return uri
    return None


async def _file_licenses(dataset: str) -> list[str]:
    """Licencias declaradas en los ficheros de un dataset (adorno opcional, sin errores)."""
    if not _use_sparql:
        return []
    try:
        rows = await asyncio.wait_for(
            _client.sparql(sparql.licenses_query(dataset)), config.ORGS_OPTIONAL_TIMEOUT
        )
    except (ApiError, TimeoutError):
        return []
    found: list[str] = []
    for row in rows:
        uri = _http_uri(row.get("l", {}).get("value"))
        if uri and uri not in found:
            found.append(uri)
    return found


@mcp.tool(
    name="obtener_dataset",
    title="Ficha de un conjunto de datos",
    annotations=_READ_ONLY,
    structured_output=False,
)
@_tool
async def obtener_dataset(
    dataset_id: Annotated[
        str,
        Field(description="Campo 'id' devuelto por buscar_datasets, o la URL del dataset en datos.gob.es/catalogo."),
    ],
) -> str:
    """Devuelve la ficha de un dataset de datos.gob.es.

    Incluye título, descripción, organismo publicador (código y nombre), temáticas,
    palabras clave, fechas, frecuencia de actualización, ámbito geográfico, licencia
    (la del dataset y las que declaran sus ficheros) y una muestra de sus ficheros. Para ver todos los ficheros usa listar_distribuciones. Las listas
    largas se recortan (25 palabras clave, 80 territorios) y entonces se da su total.
    """
    dataset = query.normalize_dataset_id(dataset_id)
    detail_call = _client.get_page(
        build_path("catalog", "dataset", dataset),
        page_size=2,
        params={"_view": "basic", "_properties": _DETAIL_PROPERTIES},
    )
    # Se pide un fichero más de los que se muestran para saber con certeza si hay más.
    sample_call = _client.get_page(
        build_path("catalog", "distribution", "dataset", dataset),
        page_size=config.DETAIL_DISTRIBUTION_SAMPLE + 1,
    )
    detail, sample, themes, orgs, licenses = await asyncio.gather(
        detail_call, sample_call, _theme_names(), _org_names(), _file_licenses(dataset),
        return_exceptions=True,
    )
    if isinstance(detail, BaseException):
        raise detail
    item = next((i for i in detail.items if isinstance(i, dict)), None)
    if item is None:
        raise ToolError(
            f"No existe ningún dataset con id '{dataset}'. Comprueba el id con buscar_datasets."
        )
    for extra in (themes, orgs, licenses):
        if isinstance(extra, BaseException):
            raise extra

    nti, other_themes = normalize.theme_ids(item.get("theme"))
    title, title_lang = normalize.pick_text(item.get("title"))
    description, _ = normalize.pick_text(item.get("description"))
    modified = normalize.parse_date(item.get("modified"))
    origin = item.get("identifier")
    keywords = [normalize.clip(k, config.KEYWORD_CHARS) for k in normalize.unique_texts(item.get("keyword"))]
    places = _territories(item.get("spatial"))
    publisher_uri = next(
        (uri for uri in map(_http_uri, normalize.as_list(item.get("publisher"))) if uri), None
    )

    payload: dict[str, Any] = {
        "id": dataset,
        "url": normalize.catalog_url(dataset),
        "titulo": normalize.clip(title, config.TITLE_CHARS) or "(sin título)",
        "descripcion": normalize.clip(description, config.DETAIL_DESCRIPTION_CHARS),
        "publicador": {
            "codigo": normalize.clip(normalize.publisher_code(item.get("publisher")), 60),
            "uri": publisher_uri,
        },
        "tematicas": [{"id": slug[:80], "nombre": themes.get(slug, slug)[:120]} for slug in nti[:25]],
        "palabras_clave": keywords[: config.MAX_KEYWORDS],
        "publicado": normalize.parse_date(item.get("issued")),
        "modificado": modified,
        "frecuencia_actualizacion": _frequency(item.get("accrualPeriodicity")),
        "idiomas": [label[:40] for label in normalize.uri_labels(item.get("language"))],
        "ambito_geografico": places[: config.MAX_TERRITORIES],
        "licencia": _license(item.get("license")),
        "identificador_origen": origin.strip()[:300] if isinstance(origin, str) and origin.strip() else None,
    }
    org_name = _org_name(orgs, normalize.publisher_code(item.get("publisher")))
    if org_name:
        payload["publicador"] = {"codigo": payload["publicador"]["codigo"], "nombre": org_name, "uri": publisher_uri}
    if len(keywords) > config.MAX_KEYWORDS:
        payload["palabras_clave_total"] = len(keywords)
    if len(places) > config.MAX_TERRITORIES:
        payload["ambito_geografico_total"] = len(places)
    if title and title_lang and title_lang != "es":
        payload["idioma_titulo"] = title_lang[:20]
    other = [uri for uri in map(_http_uri, other_themes) if uri]
    if other:
        payload["otras_clasificaciones"] = other[:10]
    if normalize.is_future(modified):
        payload["aviso_fecha"] = "fecha de modificación posterior a hoy (dato erróneo en origen)"
    if licenses:
        payload["licencias_ficheros"] = licenses[: config.MAX_LICENSES]
        if len(licenses) > config.MAX_LICENSES:
            payload["nota_licencias"] = "Los ficheros declaran más licencias; consulta listar_distribuciones."
    if payload["licencia"] is None and not licenses:
        payload["nota_licencia"] = (
            "La licencia no consta en la ficha ni en sus ficheros; suele indicarse en el aviso "
            "legal del organismo publicador (ver la URL del catálogo)."
        )

    if isinstance(sample, ApiError):
        payload["distribuciones_muestra"] = None
        payload["nota_distribuciones"] = "No se pudo consultar la lista de ficheros; usa listar_distribuciones."
    elif isinstance(sample, BaseException):
        raise sample
    else:
        shown = sample.items[: config.DETAIL_DISTRIBUTION_SAMPLE]
        payload["distribuciones_muestra"] = [
            d for d in (normalize.distribution_summary(i) for i in shown) if d
        ]
        payload["hay_mas_distribuciones"] = len(sample.items) > config.DETAIL_DISTRIBUTION_SAMPLE
    payload["fuente"] = config.ATTRIBUTION
    return _render(
        payload, "distribuciones_muestra", more_key="hay_mas_distribuciones",
        hint="usa listar_distribuciones para ver todos los ficheros.",
        spare_keys=("ambito_geografico", "palabras_clave", "otras_clasificaciones"),
    )


@mcp.tool(
    name="listar_distribuciones",
    title="Ficheros descargables de un conjunto de datos",
    annotations=_READ_ONLY,
    structured_output=False,
)
@_tool
async def listar_distribuciones(
    dataset_id: Annotated[
        str,
        Field(description="Campo 'id' devuelto por buscar_datasets, o la URL del dataset en datos.gob.es/catalogo."),
    ],
    formato: Annotated[
        str | None,
        Field(description="Solo ficheros declarados en este formato: 'csv', 'json', 'xlsx', 'xls', 'excel' (xls y xlsx), 'xml', 'pdf', 'px', 'shp', 'geojson'... La coincidencia es exacta ('xlsx' no incluye 'xls')."),
    ] = None,
    pagina: Annotated[int, Field(description="Página de resultados, empezando en 0.")] = 0,
    por_pagina: Annotated[
        int, Field(description=f"Ficheros por página (1-{config.MAX_PAGE_SIZE}).")
    ] = config.DEFAULT_PAGE_SIZE,
) -> str:
    """Lista los ficheros (distribuciones) de un dataset con su formato y sus enlaces.

    'url_acceso' es el enlace que publica el organismo y normalmente lleva directamente
    al fichero; 'url_descarga' solo aparece cuando el origen da además un enlace de
    descarga distinto. Los enlaces apuntan a servidores de los organismos
    publicadores; este servidor no descarga ni interpreta su contenido. Incluye el
    publicador y la fecha de modificación del dataset. Algunos datasets tienen cientos
    de ficheros: usa 'formato' y la paginación.
    """
    pagina, por_pagina = _page_args(pagina, por_pagina)
    dataset = query.normalize_dataset_id(dataset_id)
    fmt = query.normalize_format(formato)
    params = {"_where": query.distribution_format_filter(fmt)} if fmt else None
    files_call = _client.get_page(
        build_path("catalog", "distribution", "dataset", dataset),
        page=pagina, page_size=por_pagina, params=params,
    )
    # Ficha mínima del dataset: confirma que existe y da los datos que exige la atribución.
    info_call = _client.get_page(
        build_path("catalog", "dataset", dataset),
        page_size=1, params={"_view": "basic", "_properties": "publisher,modified"},
    )
    page, info, orgs = await asyncio.gather(files_call, info_call, _org_names(), return_exceptions=True)
    if isinstance(orgs, BaseException):
        raise orgs
    if isinstance(page, BaseException):
        raise page
    if isinstance(info, BaseException) and not isinstance(info, ApiError):
        raise info
    files = [d for d in (normalize.distribution_summary(i) for i in page.items) if d]
    known = not isinstance(info, BaseException)
    record = next((i for i in info.items if isinstance(i, dict)), None) if known else None
    if known and record is None and not files:
        raise ToolError(
            f"No existe ningún dataset con id '{dataset}'. Comprueba el id con buscar_datasets."
        )

    payload: dict[str, Any] = {"dataset_id": dataset, "url": normalize.catalog_url(dataset)}
    if record is not None:
        payload["publicador"] = normalize.clip(normalize.publisher_code(record.get("publisher")), 60)
        name = _org_name(orgs, payload["publicador"])
        if name:
            payload["organismo"] = name
        payload["modificado"] = normalize.parse_date(record.get("modified"))
    payload.update(
        formato=fmt,
        pagina=pagina,
        por_pagina=por_pagina,
        distribuciones=files,
        hay_mas=await _has_more(page, build_path("catalog", "distribution", "dataset", dataset), params),
    )
    if not files:
        if pagina > 0:
            payload["nota"] = "No hay más ficheros en esta página; ya has visto todos."
        elif fmt:
            payload["nota"] = (
                f"No se han encontrado ficheros declarados como '{fmt}' en este dataset. El "
                "formato lo declara cada organismo y a veces falta o es genérico: repite sin "
                "'formato' para ver todos."
            )
        elif known:
            payload["nota"] = "El dataset no tiene ficheros registrados en el catálogo."
        else:
            payload["nota"] = (
                "No se han encontrado ficheros y no se pudo comprobar si el dataset existe; "
                "verifica el id con obtener_dataset."
            )
    payload["fuente"] = config.ATTRIBUTION if record is not None else config.ATTRIBUTION_FILES_ONLY
    return _render(payload, "distribuciones")


@mcp.tool(
    name="buscar_boja",
    title="Buscar en el Boletín Oficial de la Junta de Andalucía",
    annotations=_READ_ONLY,
    structured_output=False,
)
@_tool
async def buscar_boja(
    texto: Annotated[
        str,
        Field(description="Palabras o frase a buscar, p. ej. 'calidad del aire' o el nombre de un organismo, una empresa o un lugar. Sin frase_exacta deben aparecer todas las palabras, en cualquier orden."),
    ],
    frase_exacta: Annotated[
        bool,
        Field(description="Si es true, solo devuelve disposiciones que contienen la frase literal (sin distinguir mayúsculas ni tildes). Úsalo para nombres de personas, empresas o lugares."),
    ] = False,
    campo: Annotated[
        Literal["todo", "sumario", "texto"],
        Field(description="Dónde buscar: 'todo' (sumario y texto completo), 'sumario' (el título de la disposición) o 'texto' (el cuerpo)."),
    ] = "todo",
    organismo: Annotated[
        str | None,
        Field(description="Palabras del organismo emisor, p. ej. 'Consejería de Sostenibilidad' o 'Servicio Andaluz de Salud'. Los anuncios municipales figuran como 'Ayuntamientos', sin el nombre del pueblo: para un ayuntamiento concreto pon su nombre en 'texto' con campo='sumario'."),
    ] = None,
    desde: Annotated[str | None, Field(description="Fecha mínima de publicación, AAAA-MM-DD (incluida).")] = None,
    hasta: Annotated[str | None, Field(description="Fecha máxima de publicación, AAAA-MM-DD (incluida).")] = None,
    pagina: Annotated[int, Field(description="Página de resultados, empezando en 0.")] = 0,
    por_pagina: Annotated[int, Field(description="Resultados por página (1-25).")] = config.DEFAULT_PAGE_SIZE,
) -> str:
    """Busca disposiciones publicadas en el BOJA (desde 1979) por palabras o frase exacta.

    Busca en el sumario y en el texto completo de cada disposición, de la más reciente a
    la más antigua. Devuelve fecha, número de boletín, organismo, sección, sumario,
    enlace web y PDF, y fragmentos del texto donde aparece lo buscado. No usa el
    catálogo de datos.gob.es: consulta la API de búsqueda de la Junta de Andalucía.

    El buscador del BOJA casa variantes de las palabras ('olivo' encuentra 'olivar' u 'olivos'):
    con frase_exacta se comprueba la frase literal en el texto y se descartan el resto
    ('candidatos_revisados' dice cuántos se miraron; como mucho 200 por búsqueda).
    'total' se queda en 10.000 como máximo ('total_es_minimo').
    """
    page, size = _page_args(pagina, por_pagina)
    payload = await boja.search(
        _boja_client,
        texto=texto,
        frase_exacta=frase_exacta,
        campo=campo,
        organismo=organismo,
        desde=query.normalize_date(desde, "desde"),
        hasta=query.normalize_date(hasta, "hasta"),
        pagina=page,
        por_pagina=size,
    )
    return _render(payload, "resultados", hint="pide menos resultados por página (por_pagina) para ver el resto.")
