"""Consultas SPARQL: construcción, seguridad y herramientas sobre un punto SPARQL simulado."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date
from typing import Any, Callable

import httpx
import pytest
from mcp import Client

from datosgob_mcp import config, normalize, query, sparql, tools
from datosgob_mcp.client import DatosGobClient
from datosgob_mcp.tools import mcp

from conftest import FakeApi, dataset, distribution, page

pytestmark = pytest.mark.anyio

ORG = "http://datos.gob.es/recurso/sector-publico/org/Organismo/"
CAT = "https://datos.gob.es/catalogo/"
LANG = "xml:lang"


# --- Construcción de la búsqueda de texto ---------------------------------------------


def test_variants_cover_missing_and_present_accents():
    assert {"trafico", "tráfico"} <= set(sparql.variants("trafico"))
    assert {"trafico", "tráfico"} <= set(sparql.variants("TRÁFICO"))
    assert "población" in sparql.variants("poblacion")
    assert {"año", "ano"} <= set(sparql.variants("año"))
    assert "pingüino" in sparql.variants("pinguino")
    forms = sparql.variants("poblacion")
    assert len(forms) == len(set(forms))


def test_long_words_are_prefixes_and_short_words_take_plurals():
    long_expr = sparql.word_expression("contamina")
    assert '"contamina*"' in long_expr and '"contaminá*"' in long_expr
    short = sparql.word_expression("epa")
    assert '"epa"' in short and '"epas"' in short and '"epaes"' in short and "*" not in short
    number = sparql.word_expression("2024")
    assert number == '"2024"'


def test_text_is_split_into_significant_words():
    search = sparql.prepare_text("Calidad del aire, en Madrid")
    assert search.words == ["calidad", "aire", "madrid"]
    assert sparql.prepare_text("I+D+i covid-19").words == ["covid", "19"]
    # Si todo son palabras vacías, se buscan tal cual.
    assert sparql.prepare_text("de la").words == ["de", "la"]
    assert sparql.prepare_text(None) is None and sparql.prepare_text("   ") is None


def test_text_limits_are_the_same_as_the_api():
    with pytest.raises(query.InputError, match="Demasiadas palabras"):
        sparql.prepare_text("uno dos tres cuatro cinco seis siete")
    with pytest.raises(query.InputError, match="al menos 2"):
        sparql.prepare_text("x")
    with pytest.raises(query.InputError, match="demasiado largo"):
        sparql.prepare_text("a" * 500)


def test_title_only_restricts_the_fields():
    search = sparql.prepare_text("aire", title_only=True)
    where = sparql.plan_search(search=search).where
    assert "/description>" not in where and "#keyword>" not in where and "/title>" in where


HOSTILE = [
    "x' } . ?s ?p ?o } #",
    'aire" OR "*',
    "aire\\' FILTER(true)",
    "café' UNION { <http://evil> }",
    "<script>{}</script> datos",
    "salud\n}\r\n#",
    "a'b\"c\\d",
]


@pytest.mark.parametrize("text", HOSTILE)
def test_user_text_never_escapes_the_full_text_literals(text):
    try:
        search = sparql.prepare_text(text)
    except query.InputError:
        return  # sin palabras utilizables: se rechaza antes de construir la consulta
    plan = sparql.plan_search(search=search)
    for literal in re.findall(r"bif:contains '([^']*)'", plan.where):
        # Solo términos entre comillas formados por letras, dígitos y el comodín final,
        # unidos con OR/AND y paréntesis puestos por el servidor.
        stripped = re.sub(r'"[^\W_]+\*?"', "", literal)
        assert re.fullmatch(r"[\s()ORAND]*", stripped), literal
    # Fuera de los literales no queda nada del texto del usuario.
    outside = re.sub(r"bif:contains '[^']*'", "", plan.where)
    for fragment in ("evil", "<script", "FILTER(true)", "?s ?p ?o", "#\n"):
        assert fragment not in outside


def test_exact_phrase_uses_the_index_and_then_the_literal_regex():
    search = sparql.prepare_text('"calidad del aire"', exact_phrase=True)
    assert search.searched == "calidad del aire" and search.phrase_regex
    where = sparql.plan_search(search=search).where
    assert "AND" in where and 'FILTER(regex(str(?txt), "' in where
    assert '"' not in search.phrase_regex and "\\" not in search.phrase_regex


def test_every_word_may_be_in_a_different_field_and_ranks_by_title():
    plan = sparql.plan_search(search=sparql.prepare_text("accidentes tráfico"))
    assert plan.where.count("UNION") == 4  # dos palabras, tres campos cada una
    assert plan.ranked and plan.order_key == "MAX(?r0) + MAX(?r1)"
    assert "BIND(1 AS ?r0)" in plan.where and "BIND(0 AS ?r0)" in plan.where


def test_filters_and_date_order_reuse_the_validated_values():
    plan = sparql.plan_search(
        search=None, theme="salud", publisher="EA0042823", fmt="csv",
        since=date(2026, 1, 1), until=date(2026, 6, 30), today=date(2026, 12, 13),
    )
    assert "<http://datos.gob.es/kos/sector-publico/sector/salud>" in plan.where
    assert f"<{ORG}EA0042823>" in plan.where
    assert 'regex(str(?fmt)' in plan.where
    assert plan.by_date and '"2026-12-14"' in plan.order_key and not plan.ranked
    with pytest.raises(query.InputError):
        sparql.plan_search(search=None, since=date(2026, 2, 1), until=date(2026, 1, 1))
    with pytest.raises(query.InputError):
        sparql.plan_search(search=None, theme="X Y")


def test_page_and_count_queries_are_stable_and_bounded():
    plan = sparql.plan_search(search=None)
    text = sparql.page_query(plan, offset=40, limit=11)
    assert text.endswith("ORDER BY ?item LIMIT 11 OFFSET 40") and "DISTINCT" in text
    ranked = sparql.page_query(sparql.plan_search(search=sparql.prepare_text("aire")), offset=0, limit=3)
    assert "GROUP BY ?item ORDER BY DESC(?key) ?item LIMIT 3 OFFSET 0" in ranked
    assert sparql.count_query(plan).startswith("SELECT (COUNT(DISTINCT ?item) AS ?n)")


def test_only_well_formed_catalog_uris_are_reinserted():
    ok_uri = CAT + "a-1"
    assert sparql.safe_uri(ok_uri, sparql.DATASET_URI_PREFIX) == ok_uri
    for bad in (CAT + "a>b", CAT + "a b", "http://evil/" + "a", CAT + "a\"", CAT + "x" * 500, None):
        assert sparql.safe_uri(bad, sparql.DATASET_URI_PREFIX) is None


def test_sparql_dates_are_shown_in_peninsular_time_like_the_api():
    assert normalize.parse_iso_date("2026-04-15") == "2026-04-15"
    assert normalize.parse_iso_date("2026-12-06T00:00:00+01:00") == "2026-12-06"
    assert normalize.parse_iso_date("2026-11-05T00:00:00Z") == "2026-11-05"
    assert normalize.parse_iso_date("2026-10-15T10:15:19+02:00") == "2026-10-15T10:15:19+02:00"
    assert normalize.parse_iso_date("2026-01-15T10:15:19Z") == "2026-01-15T11:15:19+01:00"
    assert normalize.parse_iso_date("no es fecha") == "no es fecha"
    assert normalize.parse_iso_date(None) is None


# --- Punto SPARQL simulado -------------------------------------------------------------


def uri(value: str) -> dict[str, str]:
    return {"type": "uri", "value": value}


def lit(value: str, lang: str | None = None) -> dict[str, str]:
    cell = {"type": "literal", "value": value}
    if lang:
        cell[LANG] = lang
    return cell


def bindings(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"head": {"vars": []}, "results": {"bindings": rows}}


ORGS = [
    {"p": uri(ORG + "EA0042823"), "nombre": lit("Instituto Nacional de Estadística", "es"), "n": lit("21807")},
    {"p": uri(ORG + "L01290672"), "nombre": lit("Ayuntamiento de Málaga"), "n": lit("1375")},
    {"p": uri(ORG + "L02000029"), "nombre": lit("Diputación Provincial de Málaga"), "n": lit("54")},
    {"p": uri(ORG + "A01002820"), "nombre": lit("Junta de Andalucía"), "n": lit("598")},
    {"p": uri(ORG + "A01002820"), "nombre": lit("Junta d'Andalusia", "ca"), "n": lit("598")},
    {"p": uri("http://otro/Organismo/X1"), "n": lit("3")},
]


def details(slug: str, title: str, *, org: str = "EA0042823", name: str | None = "Instituto Nacional de Estadística", modified: str = "2026-12-06T00:00:00+01:00") -> list[dict[str, Any]]:
    item = uri(CAT + slug)
    rows = [
        {"item": item, "k": lit("titulo"), "v": lit(title, "es")},
        {"item": item, "k": lit("titulo"), "v": lit(title + " (eu)", "eu")},
        {"item": item, "k": lit("descripcion"), "v": lit("Descripción " + slug, "es")},
        {"item": item, "k": lit("publicador"), "v": uri(ORG + org)},
        {"item": item, "k": lit("tematica"), "v": uri("http://datos.gob.es/kos/sector-publico/sector/salud")},
        {"item": item, "k": lit("modificado"), "v": lit(modified)},
    ]
    if name:
        rows.append({"item": item, "k": lit("organismo"), "v": lit(name, "es")})
    return rows


class FakeSparql:
    """Responde a cada tipo de consulta (recuento, página, fichas, organismos, licencias)."""

    def __init__(self) -> None:
        self.queries: list[str] = []
        self.total = 3
        self.slugs = ["a-1", "b-2", "c-3"]
        self.fail: dict[str, Callable[[], httpx.Response]] = {}
        self.licenses = ["https://creativecommons.org/licenses/by/4.0/"]

    def kind(self, text: str) -> str:
        if "COUNT(DISTINCT ?item)" in text:
            return "count"
        if "VALUES ?item" in text:
            return "details"
        if "foaf/0.1/name> ?nombre" in text:
            return "orgs"
        if "/license>" in text:
            return "licenses"
        return "page"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        text = request.url.params["query"]
        self.queries.append(text)
        kind = self.kind(text)
        if kind in self.fail:
            return self.fail[kind]()
        if kind == "count":
            body = bindings([{"n": lit(str(self.total))}])
        elif kind == "page":
            offset = int(re.search(r"OFFSET (\d+)", text).group(1))
            limit = int(re.search(r"LIMIT (\d+)", text).group(1))
            body = bindings([{"item": uri(CAT + s)} for s in self.slugs[offset: offset + limit]])
        elif kind == "details":
            rows = []
            for slug in re.findall(r"<https://datos\.gob\.es/catalogo/([^>]+)>", text):
                rows.extend(details(slug, "Título " + slug))
            body = bindings(rows)
        elif kind == "orgs":
            body = bindings(ORGS)
        else:
            body = bindings([{"l": uri(l)} for l in self.licenses])
        return httpx.Response(200, content=json.dumps(body).encode(), headers={"content-type": "application/sparql-results+json"})

    def count_kind(self, kind: str) -> int:
        return len([q for q in self.queries if self.kind(q) == kind])


@pytest.fixture
def sp() -> tuple[FakeApi, FakeSparql]:
    api = FakeApi()
    fake = FakeSparql()
    api.on("/virtuoso/sparql", fake)
    tools.set_client(DatosGobClient(transport=httpx.MockTransport(api), backoff=0), use_sparql=True)
    return api, fake


async def call(name: str, **arguments) -> tuple[bool, str]:
    async with Client(mcp) as client:
        result = await client.call_tool(name, arguments)
    return result.is_error, result.content[0].text


async def ok(name: str, **arguments) -> dict:
    is_error, text = await call(name, **arguments)
    assert not is_error, text
    return json.loads(text)


async def test_search_gives_total_names_and_fields(sp):
    api, fake = sp
    data = await ok("buscar_datasets", texto="tráfico", por_pagina=2)
    assert data["total"] == 3 and data["hay_mas"] is True
    assert data["consulta"]["busca_en"] == "título, descripción y palabras clave"
    assert data["consulta"]["orden"].startswith("primero los que tienen más palabras")
    first = data["resultados"][0]
    assert first == {
        "id": "a-1", "titulo": "Título a-1", "descripcion": "Descripción a-1",
        "publicador": "EA0042823", "organismo": "Instituto Nacional de Estadística",
        "tematicas": ["salud"], "modificado": "2026-12-06", "url": CAT + "a-1",
    }
    # Pide un resultado más para saber si hay más, y no toca la API de búsqueda.
    page_query = next(q for q in fake.queries if fake.kind(q) == "page")
    assert "LIMIT 3 OFFSET 0" in page_query
    assert not [r for r in api.requests if "/catalog/dataset" in r.url.path]


async def test_search_last_page_and_offsets(sp):
    _, fake = sp
    data = await ok("buscar_datasets", texto="tráfico", pagina=1, por_pagina=2)
    assert [r["id"] for r in data["resultados"]] == ["c-3"] and data["hay_mas"] is False
    assert any("LIMIT 3 OFFSET 2" in q for q in fake.queries)
    empty = await ok("buscar_datasets", texto="tráfico", pagina=5, por_pagina=2)
    assert empty["resultados"] == [] and "ya has visto todos" in empty["nota"]


async def test_search_without_text_lists_by_filters_with_total(sp):
    _, fake = sp
    data = await ok("buscar_datasets", publicador="a01002820", recientes_primero=True)
    assert data["total"] == 3 and data["consulta"] == {"publicador": "A01002820", "orden": "fecha de modificación descendente"}
    page_query = next(q for q in fake.queries if fake.kind(q) == "page")
    assert f"<{ORG}A01002820>" in page_query and "ORDER BY DESC(?key)" in page_query


async def test_search_falls_back_to_the_api_when_sparql_fails(sp):
    api, fake = sp
    fake.fail["page"] = lambda: httpx.Response(500, text="<html>error</html>")
    api.on("/catalog/dataset/title/", page([dataset("x-1", publisher=ORG + "EA0042823"), dataset("y-2")]))
    data = await ok("buscar_datasets", texto="aire")
    assert [r["id"] for r in data["resultados"]] == ["x-1", "y-2"]
    assert data["consulta"]["busca_en"] == "título" and "total" not in data
    assert "SPARQL" in data["nota_busqueda"]
    # El nombre del organismo sale igualmente si la lista de organismos responde.
    assert data["resultados"][0]["organismo"] == "Instituto Nacional de Estadística"
    assert "organismo" not in data["resultados"][1]


async def test_fallback_also_on_a_firewall_page(sp):
    api, fake = sp
    fake.fail["page"] = lambda: httpx.Response(200, text="<html>Incapsula</html>")
    api.on("/catalog/dataset/title/", page([dataset("x-1")]))
    data = await ok("buscar_datasets", texto="aire")
    assert "nota_busqueda" in data and data["resultados"][0]["id"] == "x-1"


async def test_search_without_total_when_only_the_count_fails(sp):
    _, fake = sp
    fake.fail["count"] = lambda: httpx.Response(500)
    data = await ok("buscar_datasets", texto="aire", por_pagina=2)
    assert "total" not in data and "nota_busqueda" not in data and len(data["resultados"]) == 2


async def test_bad_input_is_rejected_before_any_query(sp):
    _, fake = sp
    is_error, text = await call("buscar_datasets", texto="x")
    assert is_error and "al menos 2" in text and not fake.queries


async def test_empty_search_advice_mentions_all_fields(sp):
    _, fake = sp
    fake.slugs, fake.total = [], 0
    data = await ok("buscar_datasets", texto="zzzzz")
    assert data["total"] == 0 and data["nota"] == "Sin resultados. Prueba menos palabras o sinónimos."
    title = await ok("buscar_datasets", texto="zzzzz", solo_titulo=True)
    assert title["consulta"]["busca_en"] == "título" and "solo mira el título" in title["nota"]


async def test_find_publishers_by_name_without_accents(sp):
    _, fake = sp
    data = await ok("buscar_organismos", texto="malaga")
    assert [o["codigo"] for o in data["organismos"]] == ["L01290672", "L02000029"]
    assert data["organismos"][0] == {"codigo": "L01290672", "nombre": "Ayuntamiento de Málaga", "datasets": 1375}
    junta = await ok("buscar_organismos", texto="Junta de Andalucía")
    assert junta["organismos"] == [{"codigo": "A01002820", "nombre": "Junta de Andalucía", "datasets": 598}]
    by_code = await ok("buscar_organismos", texto="ea0042823")
    assert by_code["organismos"][0]["nombre"] == "Instituto Nacional de Estadística"
    # La lista se pide una sola vez y se guarda.
    assert fake.count_kind("orgs") == 1


async def test_publisher_search_without_match_or_text(sp):
    data = await ok("buscar_organismos", texto="ayuntamiento de espartinas")
    assert data["total"] == 0 and data["nota"].startswith("Ningún organismo") and data["organismos"] == []
    top = await ok("buscar_organismos")
    assert [o["codigo"] for o in top["organismos"]][:2] == ["EA0042823", "L01290672"]
    assert top["total"] == 4  # el organismo con URI ajena se descarta


async def test_publisher_search_reports_portal_failures(sp):
    _, fake = sp
    fake.fail["orgs"] = lambda: httpx.Response(503)
    is_error, text = await call("buscar_organismos", texto="malaga")
    assert is_error and "HTTP 503" in text


async def test_dataset_detail_adds_publisher_name_and_file_licenses(sp):
    api, fake = sp
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1", publisher=ORG + "A01002820")]))
    api.on("/catalog/distribution/dataset/abc-1", page([distribution()]))
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert data["publicador"] == {"codigo": "A01002820", "nombre": "Junta de Andalucía", "uri": ORG + "A01002820"}
    assert data["licencias_ficheros"] == ["https://creativecommons.org/licenses/by/4.0/"]
    assert "nota_licencia" not in data
    assert f"<{CAT}abc-1>" in next(q for q in fake.queries if fake.kind(q) == "licenses")


async def test_dataset_detail_survives_sparql_failures(sp):
    api, fake = sp
    fake.fail["orgs"] = lambda: httpx.Response(500)
    fake.fail["licenses"] = lambda: httpx.Response(500)
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert "nombre" not in data["publicador"] and "licencias_ficheros" not in data
    assert "nota_licencia" in data


async def test_many_file_licenses_are_capped(sp):
    api, fake = sp
    fake.licenses = [f"https://e.es/lic/{i}" for i in range(6)]
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert len(data["licencias_ficheros"]) == 5 and "nota_licencias" in data


async def test_distributions_include_the_publisher_name(sp):
    api, _ = sp
    api.on("/catalog/distribution/dataset/abc-1", page([distribution()]))
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1", publisher=ORG + "EA0042823")]))
    data = await ok("listar_distribuciones", dataset_id="abc-1")
    assert data["publicador"] == "EA0042823" and data["organismo"] == "Instituto Nacional de Estadística"


async def test_text_the_index_cannot_express_goes_to_the_api(sp):
    api, fake = sp
    api.on("/catalog/dataset/title/", page([dataset("x-1")]))
    data = await ok("buscar_datasets", texto="(I+D+i)")
    assert [r["id"] for r in data["resultados"]] == ["x-1"] and data["consulta"]["busca_en"] == "título"
    assert "dos letras" in data["nota_busqueda"] and fake.count_kind("page") == 0


def test_same_field_mode_puts_all_words_in_one_literal():
    search = sparql.prepare_text("servicio web wms")
    plan = sparql.plan_search(search=search, same_field=True)
    assert plan.where.count("bif:contains") == 3 and plan.where.count(" AND ") == 6
    assert plan.order_key == "MAX(?r0)"
    # Las palabras vacías inglesas se ignoran como las castellanas.
    assert sparql.prepare_text("air quality of the city").words == ["air", "quality", "city"]


async def test_slow_cross_field_search_is_retried_in_a_single_field(sp, monkeypatch):
    api, fake = sp
    monkeypatch.setattr(config, "SPARQL_CROSS_FIELD_TIMEOUT", 0.2)
    inner = api.routes[0][1]

    async def slow(request):
        if "?t1" in request.url.params["query"]:  # una condición por palabra: campos distintos
            await asyncio.sleep(1)
        return inner(request)

    api.on("/virtuoso/sparql", slow)
    data = await ok("buscar_datasets", texto="servicio web", por_pagina=2)
    assert "todas las palabras en un mismo campo" in data["consulta"]["coincidencia"]
    assert data["total"] == 3 and "nota_busqueda" not in data
    quick = await ok("buscar_datasets", texto="servicio", por_pagina=2)
    assert "coincidencia" not in quick["consulta"]


async def test_cross_field_errors_other_than_slowness_go_to_the_api(sp):
    api, fake = sp
    fake.fail["page"] = lambda: httpx.Response(400, text="syntax error")
    api.on("/catalog/dataset/title/", page([dataset("x-1")]))
    data = await ok("buscar_datasets", texto="servicio web")
    assert "nota_busqueda" in data and "coincidencia" not in data["consulta"]
    assert fake.count_kind("page") == 1  # no se reintenta en el mismo campo
