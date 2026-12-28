"""Pruebas de buscar_boja sobre una API del BOJA simulada (sin red)."""

from __future__ import annotations

import json

import httpx
import pytest
from mcp import Client

from datosgob_mcp import boja, tools
from datosgob_mcp.tools import mcp

pytestmark = pytest.mark.anyio


def hit(year=2020, number=100, order=7, summary="Anuncio de la Delegación Territorial de Ejemplo.", body="", **extra):
    data = {
        "t_year": year, "t_number": number, "t_dispositionNumber": order, "d_date": "15/05/2020",
        "t_organisation": "Delegación Territorial", "t_sectionN1": "5. Anuncios", "t_typeDisposition": "Anuncios",
        "t_asumarioNoHtml": summary, "t_bodyNoHtml": body,
        "l_pdf": [{"t_publicUrl": f"https://www.juntadeandalucia.es/boja/{year}/{number}/d{order}.pdf"}],
    }
    data.update(extra)
    return {"_id": f"disposition.{year}.{number}.{order}", "_source": {"data": data}}


class FakeBoja:
    def __init__(self, hits, total=None, error=None):
        self.hits, self.total, self.error = hits, total, error
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error:
            return httpx.Response(200, json={"numResultados": 0, "resultado": self.error})
        start, size = int(request.url.params["from"]), int(request.url.params["size"])
        total = len(self.hits) if self.total is None else self.total
        return httpx.Response(200, json={"numResultados": total, "resultado": self.hits[start : start + size]})


@pytest.fixture
def fake():
    def install(*args, **kwargs):
        api = FakeBoja(*args, **kwargs)
        tools.set_boja_client(boja.BojaClient(transport=httpx.MockTransport(api), backoff=0))
        return api
    yield install
    tools.set_boja_client(boja.BojaClient())


async def call(**arguments):
    async with Client(mcp) as client:
        result = await client.call_tool("buscar_boja", arguments)
    return result.is_error, result.content[0].text


async def test_words_search_builds_lucene_query_and_formats_results(fake):
    api = fake([hit(body="Inventario de árboles singulares: un olivo centenario en el paraje de Ejemplo.")])
    is_error, text = await call(texto="olivo centenario", desde="2020-01-01", hasta="2020-12-31", organismo="Delegación")
    assert not is_error, text
    data = json.loads(text)
    q = api.requests[0].url.params["q"]
    assert "data.t_asumarioNoHtml:(olivo AND centenario)" in q and "data.t_bodyNoHtml:(olivo AND centenario)" in q
    assert "data.t_organisation:(Delegación)" in q
    assert "data.d_dateUTC:[2020-01-01T00:00:00Z TO 2020-12-31T23:59:59Z]" in q
    assert data["total"] == 1 and data["hay_mas"] is False
    r = data["resultados"][0]
    assert r["fecha"] == "2020-05-15" and r["boja"] == 100 and r["disposicion"] == 7
    assert r["url"] == "https://www.juntadeandalucia.es/boja/2020/100/7"
    assert r["pdf"].endswith("/d7.pdf")
    assert any("olivo centenario" in f for f in r["fragmentos"])


async def test_special_characters_are_escaped(fake):
    api = fake([])
    is_error, _ = await call(texto="I+D (convocatoria) 2026/27", campo="sumario")
    assert not is_error
    q = api.requests[0].url.params["q"]
    assert q == "(data.t_asumarioNoHtml:(I AND D AND convocatoria AND 2026 AND 27))"


async def test_exact_phrase_keeps_only_literal_matches(fake):
    hits = [
        hit(order=1, body="Plantación de olivos centenarios."),
        hit(order=2, body="Se protege un OLIVO   centenario del paraje."),
        hit(order=3, summary="Resolución sobre olivares", body="Olivar centenario de regadío."),
    ]
    api = fake(hits)
    is_error, text = await call(texto='"olivo centenario"', frase_exacta=True)
    assert not is_error, text
    data = json.loads(text)
    assert 'data.t_bodyNoHtml:"olivo centenario"' in api.requests[0].url.params["q"]
    assert [r["disposicion"] for r in data["resultados"]] == [2]
    assert data["total"] == 1 and data["candidatos_revisados"] == 3 and data["hay_mas"] is False
    assert data["resultados"][0]["frase_exacta_encontrada"] is True


async def test_exact_phrase_stops_at_candidate_limit(fake, monkeypatch):
    monkeypatch.setattr(boja, "MAX_CANDIDATES", 50)
    fake([hit(order=i, body="olivar centenario") for i in range(60)])
    is_error, text = await call(texto="olivo centenario", frase_exacta=True)
    data = json.loads(text)
    assert not is_error
    assert data["candidatos_revisados"] == 50 and data["candidatos_api"] == 60
    assert data["hay_mas"] is True and "total" not in data and "Acota" in data["nota"]


async def test_total_capped_at_ten_thousand(fake):
    fake([hit()], total=10_000)
    data = json.loads((await call(texto="resolución"))[1])
    assert data["total_es_minimo"] is True and data["hay_mas"] is True


async def test_api_error_and_bad_input_become_tool_errors(fake):
    fake([], error="Error 400 - illegal_argument_exception")
    is_error, text = await call(texto="algo")
    assert is_error and "BOJA rechazó" in text
    is_error, text = await call(texto="   ")
    assert is_error and "texto" in text
    is_error, text = await call(texto="algo", desde="2026-02-01", hasta="2026-01-01")
    assert is_error and "posterior" in text
    is_error, text = await call(texto="algo", pagina=500, por_pagina=25)
    assert is_error and "10.000" in text


def test_find_matches_ignores_case_accents_and_spacing():
    text = "Catálogo: un ÓLIVO\n  Centenario, junto al camino."
    assert boja.find_matches(text, ["olivo", "centenario"], phrase=True)
    assert not boja.find_matches("olivos centenarios", ["olivo", "centenario"], phrase=True)
