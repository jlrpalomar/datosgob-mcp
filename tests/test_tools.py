import asyncio
import json
from datetime import date

import httpx
import pytest
from mcp import Client

from conftest import THEMES, dataset, distribution, page
from datosgob_mcp import config, query, tools
from datosgob_mcp.tools import mcp

pytestmark = pytest.mark.anyio

HTML_500 = httpx.Response(500, content=b"<html>" + b"x" * 200_000)
ORG = "http://datos.gob.es/recurso/sector-publico/org/Organismo/"
NTI = "http://datos.gob.es/kos/sector-publico/sector/"
BY_DATE = 'DESC(IF(bound(?mod) && str(?mod) < "2026-12-14", str(?mod), "0")) ?item'


@pytest.fixture
def fixed_today(monkeypatch):
    monkeypatch.setattr(tools.normalize, "today_local", lambda: date(2026, 12, 13))


async def call(name: str, **arguments):
    async with Client(mcp) as client:
        result = await client.call_tool(name, arguments)
    text = result.content[0].text
    assert result.structured_content is None
    return result.is_error, text


async def ok(name: str, **arguments) -> dict:
    is_error, text = await call(name, **arguments)
    assert not is_error, text
    assert "\n" not in text, "la salida debe ser JSON compacto en una línea"
    assert len(text) <= config.MAX_OUTPUT_CHARS
    return json.loads(text)


async def error(name: str, **arguments) -> str:
    is_error, text = await call(name, **arguments)
    assert is_error, text
    return text


async def test_server_exposes_six_read_only_tools_and_short_instructions():
    async with Client(mcp) as client:
        listed = (await client.list_tools()).tools
        instructions = client.instructions
    assert sorted(t.name for t in listed) == ["buscar_boja", "buscar_datasets", "buscar_organismos", "listar_distribuciones", "listar_tematicas", "obtener_dataset"]
    for tool in listed:
        assert tool.annotations.read_only_hint is True
        assert tool.output_schema is None
        assert len(tool.description) < 2000
    assert instructions and len(instructions) < 4096
    assert "NO oficial" in instructions and "INE" in instructions


# --- buscar_datasets ----------------------------------------------------------


async def test_search_returns_compact_cards(api):
    api.on("/catalog/dataset/title/", page([dataset("a-1"), dataset("b-2", theme=["x", "http://datos.gob.es/kos/sector-publico/sector/salud"])], has_next=True))
    data = await ok("buscar_datasets", texto="Calidad del aire", por_pagina=2)
    assert [r["id"] for r in data["resultados"]] == ["a-1", "b-2"]
    assert data["resultados"][0] == {
        "id": "a-1", "titulo": "Calidad del aire", "descripcion": "Descripción de prueba",
        "publicador": "L01280796", "tematicas": ["medio-ambiente"],
        "modificado": "2026-12-04T07:46:25+01:00", "url": "https://datos.gob.es/catalogo/a-1",
    }
    assert data["resultados"][1]["tematicas"] == ["salud"]
    assert data["consulta"] == {"texto": "Calidad del aire", "busca_en": "título"}
    assert data["hay_mas"] is True and data["pagina"] == 0 and "datos.gob.es" in data["fuente"]
    assert "nota" not in data
    request = api.last("/catalog/dataset/title/")
    # La palabra más larga va en la ruta y la otra en el filtro.
    assert request.url.path.endswith("/title/" + query.to_regex("calidad") + ".json")
    assert request.url.params["_where"] == (
        "?item <http://purl.org/dc/terms/title> ?titulo "
        f'FILTER(regex(str(?titulo),"{query.whole_word(query.to_regex("aire"))}","i"))'
    )
    assert request.url.params["_view"] == "basic"
    assert request.url.params["_properties"] == "title,description,publisher,theme,modified"
    assert "_orderBy" not in request.url.params and "_sort" not in request.url.params


@pytest.mark.parametrize(
    "tool, arguments, fragment",
    [
        ("buscar_datasets", {"texto": "vivienda"}, "/catalog/dataset/title/"),
        ("listar_distribuciones", {"dataset_id": "abc-1"}, "/catalog/distribution/dataset/abc-1"),
    ],
)
async def test_pagination_reaches_the_api(api, tool, arguments, fragment):
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    api.on(fragment, page([dataset("x-1"), distribution()], has_next=True))
    data = await ok(tool, pagina=3, por_pagina=7, **arguments)
    assert data["pagina"] == 3 and data["por_pagina"] == 7
    request = api.last(fragment)
    assert request.url.params["_page"] == "3" and request.url.params["_pageSize"] == "7"


async def test_search_resolves_theme_by_label_and_uppercases_publisher(api):
    api.on("/catalog/dataset/theme/cultura-ocio", page([dataset()]))
    data = await ok("buscar_datasets", tematica="Cultura y Ocio", publicador="l01280796")
    assert data["consulta"] == {"tematica": "cultura-ocio", "publicador": "L01280796"}
    assert api.last("/catalog/dataset/theme/").url.params["_where"] == (
        "?item <http://purl.org/dc/terms/publisher> <http://datos.gob.es/recurso/sector-publico/org/Organismo/L01280796>"
    )


async def test_exact_phrase_travels_as_one_pattern(api):
    api.on("/catalog/dataset/title/", page([dataset()]))
    data = await ok("buscar_datasets", texto='"consumo de energía"', frase_exacta=True)
    # Se devuelve lo que realmente se ha buscado: sin las comillas.
    assert data["consulta"] == {"texto": "consumo de energía", "frase_exacta": True, "busca_en": "título"}
    request = api.last("/catalog/dataset/title/")
    assert request.url.path.endswith("/title/" + query.to_regex("consumo de energía") + ".json")
    assert "_where" not in request.url.params
    # Una palabra corta en un extremo de la frase casa como palabra completa.
    await ok("buscar_datasets", texto="calidad del aire", frase_exacta=True)
    anchored = query.whole_word(query.to_regex("calidad del aire"), start=False)
    assert api.last("/catalog/dataset/title/").url.path.endswith("/title/" + anchored + ".json")


async def test_format_and_dates_are_filters_that_combine_with_text(api, fixed_today):
    api.on("/catalog/dataset/title/", page([dataset()]))
    data = await ok("buscar_datasets", texto="vivienda", formato=".XLSX", modificado_desde="2026-01-01", modificado_hasta="2026-06-30")
    assert data["consulta"] == {
        "texto": "vivienda", "formato": "xlsx", "modificado_desde": "2026-01-01",
        "modificado_hasta": "2026-06-30", "orden": "fecha de modificación descendente", "busca_en": "título",
    }
    params = api.last("/catalog/dataset/title/").url.params
    stamp = "^^<http://www.w3.org/2001/XMLSchema#dateTime>"
    # Las fechas con hora se comparan como instantes, con el día en hora peninsular
    # (invierno +01:00, verano +02:00); las que solo son un día, como texto.
    assert params["_where"] == (
        query.dataset_format_filter("xlsx")
        + " . ?item <http://purl.org/dc/terms/modified> ?mod FILTER(IF(datatype(?mod) = <http://www.w3.org/2001/XMLSchema#date>, "
        + 'str(?mod) >= "2026-01-01" && str(?mod) <= "2026-06-30", '
        + f'?mod >= "2026-01-01T00:00:00+01:00"{stamp} && ?mod < "2026-07-01T00:00:00+02:00"{stamp}))'
    )
    assert params["_orderBy"] == BY_DATE
    assert not {"_sort", "min-modified"} & set(params)
    assert not [r for r in api.requests if "/format/" in r.url.path or "/modified/" in r.url.path]


async def test_format_alone_is_a_filter(api):
    api.on("/catalog/dataset.json", page([dataset()]))
    data = await ok("buscar_datasets", formato="csv")
    assert data["consulta"] == {"formato": "csv"} and "nota" not in data
    params = api.last("/catalog/dataset.json").url.params
    assert params["_where"] == query.dataset_format_filter("csv") and "_orderBy" not in params


async def test_upper_date_limit_alone_filters_and_sorts(api, fixed_today):
    api.on("/catalog/dataset.json", page([dataset()]))
    data = await ok("buscar_datasets", modificado_hasta="2020-01-01")
    assert data["consulta"] == {"modificado_hasta": "2020-01-01", "orden": "fecha de modificación descendente"}
    params = api.last("/catalog/dataset.json").url.params
    assert params["_orderBy"] == BY_DATE
    assert 'str(?mod) <= "2020-01-01"' in params["_where"] and '?mod < "2020-01-02T00:00:00+01:00"' in params["_where"]


async def test_recent_first_sorts_and_keeps_undated_datasets(api):
    api.on("/catalog/dataset/title/", page([dataset()]))
    plain = await ok("buscar_datasets", texto="vivienda")
    assert "orden" not in plain["consulta"] and "_orderBy" not in api.last("/title/").url.params
    recent = await ok("buscar_datasets", texto="vivienda", recientes_primero=True)
    assert recent["consulta"] == {"texto": "vivienda", "orden": "fecha de modificación descendente", "busca_en": "título"}
    params = api.last("/catalog/dataset/title/").url.params
    assert params["_where"] == "OPTIONAL { ?item <http://purl.org/dc/terms/modified> ?mod }"
    assert params["_orderBy"].startswith("DESC(IF(bound(?mod) && str(?mod) < ") and params["_orderBy"].endswith(" ?item")
    assert "_sort" not in params


async def test_echoed_text_is_normalised_and_bounded(api):
    padded = "calidad" + " \n\t" * 20_000 + "aire"
    data = await ok("buscar_datasets", texto=padded)
    assert data["consulta"]["texto"] == "calidad aire"


async def test_title_match_in_another_language_is_shown_and_documented(api):
    # La API casa cualquier idioma del título; se muestra el castellano, que puede no llevar la palabra.
    titles = [{"_value": "Refractive index of films", "_lang": "es"}, {"_value": "Índice refractivo de películas", "_lang": "en"}]
    api.on("/catalog/dataset/title/", page([dataset("ea-1", title=titles)]))
    data = await ok("buscar_datasets", texto="indice")
    assert [r["titulo"] for r in data["resultados"]] == ["Refractive index of films"]
    async with Client(mcp) as client:
        listed = {t.name: t for t in (await client.list_tools()).tools}
        instructions = client.instructions
    described = listed["buscar_datasets"].input_schema["properties"]["texto"]["description"]
    assert "todos sus idiomas" in described and "todos sus idiomas" in instructions


async def test_no_filters_lists_everything_and_says_so(api):
    api.on("/catalog/dataset.json", page([dataset()]))
    data = await ok("buscar_datasets")
    assert data["consulta"] == {} and len(data["resultados"]) == 1
    assert "Sin filtros" in data["nota"] and "modificado_desde" in data["nota"]
    # Un argumento con nombre equivocado se ignora en silencio: la nota es el único aviso.
    wrong = await ok("buscar_datasets", query="aire", theme="salud")
    assert wrong["consulta"] == {} and "revisa los nombres de los argumentos" in wrong["nota"]
    # Argumentos que existen pero no filtran nada.
    for arguments in ({"texto": "   "}, {"frase_exacta": True}):
        empty = await ok("buscar_datasets", **arguments)
        assert empty["consulta"] == {} and "Sin filtros" in empty["nota"], arguments
    # Un texto que tras quitar los signos no deja nada no se descarta en silencio.
    for arguments in ({"texto": '""', "frase_exacta": True}, {"texto": '"¿?"', "frase_exacta": True, "publicador": "L01280796"}):
        assert "al menos 2 letras" in await error("buscar_datasets", **arguments), arguments
    assert api.count("/publisher/") == 0
    recent = await ok("buscar_datasets", recientes_primero=True)
    assert recent["consulta"] == {"orden": "fecha de modificación descendente"} and "Sin filtros" in recent["nota"]
    filtered = await ok("buscar_datasets", publicador="EA0042823")
    assert "Sin filtros" not in filtered.get("nota", "")


async def test_has_more_is_false_when_page_is_not_full(api):
    api.on("/catalog/dataset/title/", page([dataset()], has_next=True))
    assert (await ok("buscar_datasets", texto="vivienda", por_pagina=5))["hay_mas"] is False


async def test_empty_search_explains_what_to_do(api):
    by_text = await ok("buscar_datasets", texto="zzzzz")
    assert by_text["resultados"] == []
    assert by_text["nota"] == "Sin resultados. La búsqueda solo mira el título: prueba menos palabras o sinónimos."
    # El consejo depende de los filtros usados: sin texto no se habla del título.
    by_format = (await ok("buscar_datasets", formato="csv"))["nota"]
    assert "título" not in by_format and "prueba sin 'formato'" in by_format and "quitar" not in by_format
    assert (await ok("buscar_datasets", publicador="EA0042823"))["nota"] == "Sin resultados. Prueba a quitar algún filtro."
    both = (await ok("buscar_datasets", texto="zzzzz", formato="csv"))["nota"]
    assert "título" in both and "prueba sin 'formato'" in both and both.endswith("Prueba a quitar algún filtro.")
    later = await ok("buscar_datasets", texto="zzzzz", pagina=3)
    assert "No hay más resultados" in later["nota"]


async def test_garbage_items_are_skipped_not_fatal(api):
    api.on("/catalog/dataset/title/", page([None, "texto", {"sin": "about"}, dataset("ok-1"), 7]))
    assert [r["id"] for r in (await ok("buscar_datasets", texto="vivienda"))["resultados"]] == ["ok-1"]


@pytest.mark.parametrize(
    "arguments, expected",
    [
        ({"texto": "a"}, "al menos 2"),
        ({"tematica": "inventada"}, "Valores válidos"),
        ({"publicador": "x y"}, "Código de publicador"),
        ({"formato": "text/csv"}, "Formato no válido"),
        ({"modificado_desde": "ayer"}, "AAAA-MM-DD"),
        ({"modificado_desde": "2026-02-01", "modificado_hasta": "2026-01-01"}, "no puede ser posterior"),
        ({"texto": "aire", "por_pagina": 500}, "por_pagina"),
        ({"texto": "aire", "pagina": -1}, "pagina"),
    ],
)
async def test_invalid_input_is_explained_without_calling_the_api(api, arguments, expected):
    message = await error("buscar_datasets", **arguments)
    assert expected in message
    assert not api.count("/catalog/")


async def test_api_failure_is_reported_briefly_with_a_hint_only_when_it_applies(api):
    api.on("/catalog/dataset/", HTML_500)
    with_text = await error("buscar_datasets", texto="vivienda")
    assert "HTTP 500" in with_text and len(with_text) < 400 and "<html" not in with_text
    assert "simplifica 'texto'" in with_text
    # Sin texto de búsqueda no tiene sentido pedir que se simplifique.
    for message in (await error("buscar_datasets", tematica="salud"), await error("obtener_dataset", dataset_id="abc-1")):
        assert "HTTP 500" in message and "texto" not in message
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    api.on("/catalog/distribution/", HTML_500)
    files = await error("listar_distribuciones", dataset_id="abc-1")
    assert "HTTP 500" in files and "texto" not in files and "Error interno" not in files


@pytest.mark.parametrize("status, hinted", [(400, True), (414, True), (500, True), (403, False), (404, False), (429, False)])
async def test_simplify_hint_depends_on_the_kind_of_failure(api, status, hinted):
    api.on("/catalog/dataset/", httpx.Response(status, content=b"<html>"))
    message = await error("buscar_datasets", texto="vivienda")
    assert f"HTTP {status}" in message and ("simplifica 'texto'" in message) is hinted


async def test_slow_query_advice_only_where_there_is_something_to_narrow(api):
    def slow(request):
        raise httpx.ReadTimeout("lento", request=request)

    api.on("/catalog/", slow)
    search = await error("buscar_datasets", formato="csv", recientes_primero=True)
    assert "tardó demasiado" in search and "combina menos filtros" in search
    assert api.count("/catalog/") == 1, "una consulta lenta no se reintenta"
    for tool in ("obtener_dataset", "listar_distribuciones"):
        message = await error(tool, dataset_id="abc-1")
        assert "tardó demasiado" in message and "filtros" not in message and "palabras" not in message


async def test_search_output_respects_size_cap(api, monkeypatch):
    monkeypatch.setattr(config, "MAX_OUTPUT_CHARS", 2500)
    api.on("/catalog/dataset/title/", page([dataset(f"d-{i}", description=[{"_value": "y" * 400, "_lang": "es"}]) for i in range(25)], has_next=False))
    is_error, text = await call("buscar_datasets", texto="vivienda", por_pagina=25)
    data = json.loads(text)
    assert not is_error and len(text) <= 2500
    assert 0 < len(data["resultados"]) < 25 and data["hay_mas"] is True
    assert "por_pagina" in data["truncado"]


async def test_unexpected_internal_error_is_wrapped(api, monkeypatch):
    def broken(item):
        raise RuntimeError("detalle interno")

    monkeypatch.setattr("datosgob_mcp.normalize.dataset_summary", broken)
    api.on("/catalog/dataset/title/", page([dataset()]))
    message = await error("buscar_datasets", texto="vivienda")
    assert "Error interno inesperado (RuntimeError)" in message and "detalle interno" not in message


# --- listar_tematicas ---------------------------------------------------------


async def test_themes_are_listed_and_cached(api):
    first = await ok("listar_tematicas")
    await ok("listar_tematicas")
    assert first["tematicas"] == [
        {"id": "cultura-ocio", "nombre": "Cultura y ocio"},
        {"id": "medio-ambiente", "nombre": "Medio ambiente"},
        {"id": "salud", "nombre": "Salud"},
    ]
    assert first["total"] == 3
    assert api.count("/nti/public-sector") == 1


# --- obtener_dataset ----------------------------------------------------------

FULL = dict(
    keyword=[{"_value": "aire", "_lang": "es"}, {"_value": "air", "_lang": "en"}],
    issued="jue, 09 abr 2015",
    language=["http://publications.europa.eu/resource/authority/language/SPA"],
    spatial=[
        "http://datos.gob.es/recurso/sector-publico/territorio/Provincia/Madrid",
        "http://publications.europa.eu/resource/authority/place/ESP_BCN",
        "https://datos.madrid.es/bnode/N9",
    ],
    license="https://datos.madrid.es/bnode/N1",
    identifier="https://datos.madrid.es/dataset/1",
    accrualPeriodicity={"_about": "x/Frequency", "value": {"_about": "x/D", "days": 30.0}},
    theme=["http://datos.gob.es/kos/sector-publico/sector/salud", "http://publications.europa.eu/resource/authority/data-theme/HEAL"],
)


async def test_dataset_detail(api):
    api.on("/catalog/distribution/dataset/abc-1", page([distribution(f"f{i}.csv") for i in range(6)], has_next=True))
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1", **FULL)]))
    data = await ok("obtener_dataset", dataset_id="https://datos.gob.es/catalogo/abc-1")
    assert data == {
        "id": "abc-1",
        "url": "https://datos.gob.es/catalogo/abc-1",
        "titulo": "Calidad del aire",
        "descripcion": "Descripción de prueba",
        "publicador": {"codigo": "L01280796", "uri": "http://datos.gob.es/recurso/sector-publico/org/Organismo/L01280796"},
        "tematicas": [{"id": "salud", "nombre": "Salud"}],
        "palabras_clave": ["aire", "air"],
        "publicado": "2015-04-09",
        "modificado": "2026-12-04T07:46:25+01:00",
        "frecuencia_actualizacion": "cada 30 días",
        "idiomas": ["SPA"],
        "ambito_geografico": ["Provincia/Madrid", "place/ESP_BCN"],
        "licencia": None,
        "identificador_origen": "https://datos.madrid.es/dataset/1",
        "otras_clasificaciones": ["http://publications.europa.eu/resource/authority/data-theme/HEAL"],
        "nota_licencia": data["nota_licencia"],
        "distribuciones_muestra": [
            {"titulo": f"f{i}.csv", "formato": "text/csv", "url_acceso": f"https://e.es/f{i}.csv"} for i in range(5)
        ],
        "hay_mas_distribuciones": True,
        "fuente": config.ATTRIBUTION,
    }
    assert "no consta" in data["nota_licencia"]
    detail_request = [r for r in api.requests if r.url.path.endswith("/catalog/dataset/abc-1.json")][-1]
    assert detail_request.url.params["_view"] == "basic", "nunca pedir la ficha completa (puede pesar >1 MB)"
    sample_request = api.last("/catalog/distribution/dataset/abc-1")
    assert sample_request.url.params["_pageSize"] == str(config.DETAIL_DISTRIBUTION_SAMPLE + 1)


async def test_dataset_with_exactly_the_sample_size_has_no_more_files(api):
    api.on("/catalog/distribution/dataset/abc-1", page([distribution(f"f{i}.csv") for i in range(5)], has_next=True))
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1", license="https://creativecommons.org/licenses/by/4.0/")]))
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert len(data["distribuciones_muestra"]) == 5 and data["hay_mas_distribuciones"] is False
    assert data["licencia"] == "https://creativecommons.org/licenses/by/4.0/" and "nota_licencia" not in data


async def test_long_lists_are_cut_with_their_total(api):
    many_places = [f"http://datos.gob.es/recurso/sector-publico/territorio/Provincia/P{i}" for i in range(90)]
    many_keywords = [{"_value": f"clave {i}", "_lang": "es"} for i in range(30)] + [{"_value": "k" * 500, "_lang": "es"}]
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1", spatial=many_places, keyword=many_keywords)]))
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert len(data["ambito_geografico"]) == config.MAX_TERRITORIES and data["ambito_geografico_total"] == 90
    assert len(data["palabras_clave"]) == config.MAX_KEYWORDS and data["palabras_clave_total"] == 31
    short = [f"http://datos.gob.es/recurso/sector-publico/territorio/Provincia/P{i}" for i in range(72)]
    api.on("/catalog/dataset/abc-2", page([dataset("abc-2", spatial=short, keyword=[{"_value": "k" * 500, "_lang": "es"}])]))
    whole = await ok("obtener_dataset", dataset_id="abc-2")
    assert len(whole["ambito_geografico"]) == 72 and "ambito_geografico_total" not in whole
    assert whole["palabras_clave"] == ["k" * 99 + "…"] and "palabras_clave_total" not in whole


async def test_dataset_detail_survives_distribution_failure(api):
    api.on("/catalog/distribution/dataset/abc-1", httpx.Response(500, content=b"<html>"))
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert data["distribuciones_muestra"] is None and "nota_distribuciones" in data
    assert "hay_mas_distribuciones" not in data


async def test_dataset_detail_survives_theme_failure(api):
    api.on("/nti/public-sector.json", httpx.Response(500, content=b"<html>"))
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert data["tematicas"] == [{"id": "medio-ambiente", "nombre": "medio-ambiente"}]
    # Tras un fallo, la ficha no vuelve a pedir las temáticas durante un rato...
    await ok("obtener_dataset", dataset_id="abc-1")
    assert api.count("/nti/public-sector") == 1
    # ...pero quien sí necesita la lista la pide y comunica el fallo.
    assert "HTTP 500" in await error("buscar_datasets", tematica="salud")
    assert "HTTP 500" in await error("listar_tematicas")
    assert api.count("/nti/public-sector") == 3


async def test_dataset_detail_retries_themes_after_a_while(api, monkeypatch):
    api.on("/nti/public-sector.json", httpx.Response(500, content=b"<html>"))
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    await ok("obtener_dataset", dataset_id="abc-1")
    monkeypatch.setattr(tools, "_themes_failed_at", tools._themes_failed_at - config.THEMES_RETRY_AFTER_SECONDS - 1)
    api.on("/nti/public-sector.json", THEMES)
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert api.count("/nti/public-sector") == 2
    assert data["tematicas"] == [{"id": "medio-ambiente", "nombre": "Medio ambiente"}]


async def test_dataset_detail_does_not_wait_for_slow_themes(api, monkeypatch):
    async def slow(request):
        await asyncio.sleep(30)
        return httpx.Response(500)

    monkeypatch.setattr(config, "THEMES_OPTIONAL_TIMEOUT", 0.05)
    api.on("/nti/public-sector.json", slow)
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    data = await asyncio.wait_for(ok("obtener_dataset", dataset_id="abc-1"), 5)
    assert data["tematicas"] == [{"id": "medio-ambiente", "nombre": "medio-ambiente"}]
    await asyncio.wait_for(ok("obtener_dataset", dataset_id="abc-1"), 5)
    assert api.count("/nti/public-sector") == 1


async def test_dataset_detail_uses_stale_themes_when_reload_fails(api, monkeypatch):
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    await ok("listar_tematicas")
    monkeypatch.setattr(tools, "_themes_loaded_at", -10 * config.THEMES_TTL_SECONDS)
    api.on("/nti/public-sector.json", httpx.Response(503, content=b"<html>"))
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert data["tematicas"] == [{"id": "medio-ambiente", "nombre": "Medio ambiente"}]


async def test_dataset_detail_main_call_failure_is_an_error(api):
    api.on("/catalog/dataset/abc-1", HTML_500)
    api.on("/catalog/distribution/dataset/abc-1", page([distribution()]))
    assert "HTTP 500" in await error("obtener_dataset", dataset_id="abc-1")


def _break(monkeypatch, fragment: str) -> None:
    """Hace que las peticiones a una ruta fallen con un error de programación."""
    real = tools._client.get_page

    async def get_page(path, **kwargs):
        if fragment in path:
            raise RuntimeError("detalle interno")
        return await real(path, **kwargs)

    monkeypatch.setattr(tools._client, "get_page", get_page)


async def test_programming_errors_in_concurrent_calls_are_not_hidden(api, monkeypatch):
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    api.on("/catalog/distribution/dataset/abc-1", page([distribution()]))
    wrapped = "Error interno inesperado (RuntimeError)"
    with monkeypatch.context() as patch:
        _break(patch, "/catalog/distribution/")
        assert wrapped in await error("obtener_dataset", dataset_id="abc-1")
    with monkeypatch.context() as patch:
        _break(patch, "/catalog/dataset/abc-1")
        assert wrapped in await error("listar_distribuciones", dataset_id="abc-1")
    with monkeypatch.context() as patch:
        async def broken():
            raise RuntimeError("detalle interno")

        patch.setattr(tools, "_load_themes", broken)
        assert wrapped in await error("obtener_dataset", dataset_id="abc-1")
    assert (await ok("obtener_dataset", dataset_id="abc-1"))["id"] == "abc-1"
    assert len((await ok("listar_distribuciones", dataset_id="abc-1"))["distribuciones"]) == 1


async def test_dataset_detail_title_language_and_future_date(api):
    api.on("/catalog/dataset/abc-1", page([dataset(
        "abc-1", title=[{"_value": "Guia de carrers", "_lang": "ca"}], modified="lun, 14 may 2999 00:00:00 GMT+0000",
    )]))
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert data["titulo"] == "Guia de carrers" and data["idioma_titulo"] == "ca"
    assert data["modificado"] == "2999-05-14" and "posterior a hoy" in data["aviso_fecha"]
    api.on("/catalog/dataset/abc-2", page([dataset("abc-2")]))
    plain = await ok("obtener_dataset", dataset_id="abc-2")
    assert "idioma_titulo" not in plain and "aviso_fecha" not in plain


@pytest.mark.parametrize(
    "duration, expected",
    [
        ({"months": 3.0}, "cada 3 meses"), ({"years": 1.0}, "cada 1 año"), ({"weeks": 2}, "cada 2 semanas"),
        ({"days": 1}, "cada 1 día"), ({"hours": 1.0}, "cada 1 hora"), ({"minutes": 15}, "cada 15 minutos"),
        ({"seconds": 30}, "cada 30 segundos"), ({"days": 0.5}, "cada 0.5 días"),
        # Valores absurdos del origen: sin frecuencia, pero sin perder la ficha.
        ({"days": 10**400}, None), ({"days": 1e300}, None), ({"days": float("inf")}, None),
        ({"days": float("nan")}, None), ({"days": -3}, None), ({"days": 0}, None),
        ({"days": True}, None), ({"days": "30"}, None), ({}, None),
    ],
)
async def test_dataset_detail_update_frequency(api, duration, expected):
    # La vista compacta solo devuelve la unidad si se pide por nombre: esta prueba
    # falla si el servidor deja de pedir alguna.
    periodicity = {"_about": "http://x/Frequency", "value": {"_about": "http://x/Duration", **duration}}
    body = json.dumps(page([dataset("abc-1", accrualPeriodicity=periodicity)]))  # json.dumps admite Infinity
    api.on("/catalog/dataset/abc-1", httpx.Response(200, content=body.encode()))
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert data["frecuencia_actualizacion"] == expected and data["id"] == "abc-1"


async def test_dataset_detail_bounds_every_field(api):
    big = "z" * 40_000
    lang = "http://publications.europa.eu/resource/authority/language/"
    api.on("/catalog/dataset/abc-1", page([dataset(
        "abc-1",
        title=[{"_value": "t" * 5000, "_lang": "c" * 300}],
        description=[{"_value": "d" * 50_000, "_lang": "es"}],
        publisher=[ORG + big, ORG + "L01280796"],
        theme=[NTI + "s" * 900, "http://vocab.example/" + big, "urn:tema:1"] + [f"http://vocab.example/tema/{i}" for i in range(40)],
        identifier="i" * 50_000,
        issued="x" * 5000,
        language=[lang + "L" * 900],
        keyword=[{"_value": "k" * 5000, "_lang": "es"}],
        license=["cc-by", "http://lic.example/" + big, "https://creativecommons.org/licenses/by/4.0/"],
        spatial=[
            "http://vocab.example/" + "a" * 100 + "/" + "p" * 300,
            "http://datos.gob.es/recurso/sector-publico/territorio/Provincia/Madrid",
            "https://datos.gob.es/recurso/sector-publico/territorio/Provincia/Madrid",
            "urn:lugar:1",
            "http://[mal-formada/x/y",
        ],
    )]))
    is_error, text = await call("obtener_dataset", dataset_id="abc-1")
    assert not is_error and len(text) < 5000
    data = json.loads(text)
    assert data["titulo"] == "t" * 299 + "…" and data["idioma_titulo"] == "c" * 20
    assert data["descripcion"] == "d" * 1999 + "…"
    assert data["publicador"] == {"codigo": "z" * 59 + "…", "uri": ORG + "L01280796"}
    assert data["tematicas"] == [{"id": "s" * 80, "nombre": "s" * 120}]
    assert data["palabras_clave"] == ["k" * 99 + "…"] and data["publicado"] == "x" * 59 + "…"
    assert data["identificador_origen"] == "i" * 300 and data["idiomas"] == ["L" * 40]
    assert data["licencia"] == "https://creativecommons.org/licenses/by/4.0/"
    assert data["ambito_geografico"] == [("a" * 100 + "/" + "p" * 300)[:119] + "…", "Provincia/Madrid", "http://[mal-formada/x/y"]
    assert data["otras_clasificaciones"] == [f"http://vocab.example/tema/{i}" for i in range(10)]


async def test_dataset_detail_respects_size_cap(api, monkeypatch):
    monkeypatch.setattr(config, "MAX_OUTPUT_CHARS", 3000)
    api.on("/catalog/distribution/dataset/abc-1", page([distribution(f"f{i}", accessURL="https://e.es/" + "u" * 900) for i in range(5)]))
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    is_error, text = await call("obtener_dataset", dataset_id="abc-1")
    data = json.loads(text)
    assert not is_error and len(text) <= 3000
    assert 1 <= len(data["distribuciones_muestra"]) < 5 and data["hay_mas_distribuciones"] is True
    assert "listar_distribuciones" in data["truncado"] and "hay_mas" not in data


async def test_unknown_dataset_is_a_clear_error(api):
    assert "No existe ningún dataset" in await error("obtener_dataset", dataset_id="no-existe")
    assert "no válido" in await error("obtener_dataset", dataset_id="../../x")


# --- listar_distribuciones ----------------------------------------------------


async def test_distributions_with_format_filter(api):
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    api.on("/catalog/distribution/dataset/abc-1", page([
        {"accessURL": "https://e.es/ficha", "downloadURL": "https://e.es/a.csv", "byteSize": "10", "format": "http://x/file-type/CSV", "title": [{"_value": "A", "_lang": "es"}]},
        {"accessURL": "https://e.es/b.csv", "byteSize": "9" * 400, "format": "http://x/file-type/CSV", "title": "B"},
        "basura",
    ]))
    data = await ok("listar_distribuciones", dataset_id="abc-1", formato="CSV")
    assert data == {
        "dataset_id": "abc-1", "url": "https://datos.gob.es/catalogo/abc-1",
        "publicador": "L01280796", "modificado": "2026-12-04T07:46:25+01:00",
        "formato": "csv", "pagina": 0, "por_pagina": 10,
        "distribuciones": [
            {"titulo": "A", "formato": "CSV", "url_acceso": "https://e.es/ficha", "url_descarga": "https://e.es/a.csv", "tamano_bytes": 10},
            {"titulo": "B", "formato": "CSV", "url_acceso": "https://e.es/b.csv"},
        ],
        "hay_mas": False,
        "fuente": config.ATTRIBUTION,
    }
    assert api.last("/catalog/distribution/dataset/").url.params["_where"] == query.distribution_format_filter("csv")
    info = [r for r in api.requests if r.url.path.endswith("/catalog/dataset/abc-1.json")][-1]
    assert info.url.params["_view"] == "basic" and info.url.params["_properties"] == "publisher,modified"


async def test_distributions_has_more_only_when_page_is_full(api):
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    api.on("/catalog/distribution/dataset/abc-1", page([distribution("a"), distribution("b")], has_next=True))
    assert (await ok("listar_distribuciones", dataset_id="abc-1", por_pagina=2))["hay_mas"] is True
    assert (await ok("listar_distribuciones", dataset_id="abc-1", por_pagina=3))["hay_mas"] is False
    assert "_where" not in api.last("/catalog/distribution/dataset/").url.params


async def test_no_distributions_distinguishes_missing_dataset(api):
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    assert "no tiene ficheros registrados" in (await ok("listar_distribuciones", dataset_id="abc-1"))["nota"]
    by_format = (await ok("listar_distribuciones", dataset_id="abc-1", formato="zip"))["nota"]
    assert "declarados como 'zip'" in by_format and "repite sin 'formato'" in by_format
    later = await ok("listar_distribuciones", dataset_id="abc-1", pagina=4)
    assert "No hay más ficheros" in later["nota"] and later["distribuciones"] == []
    # Un id inexistente es un error con cualquier combinación de argumentos.
    for extra in ({}, {"formato": "csv"}, {"pagina": 2}):
        assert "No existe ningún dataset" in await error("listar_distribuciones", dataset_id="no-existe", **extra)


async def test_files_without_a_dataset_record_are_still_listed(api):
    api.on("/catalog/distribution/dataset/abc-1", page([distribution("a.csv")]))
    data = await ok("listar_distribuciones", dataset_id="abc-1")
    assert len(data["distribuciones"]) == 1 and "publicador" not in data
    assert data["fuente"] == config.ATTRIBUTION_FILES_ONLY


async def test_malformed_text_from_the_catalogue_cannot_break_the_output(api):
    # Mitad suelta de un par sustituto: JSON la admite, pero no se puede codificar en UTF-8.
    raw = b'{"result":{"items":[{"accessURL":"https://e.es/f","title":"T\\ud800x \\udfff"}]}}'
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1", title=[{"_value": "A\ud800", "_lang": "es"}])]))
    api.on("/catalog/distribution/dataset/abc-1", httpx.Response(200, content=raw))
    is_error, text = await call("listar_distribuciones", dataset_id="abc-1")
    assert not is_error and text.encode("utf-8")
    assert json.loads(text)["distribuciones"][0]["titulo"] == "T\ufffdx \ufffd"
    is_error, text = await call("obtener_dataset", dataset_id="abc-1")
    assert not is_error and text.encode("utf-8") and json.loads(text)["titulo"] == "A\ufffd"


async def test_distributions_survive_failure_of_the_dataset_lookup(api):
    api.on("/catalog/dataset/abc-1", HTML_500)
    api.on("/catalog/distribution/dataset/abc-1", page([distribution("a.csv")]))
    data = await ok("listar_distribuciones", dataset_id="abc-1")
    assert len(data["distribuciones"]) == 1 and "publicador" not in data and "modificado" not in data
    assert data["fuente"] == config.ATTRIBUTION_FILES_ONLY and "obtener_dataset" in data["fuente"]
    api.on("/catalog/distribution/dataset/abc-1", page([]))
    assert "no se pudo comprobar" in (await ok("listar_distribuciones", dataset_id="abc-1"))["nota"]


async def test_distributions_output_respects_size_cap_with_long_links(api):
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    long_links = [distribution(f"f{i}", accessURL="https://e.es/" + "u" * 1900, downloadURL="https://e.es/" + "d" * 1900) for i in range(25)]
    api.on("/catalog/distribution/dataset/abc-1", page(long_links))
    data = await ok("listar_distribuciones", dataset_id="abc-1", por_pagina=25)
    assert 1 <= len(data["distribuciones"]) < 25 and data["hay_mas"] is True and "por_pagina" in data["truncado"]
    assert all(d["url_acceso"] == "https://e.es/" + "u" * 1900 for d in data["distribuciones"]), "una URL nunca se recorta"


async def test_render_refuses_rather_than_exceed_the_cap(monkeypatch):
    assert tools._render({"a": 1}) == '{"a":1}'
    monkeypatch.setattr(config, "MAX_OUTPUT_CHARS", 300)
    too_big = pytest.raises(tools.ApiError, match="demasiado grande")
    with too_big:
        tools._render({"resultados": [{"x": "y" * 500}], "hay_mas": False}, "resultados")
    with too_big:  # sin lista que recortar
        tools._render({"tematicas": "y" * 500})
    with too_big:  # la clave de la lista existe pero no es una lista
        tools._render({"distribuciones_muestra": None, "descripcion": "y" * 500}, "distribuciones_muestra")
    one = tools._render({"resultados": [{"x": "y" * 100}] * 3, "hay_mas": False}, "resultados")
    assert len(one) <= 300 and one.count('"x"') == 1 and '"hay_mas":true' in one


# --- Añadidos de la verificación final ---------------------------------------


def test_render_drops_items_from_the_end(monkeypatch):
    monkeypatch.setattr(config, "MAX_OUTPUT_CHARS", 400)
    payload = {"resultados": [{"id": i, "x": "y" * 100} for i in range(5)], "hay_mas": False}
    kept = json.loads(tools._render(payload, "resultados"))["resultados"]
    assert 0 < len(kept) < 5 and [item["id"] for item in kept] == list(range(len(kept)))


@pytest.mark.parametrize(
    "uri, expected",
    [
        ("http://publications.europa.eu/resource/authority/frequency/ANNUAL", "ANNUAL"),
        ("http://publications.europa.eu/resource/authority/frequency/UNKNOWN", None),
        ("http://publications.europa.eu/resource/authority/frequency/OTHER", None),
        ("http://publications.europa.eu/resource/authority/frequency/OP_DATPRO", None),
        ("https://datos.gob.es/catalogo/abc-1/Frequency", None),
    ],
)
async def test_dataset_detail_update_frequency_from_a_vocabulary_uri(api, uri, expected):
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1", accrualPeriodicity=uri)]))
    assert (await ok("obtener_dataset", dataset_id="abc-1"))["frecuencia_actualizacion"] == expected


async def test_stale_theme_names_are_kept_while_the_reload_is_not_retried(api, monkeypatch):
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    await ok("listar_tematicas")
    monkeypatch.setattr(tools, "_themes_loaded_at", -10 * config.THEMES_TTL_SECONDS)
    api.on("/nti/public-sector.json", httpx.Response(500, content=b"<html>"))
    await ok("obtener_dataset", dataset_id="abc-1")
    asked = api.count("/nti/public-sector")
    assert asked == 2, "caducada la lista, la ficha intenta recargarla una vez"
    again = await ok("obtener_dataset", dataset_id="abc-1")
    assert api.count("/nti/public-sector") == asked, "tras un fallo no se reintenta durante un rato"
    assert again["tematicas"] == [{"id": "medio-ambiente", "nombre": "Medio ambiente"}]


async def test_the_whole_theme_list_is_loaded_although_the_api_pages_by_ten(api):
    themes = [{"_about": NTI + f"tema-{i:02d}", "prefLabel": f"Tema {i:02d}"} for i in range(22)]

    def paged(request):
        # Como la API real: sin _pageSize solo da 10 elementos por página.
        size = int(request.url.params.get("_pageSize", "10"))
        start = int(request.url.params.get("_page", "0")) * size
        return httpx.Response(200, json=page(themes[start:start + size], has_next=start + size < len(themes)))

    api.on("/nti/public-sector.json", paged)
    data = await ok("listar_tematicas")
    assert data["total"] == 22 and [t["id"] for t in data["tematicas"]] == [f"tema-{i:02d}" for i in range(22)]
    assert (await ok("buscar_datasets", tematica="Tema 21"))["consulta"] == {"tematica": "tema-21"}


async def test_dataset_detail_bounds_the_number_of_themes_and_languages(api):
    lang = "http://publications.europa.eu/resource/authority/language/"
    api.on("/catalog/dataset/abc-1", page([dataset(
        "abc-1", theme=[NTI + f"tema-{i}" for i in range(40)], language=[lang + f"L{i}" for i in range(40)],
    )]))
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert [t["id"] for t in data["tematicas"]] == [f"tema-{i}" for i in range(25)]
    assert data["idiomas"] == [f"L{i}" for i in range(10)]


async def test_distribution_list_bounds_the_publisher_code(api):
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1", publisher=ORG + "z" * 4000)]))
    api.on("/catalog/distribution/dataset/abc-1", page([distribution()]))
    data = await ok("listar_distribuciones", dataset_id="abc-1")
    assert data["publicador"] == "z" * 59 + "…"


async def test_unknown_theme_error_is_bounded(api):
    message = await error("buscar_datasets", tematica="x" * 50_000)
    assert "no reconocida" in message and len(message) < 400


@pytest.mark.parametrize(
    "arguments, expected",
    [({"texto": "aire", "por_pagina": 0}, "por_pagina"), ({"texto": "aire", "pagina": 10_001}, "demasiado alta")],
)
async def test_page_limits_are_checked_at_their_edges(api, arguments, expected):
    assert expected in await error("buscar_datasets", **arguments)
    assert not api.count("/catalog/")


async def test_page_limits_accept_their_edges(api):
    data = await ok("buscar_datasets", texto="aire", pagina=10_000, por_pagina=config.MAX_PAGE_SIZE)
    assert data["pagina"] == 10_000 and data["por_pagina"] == config.MAX_PAGE_SIZE
    assert (await ok("buscar_datasets", texto="aire", por_pagina=1))["por_pagina"] == 1


async def test_an_empty_second_page_says_there_is_nothing_else(api):
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    assert "No hay más resultados" in (await ok("buscar_datasets", texto="zzzzz", pagina=1))["nota"]
    assert "No hay más ficheros" in (await ok("listar_distribuciones", dataset_id="abc-1", pagina=1))["nota"]


async def test_totals_are_given_only_when_a_list_is_cut(api):
    place = "http://datos.gob.es/recurso/sector-publico/territorio/Provincia/"
    places = [place + f"P{i}" for i in range(config.MAX_TERRITORIES)]
    keywords = [{"_value": f"clave {i}", "_lang": "es"} for i in range(config.MAX_KEYWORDS)]
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1", spatial=places, keyword=keywords)]))
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert len(data["ambito_geografico"]) == config.MAX_TERRITORIES and "ambito_geografico_total" not in data
    assert len(data["palabras_clave"]) == config.MAX_KEYWORDS and "palabras_clave_total" not in data


async def test_empty_theme_list_is_an_error(api):
    api.on("/nti/public-sector.json", page([]))
    assert "no devolvió la lista de temáticas" in await error("listar_tematicas")


async def test_dataset_detail_survives_a_slow_file_list(api):
    def slow(request):
        raise httpx.ReadTimeout("lento", request=request)

    api.on("/catalog/distribution/dataset/abc-1", slow)
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert data["id"] == "abc-1" and data["distribuciones_muestra"] is None
    assert "listar_distribuciones" in data["nota_distribuciones"]
    assert api.count("/catalog/distribution/") == 1, "una consulta lenta no se reintenta"


# --- Pruebas añadidas en la verificación final ---


def _paged(items):
    """Manejador que pagina de verdad: desplazamiento = _page * _pageSize, 'next' si la página va llena."""

    def handler(request):
        size, number = int(request.url.params["_pageSize"]), int(request.url.params["_page"])
        chunk = items[number * size:(number + 1) * size]
        return httpx.Response(200, json=page(chunk, has_next=len(chunk) == size))

    return handler


@pytest.mark.parametrize("total, por_pagina, pagina, shown, more", [
    (10, 10, 0, 10, False),   # última página exactamente llena: la API manda 'next' igualmente
    (11, 10, 0, 10, True),
    (20, 10, 1, 10, False),
    (21, 10, 1, 10, True),
    (7, 10, 0, 7, False),
])
async def test_has_more_is_exact_on_a_full_last_page(api, total, por_pagina, pagina, shown, more):
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    api.on("/catalog/distribution/dataset/abc-1", _paged([distribution(f"f{i}") for i in range(total)]))
    files = await ok("listar_distribuciones", dataset_id="abc-1", por_pagina=por_pagina, pagina=pagina)
    assert len(files["distribuciones"]) == shown and files["hay_mas"] is more
    api.on("/catalog/dataset/title/", _paged([dataset(f"d-{i}") for i in range(total)]))
    found = await ok("buscar_datasets", texto="vivienda", formato="csv", por_pagina=por_pagina, pagina=pagina)
    assert len(found["resultados"]) == shown and found["hay_mas"] is more
    if shown == por_pagina:
        # La comprobación pide solo el elemento siguiente, con los mismos filtros.
        probe, main = api.requests[-1], api.requests[-2]
        assert probe.url.params["_pageSize"] == "1" and probe.url.params["_page"] == str((pagina + 1) * por_pagina)
        assert probe.url.path == main.url.path and probe.url.params["_where"] == main.url.params["_where"]
        # Con orden por fecha, la comprobación va sin él: que quede algo no depende del orden.
        sorted_search = await ok("buscar_datasets", texto="vivienda", recientes_primero=True, por_pagina=por_pagina, pagina=pagina)
        probe, main = api.requests[-1], api.requests[-2]
        assert sorted_search["hay_mas"] is more and probe.url.params["_pageSize"] == "1"
        assert "_orderBy" in main.url.params and "_orderBy" not in probe.url.params
        assert probe.url.params["_where"] == main.url.params["_where"]


async def test_has_more_stays_true_when_the_check_fails_or_is_slow(api, monkeypatch):
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    full = page([distribution("a"), distribution("b")], has_next=True)

    def failing(request):
        return httpx.Response(500) if request.url.params["_pageSize"] == "1" else httpx.Response(200, json=full)

    api.on("/catalog/distribution/dataset/abc-1", failing)
    assert (await ok("listar_distribuciones", dataset_id="abc-1", por_pagina=2))["hay_mas"] is True

    async def slow(request):
        if request.url.params["_pageSize"] == "1":
            await asyncio.sleep(30)
        return httpx.Response(200, json=full)

    monkeypatch.setattr(config, "HAS_MORE_PROBE_TIMEOUT", 0.05)
    api.on("/catalog/distribution/dataset/abc-1", slow)
    data = await asyncio.wait_for(ok("listar_distribuciones", dataset_id="abc-1", por_pagina=2), 5)
    assert data["hay_mas"] is True and len(data["distribuciones"]) == 2


async def test_absurdly_nested_theme_answer_does_not_break_the_detail(api):
    api.on("/nti/public-sector.json", httpx.Response(200, content=b'{"result":{"items":' + b"[" * 200_000 + b"]" * 200_000 + b"}}"))
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert data["tematicas"] == [{"id": "medio-ambiente", "nombre": "medio-ambiente"}]
    assert "no es JSON" in await error("listar_tematicas")


async def test_theme_lookup_that_never_left_the_queue_is_not_a_failure(api, monkeypatch):
    async def slow(request):
        await asyncio.sleep(0.6)
        return httpx.Response(200, json=page([dataset("s-1")]))

    monkeypatch.setattr(config, "THEMES_OPTIONAL_TIMEOUT", 0.1)
    api.on("/catalog/dataset/title/", slow)
    api.on("/catalog/dataset/abc-1", page([dataset("abc-1")]))
    searches = [asyncio.ensure_future(ok("buscar_datasets", texto=f"palabra{i}")) for i in range(config.MAX_CONCURRENCY)]
    await asyncio.sleep(0.1)
    busy = await ok("obtener_dataset", dataset_id="abc-1")
    assert busy["tematicas"] == [{"id": "medio-ambiente", "nombre": "medio-ambiente"}]
    assert api.count("/nti/public-sector") == 0
    await asyncio.gather(*searches)
    # El portal nunca llegó a fallar: la siguiente ficha vuelve a pedir los nombres.
    idle = await ok("obtener_dataset", dataset_id="abc-1")
    assert idle["tematicas"] == [{"id": "medio-ambiente", "nombre": "Medio ambiente"}]
    assert api.count("/nti/public-sector") == 1


@pytest.mark.parametrize("char", ['"', "\\"])
async def test_dataset_detail_fits_even_when_every_character_is_escaped(api, char):
    api.on("/catalog/dataset/abc-1", page([dataset(
        "abc-1",
        title=[{"_value": char * 400, "_lang": "es"}],
        description=[{"_value": char * 2500, "_lang": "es"}],
        theme=[NTI + f"t{i}" + char * 100 for i in range(30)] + [f"http://v.example/{i}/" + char * 470 for i in range(12)],
        keyword=[{"_value": f"k{i}" + char * 120, "_lang": "es"} for i in range(30)],
        spatial=[f"http://v.example/terr/{i}" + char * 130 for i in range(90)],
        license="http://lic.example/" + char * 470,
        identifier=char * 400,
    )]))
    api.on("/catalog/distribution/dataset/abc-1", page([distribution(f"f{i}") for i in range(6)]))
    data = await ok("obtener_dataset", dataset_id="abc-1")
    assert data["titulo"].startswith(char) and len(data["distribuciones_muestra"]) == 1
    assert len(data["ambito_geografico"]) < 80 and data["ambito_geografico_total"] == 90
    assert "truncado" in data


async def test_theme_labels_are_bounded_and_the_last_resort_error_is_neutral(api, monkeypatch):
    api.on("/nti/public-sector.json", page([{"_about": NTI + f"tema-{i}", "prefLabel": "a" * 2000} for i in range(22)]))
    listed = await ok("listar_tematicas")
    assert listed["total"] == 22 and all(len(t["nombre"]) == 120 for t in listed["tematicas"])
    monkeypatch.setattr(config, "MAX_OUTPUT_CHARS", 300)
    message = await error("listar_tematicas")
    assert "demasiado grande" in message and "por página" not in message and "consulta" not in message


async def test_page_of_unusable_items_is_not_reported_as_no_results(api):
    api.on("/catalog/dataset/title/", page([{"title": "sin about"}] * 10, has_next=True))
    data = await ok("buscar_datasets", texto="vivienda")
    assert data["resultados"] == [] and data["hay_mas"] is True
    assert "Sin resultados" not in data["nota"] and "página siguiente" in data["nota"]
    api.on("/catalog/dataset/title/", page([{"title": "sin about"}] * 3))
    last = await ok("buscar_datasets", texto="vivienda")
    assert last["hay_mas"] is False and "no se pudo interpretar" in last["nota"] and "siguiente" not in last["nota"]


async def test_past_the_end_of_the_whole_catalogue_says_there_is_nothing_else(api):
    data = await ok("buscar_datasets", pagina=9000)
    assert data["resultados"] == [] and data["nota"] == "No hay más resultados en esta página; ya has visto todos."
