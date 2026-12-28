"""Utilidades comunes de las pruebas: una API simulada sobre httpx.MockTransport."""

from __future__ import annotations

import inspect
import json
from typing import Any, Callable

import httpx
import pytest

from datosgob_mcp import tools
from datosgob_mcp.client import DatosGobClient


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def page(items: list[Any], *, has_next: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {"items": items, "page": 0, "itemsPerPage": len(items), "startIndex": 1}
    if has_next:
        result["next"] = "http://datos.gob.es/apidata/x.json?_page=1"
    return {"format": "linked-data-api", "version": "0.2", "result": result}


def dataset(slug: str = "l01280796-ejemplo", **overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "_about": f"https://datos.gob.es/catalogo/{slug}",
        "title": [{"_value": "Calidad del aire", "_lang": "es"}],
        "description": [{"_value": "Descripción de prueba", "_lang": "es"}],
        "publisher": "http://datos.gob.es/recurso/sector-publico/org/Organismo/L01280796",
        "theme": "http://datos.gob.es/kos/sector-publico/sector/medio-ambiente",
        "modified": "vie, 04 dic 2026 06:46:25 GMT+0000",
        "type": "http://www.w3.org/ns/dcat#Dataset",
    }
    item.update(overrides)
    return item


def distribution(name: str = "f.csv", **overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "accessURL": f"https://e.es/{name}",
        "title": [{"_value": name, "_lang": "es"}],
        "format": {"_about": "https://datos.gob.es/catalogo/x/resource/y/format", "value": "text/csv"},
    }
    item.update(overrides)
    return item


THEMES = page(
    [
        {"_about": "http://datos.gob.es/kos/sector-publico/sector/medio-ambiente", "prefLabel": "Medio ambiente"},
        {"_about": "http://datos.gob.es/kos/sector-publico/sector/salud", "prefLabel": "Salud"},
        {"_about": "http://datos.gob.es/kos/sector-publico/sector/cultura-ocio", "prefLabel": "Cultura y ocio"},
    ]
)


def _project(value: Any, paths: list[list[str]]) -> Any:
    """Recorta un valor anidado a las hojas pedidas, como hace la vista compacta real.

    De un recurso anidado la API solo da la URI, salvo que se pida alguna de sus hojas
    por nombre ('accrualPeriodicity.value.days'): entonces devuelve solo esas.
    """
    if isinstance(value, list):
        return [_project(entry, paths) for entry in value]
    if not isinstance(value, dict) or "_about" not in value:
        return value
    kept: dict[str, Any] = {"_about": value["_about"]}
    for name in {path[0] for path in paths if path}:
        if name in value:
            kept[name] = _project(value[name], [path[1:] for path in paths if path and path[0] == name])
    return kept if len(kept) > 1 else value["_about"]


def _compact(request: httpx.Request, response: httpx.Response) -> httpx.Response:
    """Imita la vista compacta de la API real.

    Con ``_view=basic`` la API solo devuelve '_about', 'type' y las propiedades pedidas
    en ``_properties``. Recortar aquí hace que las pruebas fallen si el servidor deja de
    pedir un campo que luego lee.
    """
    if request.url.params.get("_view") != "basic" or response.status_code != 200:
        return response
    try:
        body = json.loads(response.content)
        items = body["result"]["items"]
    except (ValueError, KeyError, TypeError):
        return response
    paths = [name.split(".") for name in request.url.params.get("_properties", "").split(",") if name]
    compact = []
    for item in items:
        if isinstance(item, dict):
            kept = {key: item[key] for key in ("_about", "type") if key in item}
            for name in {path[0] for path in paths}:
                if name in item:
                    kept[name] = _project(item[name], [path[1:] for path in paths if path[0] == name and len(path) > 1])
            item = kept
        compact.append(item)
    body["result"]["items"] = compact
    # json.dumps y no httpx: admite Infinity y mitades de pares sustitutos, como la API real.
    return httpx.Response(200, content=json.dumps(body).encode(), headers={"content-type": "application/json"})


class FakeApi:
    """Responde según la ruta pedida y guarda las peticiones recibidas."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.routes: list[tuple[str, Callable[[httpx.Request], Any]]] = []
        self.on("/nti/public-sector.json", THEMES)

    def on(self, fragment: str, response: Any) -> None:
        if callable(response):
            handler = response
        elif isinstance(response, httpx.Response):
            handler = lambda request, r=response: r  # noqa: E731
        else:
            body = json.dumps(response).encode()
            handler = lambda request, b=body: httpx.Response(  # noqa: E731
                200, content=b, headers={"content-type": "application/json"}
            )
        self.routes.insert(0, (fragment, handler))

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        for fragment, handler in self.routes:
            if fragment in request.url.path:
                response = handler(request)
                if inspect.isawaitable(response):  # manejadores lentos (asíncronos)
                    response = await response
                return _compact(request, response)
        return httpx.Response(200, json=page([]))

    def last(self, fragment: str) -> httpx.Request:
        return next(r for r in reversed(self.requests) if fragment in r.url.path)

    def count(self, fragment: str) -> int:
        return len([r for r in self.requests if fragment in r.url.path])


@pytest.fixture
def api() -> FakeApi:
    """API simulada sin punto SPARQL: la búsqueda va por la API (vía de respaldo)."""
    fake = FakeApi()
    tools.set_client(DatosGobClient(transport=httpx.MockTransport(fake), backoff=0), use_sparql=False)
    return fake
