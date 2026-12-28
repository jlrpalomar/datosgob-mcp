import httpx
import pytest

from datosgob_mcp.client import ApiError, DatosGobClient, build_path

pytestmark = pytest.mark.anyio

HTML = b"<!doctype html><html><body>" + b"x" * 5000 + b"</body></html>"


def make(handler, **kwargs) -> DatosGobClient:
    return DatosGobClient(transport=httpx.MockTransport(handler), backoff=0, **kwargs)


def test_build_path_encodes_every_segment():
    assert build_path("catalog", "dataset", "title", "a/b c?[d]") == "/catalog/dataset/title/a%2Fb%20c%3F%5Bd%5D.json"


async def test_page_is_parsed_and_pagination_is_built_by_the_client():
    seen = {}

    def handler(request):
        seen["url"] = request.url
        seen["agent"] = request.headers["user-agent"]
        return httpx.Response(200, json={"result": {"items": [1, 2], "next": "http://x"}})

    page = await make(handler).get_page("/catalog/dataset.json", page=3, page_size=2, params={"_orderBy": "DESC(str(?mod)) ?item"})
    assert page.items == [1, 2] and page.has_next and page.page == 3 and page.page_size == 2
    assert seen["url"].params["_page"] == "3" and seen["url"].params["_pageSize"] == "2"
    assert seen["url"].params["_orderBy"] == "DESC(str(?mod)) ?item"
    assert seen["url"].host == "datos.gob.es" and seen["url"].scheme == "https"
    assert seen["agent"].startswith("datosgob-mcp/")


async def test_empty_or_odd_items_are_tolerated():
    assert (await make(lambda r: httpx.Response(200, json={"result": {}})).get_page("/x.json")).items == []
    assert (await make(lambda r: httpx.Response(200, json={"result": {"items": None}})).get_page("/x.json")).items == []
    single = await make(lambda r: httpx.Response(200, json={"result": {"items": {"a": 1}}})).get_page("/x.json")
    assert single.items == [{"a": 1}] and not single.has_next


@pytest.mark.parametrize("status", [400, 403, 404, 414, 429, 500])
async def test_html_error_pages_become_short_messages(status):
    with pytest.raises(ApiError) as error:
        await make(lambda r: httpx.Response(status, content=HTML)).get_page("/x.json")
    message = str(error.value)
    assert f"HTTP {status}" in message and "<html" not in message and len(message) < 300
    assert error.value.status == status
    # El mensaje es común a todas las herramientas: no puede hablar del texto de búsqueda.
    assert "texto" not in message.lower()


async def test_non_json_200_is_reported_as_possible_block():
    with pytest.raises(ApiError, match="no es JSON"):
        await make(lambda r: httpx.Response(200, content=HTML)).get_page("/x.json")


@pytest.mark.parametrize("body", [[1, 2], {"otra": "cosa"}, {"result": "texto"}, "cadena"])
async def test_unexpected_json_shape_is_an_api_error(body):
    with pytest.raises(ApiError, match="formato inesperado"):
        await make(lambda r: httpx.Response(200, json=body)).get_page("/x.json")


async def test_temporary_errors_are_retried():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(503, content=HTML)
        return httpx.Response(200, json={"result": {"items": ["ok"]}})

    assert (await make(handler).get_page("/x.json")).items == ["ok"]
    assert len(calls) == 3


@pytest.mark.parametrize("status", [502, 503, 504])
async def test_every_temporary_status_is_retried_and_then_reported(status):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(status, content=HTML)

    with pytest.raises(ApiError, match=f"HTTP {status}") as failure:
        await make(handler).get_page("/x.json")
    assert len(calls) == 3 and failure.value.status is None and not failure.value.timeout


async def test_deterministic_errors_are_not_retried():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(500, content=HTML)

    with pytest.raises(ApiError):
        await make(handler).get_page("/x.json")
    assert len(calls) == 1


async def test_connection_timeouts_give_up_after_retries():
    calls = []

    def handler(request):
        calls.append(1)
        raise httpx.ConnectTimeout("lento", request=request)

    with pytest.raises(ApiError, match="no respondió a tiempo") as error:
        await make(handler).get_page("/x.json")
    assert len(calls) == 3 and error.value.status is None


async def test_slow_queries_are_not_repeated():
    calls = []

    def handler(request):
        calls.append(1)
        raise httpx.ReadTimeout("consulta pesada", request=request)

    with pytest.raises(ApiError, match="tardó demasiado") as error:
        await make(handler).get_page("/x.json")
    assert len(calls) == 1 and "pesada" not in str(error.value)
    assert error.value.timeout is True and error.value.status is None
    # El mensaje es común a todas las herramientas: no puede hablar de palabras ni de filtros.
    assert "palabras" not in str(error.value) and "filtros" not in str(error.value)


async def test_connection_errors_are_retried_and_do_not_leak_details():
    calls = []

    def handler(request):
        calls.append(1)
        raise httpx.ConnectError("fallo interno con detalles", request=request)

    with pytest.raises(ApiError) as error:
        await make(handler).get_page("/x.json")
    assert len(calls) == 3 and "detalles" not in str(error.value) and not error.value.timeout


async def test_connecting_has_a_shorter_deadline_than_answering():
    client = make(lambda r: httpx.Response(200, json={"result": {}}))
    await client.get_page("/x.json")
    assert client._client.timeout.connect == 10.0 and client._client.timeout.read == 30.0


async def test_oversized_responses_are_refused(monkeypatch):
    monkeypatch.setattr("datosgob_mcp.config.MAX_RESPONSE_BYTES", 100)
    with pytest.raises(ApiError, match="demasiado grande"):
        await make(lambda r: httpx.Response(200, json={"result": {"items": ["x" * 500]}})).get_page("/x.json")


async def test_absurdly_nested_json_is_reported_like_any_non_json_answer():
    deep = b'{"result":{"items":' + b"[" * 200_000 + b"]" * 200_000 + b"}}"
    with pytest.raises(ApiError, match="no es JSON"):
        await make(lambda r: httpx.Response(200, content=deep)).get_page("/x.json")
