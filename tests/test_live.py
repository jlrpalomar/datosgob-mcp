"""Comprobación de contrato contra la API real de datos.gob.es.

No se ejecuta por defecto. Para lanzarla:  DATOSGOB_LIVE=1 uv run pytest tests/test_live.py
Hace unas decenas de peticiones pequeñas. Si falla, es probable que la API haya cambiado
(buena parte de los filtros usan parámetros que funcionan pero no están documentados).
"""

from __future__ import annotations

import json
from datetime import date
import os
import re

import pytest
from mcp import Client

from datosgob_mcp import normalize, tools
from datosgob_mcp.client import DatosGobClient
from datosgob_mcp.tools import mcp

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("DATOSGOB_LIVE") != "1", reason="define DATOSGOB_LIVE=1 para probar contra la API real"),
]

WORD = "a-z0-9áàéèíïóòúüñç·"


@pytest.fixture(autouse=True)
def real_client(request):
    # Las pruebas de la vía API (solo título) la fuerzan; las de SPARQL llevan 'sparql' en el nombre.
    tools.set_client(DatosGobClient(), use_sparql="sparql" in request.node.name)
    tools.set_boja_client(tools.boja.BojaClient())


async def ok(name: str, **arguments) -> dict:
    async with Client(mcp) as client:
        result = await client.call_tool(name, arguments)
    text = result.content[0].text
    assert not result.is_error, text
    assert len(text) < 30_000
    return json.loads(text)


def days(data: dict) -> list[str]:
    return [(r["modificado"] or "")[:10] for r in data["resultados"]]


async def test_themes():
    data = await ok("listar_tematicas")
    ids = {t["id"] for t in data["tematicas"]}
    assert {"salud", "medio-ambiente", "empleo"} <= ids and 15 <= len(ids) <= 40


async def test_search_by_words_in_any_order_and_without_accents():
    data = await ok("buscar_datasets", texto="aire calidad", por_pagina=5)
    assert len(data["resultados"]) == 5 and data["hay_mas"] is True
    for result in data["resultados"]:
        assert result["id"] and result["url"].startswith("https://datos.gob.es/catalogo/")
    accents = await ok("buscar_datasets", texto="poblacion", por_pagina=3)
    assert accents["resultados"], "la búsqueda sin tilde debe encontrar 'población'"


async def test_short_words_match_whole_words_only():
    acronym = await ok("buscar_datasets", texto="IVA", por_pagina=25)
    assert len(acronym["resultados"]) >= 5
    for result in acronym["resultados"]:
        assert re.search(rf"(^|[^{WORD}])iva(s|es)?($|[^{WORD}])", result["titulo"], re.IGNORECASE), result["titulo"]
    plural = await ok("buscar_datasets", texto="ruta senderismo", por_pagina=10)
    assert plural["resultados"], "una palabra corta admite su plural ('rutas')"
    for result in plural["resultados"]:
        assert re.search(rf"(^|[^{WORD}])rutas?($|[^{WORD}])", result["titulo"], re.IGNORECASE), result["titulo"]


async def test_case_and_signs_do_not_change_what_is_searched():
    upper = await ok("buscar_datasets", texto="PYME", por_pagina=10)
    lower = await ok("buscar_datasets", texto="pyme", por_pagina=10)
    assert upper["resultados"], "una sigla en mayúsculas admite su plural ('pymes')"
    assert [r["id"] for r in upper["resultados"]] == [r["id"] for r in lower["resultados"]]
    # Un signo separa palabras, no hace de comodín: '50%' no debe encontrar '500'.
    percent = await ok("buscar_datasets", texto="50%", por_pagina=25)
    assert percent["resultados"]
    for result in percent["resultados"]:
        assert re.search(rf"(^|[^{WORD}])50($|[^{WORD}])", result["titulo"], re.IGNORECASE), result["titulo"]


async def test_comma_separates_words_and_punt_volat_is_part_of_a_word():
    spaced = await ok("buscar_datasets", texto="calidad aire", por_pagina=5)
    glued = await ok("buscar_datasets", texto="calidad,aire", por_pagina=5)
    assert spaced["resultados"] and [r["id"] for r in glued["resultados"]] == [r["id"] for r in spaced["resultados"]]
    # 'sol' no debe encontrar los títulos en catalán con 'sol·licituds'.
    sol = await ok("buscar_datasets", texto="sol", publicador="A09002970", por_pagina=25)
    assert sol["resultados"] and not [r["id"] for r in sol["resultados"] if "solicit" in r["id"]]


async def test_has_more_is_exact_when_the_last_page_is_full():
    target = "l01280796-covid-19-calidad-del-aire-datos-diarios"
    everything = await ok("listar_distribuciones", dataset_id=target, por_pagina=25)
    total = len(everything["distribuciones"])
    assert 2 <= total < 25 and everything["hay_mas"] is False, "el dataset de referencia ha cambiado: elige otro"
    assert (await ok("listar_distribuciones", dataset_id=target, por_pagina=total))["hay_mas"] is False
    assert (await ok("listar_distribuciones", dataset_id=target, por_pagina=total - 1))["hay_mas"] is True
    # También en una búsqueda ordenada por fecha.
    search = dict(texto="covid calidad aire diarios", publicador="L01280796", recientes_primero=True)
    found = len((await ok("buscar_datasets", **search, por_pagina=25))["resultados"])
    assert 1 <= found < 25
    assert (await ok("buscar_datasets", **search, por_pagina=found))["hay_mas"] is False


async def test_exact_phrase_ignores_surrounding_quotes():
    data = await ok("buscar_datasets", texto='"calidad del aire"', frase_exacta=True, por_pagina=10)
    assert data["consulta"]["texto"] == "calidad del aire" and len(data["resultados"]) == 10
    for result in data["resultados"]:
        assert re.search(r"calidad del aire", result["titulo"], re.IGNORECASE), result["titulo"]


async def test_search_survives_regex_metacharacters():
    data = await ok("buscar_datasets", texto="(I+D+i)", por_pagina=3)
    assert any("I+D" in r["titulo"] for r in data["resultados"])
    await ok("buscar_datasets", texto='a/b\\c"d?e(f[g', por_pagina=1)
    await ok("buscar_datasets", texto="aire{2} x|y fin$ a*b [c] }{", por_pagina=1)
    await ok("buscar_datasets", texto="¿qué? {aire}", frase_exacta=True, por_pagina=1)


async def test_combined_filters_are_applied():
    data = await ok("buscar_datasets", tematica="salud", publicador="ea0042823", por_pagina=5)
    assert data["resultados"]
    for result in data["resultados"]:
        assert result["publicador"] == "EA0042823" and "salud" in result["tematicas"]


async def test_date_range_is_inclusive_by_day_and_sorted():
    data = await ok("buscar_datasets", modificado_desde="2026-01-01", modificado_hasta="2026-06-30", por_pagina=10)
    found = days(data)
    assert len(found) == 10 and all("2026-01-01" <= d <= "2026-06-30" for d in found)
    assert found == sorted(found, reverse=True) and found[0] == "2026-06-30"
    # Un único día: deben entrar tanto las fechas con hora como las fechas sin ella.
    one_day = await ok("buscar_datasets", modificado_desde=found[-1], modificado_hasta=found[-1], por_pagina=25)
    assert one_day["resultados"] and set(days(one_day)) == {found[-1]}


async def test_filtered_day_is_the_day_shown():
    # Este organismo guarda sus fechas en UTC: el día que se filtra debe ser el mismo que
    # se muestra (hora peninsular), también para las modificaciones de madrugada.
    publisher = "A15002917"
    recent = await ok("buscar_datasets", publicador=publisher, recientes_primero=True, por_pagina=25)
    found = [d for d in days(recent) if d]
    assert found, "el organismo de referencia ya no tiene datasets con fecha: elige otro"
    for day in sorted(set(found))[:2]:
        one_day = await ok("buscar_datasets", publicador=publisher, modificado_desde=day, modificado_hasta=day, por_pagina=25)
        assert one_day["resultados"] and set(days(one_day)) == {day}
        expected = {r["id"] for r in recent["resultados"] if (r["modificado"] or "")[:10] == day}
        if not one_day["hay_mas"] and not recent["hay_mas"]:
            assert {r["id"] for r in one_day["resultados"]} == expected


async def test_future_dates_never_lead_the_order():
    # El mismo reloj que el servidor: el día en la península, no el del equipo.
    today = normalize.today_local().isoformat()
    data = await ok("buscar_datasets", modificado_hasta="2035-01-01", por_pagina=10)
    assert len(data["resultados"]) == 10 and all(d and d <= today for d in days(data)), days(data)
    # Orden por día salvo la imprecisión documentada alrededor de la medianoche: entre
    # dos resultados seguidos, uno posterior solo puede ir detrás si es del día siguiente.
    shown = [date.fromisoformat(d) for d in days(data)]
    assert all((later - earlier).days <= 1 for earlier, later in zip(shown, shown[1:]) if later > earlier), days(data)


async def test_recent_first_with_text_is_sorted_and_pages_do_not_overlap():
    first = await ok("buscar_datasets", texto="aire", recientes_primero=True, por_pagina=10)
    second = await ok("buscar_datasets", texto="aire", recientes_primero=True, por_pagina=10, pagina=1)
    found = days(first) + days(second)
    assert len(found) == 20 and all(found), "las fechas vacías van al final, no en las primeras páginas"
    assert found == sorted(found, reverse=True)
    assert not any("aviso_fecha" in r for r in first["resultados"]), "las fechas futuras van al final"
    ids = [r["id"] for r in first["resultados"] + second["resultados"]]
    assert len(set(ids)) == 20


async def test_text_with_upper_date_limit_is_sorted():
    data = await ok("buscar_datasets", texto="aire", modificado_hasta="2020-12-31", por_pagina=10)
    found = days(data)
    assert found and all(d <= "2020-12-31" for d in found) and found == sorted(found, reverse=True)


async def test_format_filter_looks_at_every_way_of_declaring_a_format():
    # Dataset cuyo CSV se declara con el vocabulario europeo y no con un tipo MIME.
    target = "l01280796-calidad-del-aire-estaciones-de-control1"
    data = await ok("buscar_datasets", texto="calidad aire estaciones control", publicador="L01280796", formato="csv")
    assert target in [r["id"] for r in data["resultados"]]
    other = await ok("buscar_datasets", texto="calidad aire estaciones control", publicador="L01280796", formato="geojson")
    assert target not in [r["id"] for r in other["resultados"]]
    # Los formatos y las fechas se pueden combinar (antes no).
    combined = await ok("buscar_datasets", texto="paro", formato="csv", modificado_hasta="2026-06-30", por_pagina=3)
    assert combined["resultados"] and all(d <= "2026-06-30" for d in days(combined))


async def test_distribution_format_filter_is_exact():
    target = "l01280796-calidad-del-aire-estaciones-de-control1"
    everything = await ok("listar_distribuciones", dataset_id=target, por_pagina=25)
    assert everything["publicador"] == "L01280796" and everything["modificado"]
    declared = {(f["formato"] or "").upper() for f in everything["distribuciones"]}
    assert {"CSV", "XLS"} <= declared, "el dataset de referencia ha cambiado: elige otro"
    for wanted, expected in (("csv", {"CSV"}), ("xls", {"XLS"}), ("excel", {"XLS"})):
        files = await ok("listar_distribuciones", dataset_id=target, formato=wanted)
        assert {(f["formato"] or "").upper() for f in files["distribuciones"]} == expected
    nothing = await ok("listar_distribuciones", dataset_id=target, formato="xlsx")
    assert nothing["distribuciones"] == [] and "declarados como 'xlsx'" in nothing["nota"]


async def test_detail_and_distributions_of_a_huge_dataset_stay_small():
    dataset = "a06004074-encuesta-nacional-de-salud-ens"  # más de 1.000 ficheros; ficha completa > 1 MB
    detail = await ok("obtener_dataset", dataset_id=dataset)
    assert detail["titulo"] and detail["publicador"]["codigo"] == "A06004074"
    assert detail["descripcion"] and detail["tematicas"] and detail["publicado"] and detail["modificado"]
    assert len(detail["distribuciones_muestra"]) == 5 and detail["hay_mas_distribuciones"] is True
    files = await ok("listar_distribuciones", dataset_id=dataset, formato="csv", por_pagina=5)
    assert len(files["distribuciones"]) == 5 and files["hay_mas"] is True
    assert all(re.search(r"(^|/)csv$", f["formato"] or "", re.IGNORECASE) for f in files["distribuciones"])


async def test_update_frequency_is_read_from_the_compact_view():
    detail = await ok("obtener_dataset", dataset_id="l01010590-pagos-realizados-por-el-ayuntamiento")
    assert detail["frecuencia_actualizacion"] == "cada 3 meses", "el dataset de referencia ha cambiado: elige otro"


async def test_unknown_dataset():
    async with Client(mcp) as client:
        for tool in ("obtener_dataset", "listar_distribuciones"):
            result = await client.call_tool(tool, {"dataset_id": "no-existe-xyz-123"})
            assert result.is_error and "No existe" in result.content[0].text




# --- Punto SPARQL (el nombre de cada prueba lleva 'sparql': activa esa vía) ---------------


async def test_sparql_search_looks_beyond_the_title_and_gives_total():
    data = await ok("buscar_datasets", texto="accidentes tráfico", por_pagina=5)
    assert "nota_busqueda" not in data, data.get("nota_busqueda")
    assert data["consulta"]["busca_en"] == "título, descripción y palabras clave"
    assert data["total"] > 300 and data["hay_mas"] is True
    assert any(r.get("organismo") for r in data["resultados"])
    title_only = await ok("buscar_datasets", texto="accidentes tráfico", solo_titulo=True, por_pagina=1)
    assert 0 < title_only["total"] < data["total"]


async def test_sparql_search_ignores_accents():
    plain = await ok("buscar_datasets", texto="trafico accidentes", por_pagina=1)
    accented = await ok("buscar_datasets", texto="TRÁFICO accidentes", por_pagina=1)
    assert plain["total"] == accented["total"] > 300


async def test_sparql_pages_do_not_overlap_and_end_cleanly():
    first = await ok("buscar_datasets", texto="poblacion", por_pagina=5)
    second = await ok("buscar_datasets", texto="poblacion", pagina=1, por_pagina=5)
    assert "nota_busqueda" not in first and "nota_busqueda" not in second
    assert not {r["id"] for r in first["resultados"]} & {r["id"] for r in second["resultados"]}
    total = (await ok("buscar_datasets", publicador="EA0040819", por_pagina=25))
    assert total["total"] == len(total["resultados"]) and total["hay_mas"] is False


async def test_sparql_filters_combine_and_sort_by_date():
    data = await ok("buscar_datasets", publicador="A01002820", formato="csv", recientes_primero=True, por_pagina=10)
    assert "nota_busqueda" not in data and data["total"] > 100
    assert all(r["publicador"] == "A01002820" and r["organismo"] for r in data["resultados"])
    shown = days(data)
    assert shown == sorted(shown, reverse=True)


async def test_sparql_exact_phrase_and_hostile_text():
    phrase = await ok("buscar_datasets", texto="calidad del aire", frase_exacta=True, por_pagina=3)
    assert "nota_busqueda" not in phrase and phrase["total"] > 50
    hostile = await ok("buscar_datasets", texto="aire\" OR \"*' } UNION { ?s ?p ?o }", por_pagina=1)
    assert "nota_busqueda" not in hostile, "el texto hostil no debe romper la consulta SPARQL"


async def test_sparql_publishers_are_found_by_name():
    data = await ok("buscar_organismos", texto="junta andalucia")
    assert data["organismos"][0]["codigo"] == "A01002820" and data["organismos"][0]["datasets"] > 100
    ine = await ok("buscar_organismos", texto="Instituto Nacional de Estadística")
    assert ine["organismos"][0]["codigo"] == "EA0042823"


async def test_sparql_detail_shows_publisher_name_and_file_licenses():
    data = await ok("obtener_dataset", dataset_id="a01002820-plantillas-organicas-de-centros-docentes-publicos")
    assert data["publicador"]["nombre"] == "Junta de Andalucía"
    assert data.get("licencias_ficheros") or data.get("licencia")


async def test_boja_exact_phrase_live():
    data = await ok("buscar_boja", texto="olivo centenario", frase_exacta=True)
    assert data["candidatos_api"] > data["candidatos_revisados"] - 1 >= 0
    urls = [r["url"] for r in data["resultados"]]
    assert "https://www.juntadeandalucia.es/boja/2000/30/32" in urls
    assert all(r["frase_exacta_encontrada"] for r in data["resultados"])


async def test_boja_words_dates_live():
    data = await ok("buscar_boja", texto="Espartinas", campo="sumario", desde="2026-01-01", hasta="2026-12-31", por_pagina=3)
    assert data["total"] >= 1
    assert all(r["fecha"].startswith("2026") for r in data["resultados"])
    assert all(r["url"].startswith("https://www.juntadeandalucia.es/boja/2026/") for r in data["resultados"])
