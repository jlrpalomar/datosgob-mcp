from datetime import date, datetime, timezone

import pytest

from datosgob_mcp import normalize


@pytest.mark.parametrize(
    "raw, expected",
    [
        # La API da UTC; se muestra la hora peninsular (invierno +01:00, verano +02:00).
        ("vie, 04 dic 2026 06:46:25 GMT+0000", "2026-12-04T07:46:25+01:00"),
        ("mar, 14 jul 2026 10:30:00 GMT+0000", "2026-07-14T12:30:00+02:00"),
        # Medianoche local publicada por el organismo: llega como la víspera a las 22:00 o 23:00.
        ("lun, 3 sept 2018 22:00:00 GMT+0000", "2018-09-04"),
        ("jue, 17 dic 2026 23:00:00 GMT+0000", "2026-12-18"),
        # Medianoche UTC: día sin hora que el origen guardó en UTC.
        ("jue, 11 jun 2026 00:00:00 GMT+0000", "2026-06-11"),
        # Solo la medianoche EXACTA pierde la hora.
        ("vie, 04 dic 2026 00:30:00 GMT+0000", "2026-12-04T01:30:00+01:00"),
        ("vie, 04 dic 2026 00:00:05 GMT+0000", "2026-12-04T01:00:05+01:00"),
        ("jue, 03 dic 2026 23:30:00 GMT+0000", "2026-12-04T00:30:00+01:00"),
        ("jue, 03 dic 2026 23:00:07 GMT+0000", "2026-12-04T00:00:07+01:00"),
        ("mié, 15 abr 2026", "2026-04-15"),
        ("dom, 02 ene 2000 01:30:00 GMT-0200", "2000-01-02T04:30:00+01:00"),
        ("sáb, 01 ene 2000 10:00", "2000-01-01T11:00:00+01:00"),
        ("2024-05-01T10:00:00+02:00", "2024-05-01T10:00:00+02:00"),
        ("2024-05-01", "2024-05-01"),
        ("algo raro", "algo raro"),
        ("mar, 31 feb 2026", "mar, 31 feb 2026"),
        ("x" * 500, "x" * 59 + "…"),
        (None, None),
        ("", None),
        (7, None),
        (["jue, 03 dic 2026"], "2026-12-03"),
        ({"_value": "jue, 03 dic 2026"}, "2026-12-03"),
    ],
)
def test_parse_date(raw, expected):
    assert normalize.parse_date(raw) == expected


@pytest.mark.parametrize(
    "month, number",
    [("ene", 1), ("feb", 2), ("mar", 3), ("abr", 4), ("may", 5), ("jun", 6), ("jul", 7), ("ago", 8),
     ("sep", 9), ("sept", 9), ("set", 9), ("oct", 10), ("nov", 11), ("dic", 12)],
)
def test_parse_date_knows_every_spanish_month(month, number):
    assert normalize.parse_date(f"lun, 15 {month} 2024") == f"2024-{number:02d}-15"
    assert normalize.parse_date(f"lun, 15 {month.upper()}. 2024") == f"2024-{number:02d}-15"


def test_parse_date_without_timezone_database_falls_back_to_utc(monkeypatch):
    monkeypatch.setattr(normalize, "_LOCAL_ZONE", None)
    assert normalize.parse_date("vie, 04 dic 2026 06:46:25 GMT+0000") == "2026-12-04T06:46:25Z"


def test_is_future():
    assert normalize.is_future("2999-01-01") and normalize.is_future("2999-01-01T10:00:00+01:00")
    assert not normalize.is_future("2001-01-01T00:00:00Z")
    assert not normalize.is_future("algo raro") and not normalize.is_future(None)


def test_today_is_the_day_in_spain_not_in_utc(monkeypatch):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 6, 30, 22, 30, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(normalize, "datetime", Frozen)
    assert normalize.today_local() == date(2026, 7, 1)
    assert not normalize.is_future("2026-07-01") and normalize.is_future("2026-07-02")


def test_local_midnight_carries_the_offset_of_that_day():
    assert normalize.local_midnight(date(2026, 1, 15)) == "2026-01-15T00:00:00+01:00"
    assert normalize.local_midnight(date(2026, 7, 15)) == "2026-07-15T00:00:00+02:00"
    # Días de cambio de hora: el cambio es de madrugada, la medianoche no es ambigua.
    assert normalize.local_midnight(date(2026, 3, 29)) == "2026-03-29T00:00:00+01:00"
    assert normalize.local_midnight(date(2026, 10, 25)) == "2026-10-25T00:00:00+02:00"


def test_pick_text_prefers_spanish_and_falls_back():
    multi = [{"_value": "Air", "_lang": "en"}, {"_value": "Aire", "_lang": "es"}]
    assert normalize.pick_text(multi) == ("Aire", "es")
    assert normalize.pick_text([{"_value": "Aire net", "_lang": "ca"}]) == ("Aire net", "ca")
    assert normalize.pick_text("suelto") == ("suelto", None)
    assert normalize.pick_text({"_value": " x ", "_lang": "es"}) == ("x", "es")
    for empty in (None, [], [{"_lang": "es"}], [{"_value": "  "}], 7, [None]):
        assert normalize.pick_text(empty) == (None, None)


def test_all_texts_dedups_spanish_first_and_limits():
    keywords = [{"_value": "Air", "_lang": "en"}, {"_value": "Aire", "_lang": "es"}, {"_value": "aire", "_lang": "es"}, "x", 3, {"_value": " "}]
    assert normalize.all_texts(keywords, 2) == ["Aire", "Air"]
    assert normalize.unique_texts(keywords) == ["Aire", "Air", "x"]
    assert normalize.unique_texts(None) == []


def test_theme_ids_handles_string_list_and_foreign_vocabularies():
    nti = "http://datos.gob.es/kos/sector-publico/sector/salud"
    eu = "http://publications.europa.eu/resource/authority/data-theme/ENVI"
    assert normalize.theme_ids(nti) == (["salud"], [])
    assert normalize.theme_ids([nti, eu, nti, {"_about": eu}, None]) == (["salud"], [eu])
    assert normalize.theme_ids(None) == ([], [])


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("http://publications.europa.eu/resource/authority/file-type/CSV", "CSV"),
        ({"_about": "https://datos.gob.es/catalogo/x/resource/y/format", "value": "text/csv"}, "text/csv"),
        ({"_about": "https://datos.gob.es/catalogo/x/resource/y/format"}, None),
        ("https://datos.gob.es/catalogo/x/resource/y/format", None),
        (None, None),
        (["", {"label": "JSON"}], "JSON"),
        ({"value": "x" * 500}, "x" * 99 + "…"),
    ],
)
def test_format_label(raw, expected):
    assert normalize.format_label(raw) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("87401", 87401), (12, 12), (3.0, 3), ("12.0", 12), ({"_value": "7"}, 7), ({"_value": True}, None),
        ("9007199254740993", 9007199254740993),  # sin pasar por float: no pierde precisión
        ("abc", None), (None, None), (-1, None), (-1.5, None), (True, None), ("", None), ("1e5", None),
        # Valores desmesurados: nunca deben lanzar ni llegar a la salida.
        ("9" * 400, None), ("9" * 5000, None), (10**30, None), (1e30, None), (float("inf"), None), (float("nan"), None),
    ],
)
def test_to_int(raw, expected):
    result = normalize.to_int(raw)
    assert result == expected and type(result) is type(expected)


def test_clip():
    assert normalize.clip("  a \n b  ", 10) == "a b"
    assert normalize.clip("x" * 50, 10) == "x" * 9 + "…"
    assert normalize.clip("   ", 10) is None and normalize.clip(None, 10) is None


def test_dataset_summary_minimal_and_non_spanish_title():
    item = {"_about": "https://datos.gob.es/catalogo/abc-1", "title": [{"_value": "Guia de carrers", "_lang": "ca"}]}
    summary = normalize.dataset_summary(item)
    assert summary["id"] == "abc-1" and summary["url"] == "https://datos.gob.es/catalogo/abc-1"
    assert summary["titulo"] == "Guia de carrers" and summary["idioma_titulo"] == "ca"
    assert summary["descripcion"] is None and summary["publicador"] is None
    assert summary["tematicas"] == [] and summary["modificado"] is None


def test_dataset_summary_flags_future_dates_and_rejects_garbage():
    item = {"_about": "https://datos.gob.es/catalogo/abc-1", "modified": "lun, 14 may 2999"}
    assert "aviso_fecha" in normalize.dataset_summary(item)
    for garbage in (None, "texto", {}, {"title": "sin about"}, 3, {"_about": "https://datos.gob.es/catalogo/" + "x" * 400}):
        assert normalize.dataset_summary(garbage) is None


def test_summaries_bound_every_field():
    org = "http://datos.gob.es/recurso/sector-publico/org/Organismo/"
    nti = "http://datos.gob.es/kos/sector-publico/sector/"
    item = {
        "_about": "https://datos.gob.es/catalogo/abc-1",
        "title": [{"_value": "t" * 5000, "_lang": "c" * 300}],
        "description": "d" * 50_000,
        "publisher": org + "z" * 4000,
        "theme": [nti + "s" * 900] + [nti + f"tema-{i}" for i in range(40)],
    }
    summary = normalize.dataset_summary(item)
    assert summary["titulo"] == "t" * 299 + "…" and summary["descripcion"] == "d" * 299 + "…"
    assert summary["publicador"] == "z" * 59 + "…" and summary["idioma_titulo"] == "c" * 20
    assert summary["tematicas"] == ["s" * 80] + [f"tema-{i}" for i in range(24)]
    file = normalize.distribution_summary({"accessURL": "https://e.es/f", "title": "t" * 5000, "format": "http://x/file-type/" + "F" * 500})
    assert file["titulo"] == "t" * 299 + "…" and file["formato"] == "F" * 99 + "…"
    assert normalize.format_label({"_about": "http://x/file-type/" + "F" * 500}) == "F" * 99 + "…"


def test_distribution_summary_variants():
    full = {
        "accessURL": "https://ejemplo.es/f.csv",
        "byteSize": "5310",
        "format": "http://publications.europa.eu/resource/authority/file-type/CSV",
        "title": [{"_value": "Fichero", "_lang": "es"}],
    }
    assert normalize.distribution_summary(full) == {
        "titulo": "Fichero", "formato": "CSV", "url_acceso": "https://ejemplo.es/f.csv", "tamano_bytes": 5310,
    }
    assert normalize.distribution_summary({"accessURL": "https://ejemplo.es/f"}) == {
        "titulo": None, "formato": None, "url_acceso": "https://ejemplo.es/f",
    }
    assert normalize.distribution_summary({"format": "x"}) is None
    assert normalize.distribution_summary("cadena") is None


def test_distribution_summary_keeps_a_distinct_download_link():
    both = {"accessURL": "https://ejemplo.es/ficha", "downloadURL": "https://ejemplo.es/f.csv"}
    assert normalize.distribution_summary(both) == {
        "titulo": None, "formato": None, "url_acceso": "https://ejemplo.es/ficha",
        "url_descarga": "https://ejemplo.es/f.csv",
    }
    same = {"accessURL": "https://ejemplo.es/f.csv", "downloadURL": "https://ejemplo.es/f.csv"}
    assert "url_descarga" not in normalize.distribution_summary(same)
    only_download = {"downloadURL": ["https://ejemplo.es/f.csv"]}
    assert normalize.distribution_summary(only_download) == {
        "titulo": None, "formato": None, "url_acceso": "https://ejemplo.es/f.csv",
    }


def test_distribution_summary_never_clips_a_url_and_survives_absurd_sizes():
    long_url = "https://ejemplo.es/" + "x" * 5000
    note = "enlace demasiado largo para mostrarlo: consúltalo en la ficha del catálogo"
    entry = normalize.distribution_summary({"accessURL": long_url, "title": "F", "byteSize": "9" * 400})
    assert entry == {"titulo": "F", "formato": None, "url_acceso": None, "nota": note}
    assert normalize.distribution_summary({"accessURL": long_url}) is not None, "no se pierde el fichero"
    assert normalize.distribution_summary({"accessURL": "https://ejemplo.es/ficha", "downloadURL": long_url}) == {
        "titulo": None, "formato": None, "url_acceso": "https://ejemplo.es/ficha", "nota": note,
    }
    # El enlace de descarga no ocupa el sitio del de acceso cuando este se ha omitido.
    assert normalize.distribution_summary({"accessURL": long_url, "downloadURL": "https://ejemplo.es/f.csv"}) == {
        "titulo": None, "formato": None, "url_acceso": None, "url_descarga": "https://ejemplo.es/f.csv", "nota": note,
    }




def test_parse_date_never_returns_an_unbounded_text():
    assert normalize.parse_date("2024-05-01" + "x" * 5000) == "2024-05-01"
    assert normalize.parse_date("2024-05-01T10:00:00+02:00 " + "x" * 5000) == "2024-05-01T10:00:00+02:00"
    assert normalize.parse_date("x" * 5000 + ", 31 feb 2026") == "x" * 59 + "…"
