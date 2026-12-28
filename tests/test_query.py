import re
from datetime import date

import pytest

from datosgob_mcp import config, query
from datosgob_mcp.query import InputError

NOT_WORD = "[^a-z0-9áàéèíïóòúüñç·]"
HEAD = f"(^|{NOT_WORD})"
TAIL = f"($|{NOT_WORD})"
# Gramática de lo único que puede salir de to_regex(): clases de vocales, clases de un
# metacarácter, «uno o más caracteres que no son de palabra», letras y dígitos, y unos
# pocos signos que son literales. Ningún '.' ni otro comodín.
SAFE_REGEX = re.compile(
    r"(?:\[(?:aáà|eéè|iíï|oóò|uúü|[+*?()|$.])\]|\[\^a-z0-9áàéèíïóòúüñç·\]\+|[^\W_aeiouáàéèíïóòúü]|[ \-_,:'’ºª·])*"
)
HOSTILE = [
    'a"b', "a\\b", "a/b", "a^b", "a[b", "a]b", "a[b]c", "[[ab]]", "a\nb", 'x") } DROP', "a;b", "a%b",
    "a#b", "a<b>", "aire?", "a|b", "a*b", "a{2}", "fin$", "(ab", "?ab", "xy{", "}{", "a\tb", "a b",
]


def unwrap(pattern: str) -> str:
    """Quita los límites de palabra que añade el servidor (no el usuario)."""
    if pattern.startswith(HEAD):
        pattern = pattern[len(HEAD):]
    if pattern.endswith("(s|es|)" + TAIL):
        pattern = pattern[: -len("(s|es|)" + TAIL)]
    return pattern


def test_to_regex_makes_every_vowel_accent_insensitive():
    assert query.to_regex("Población") == "p[oóò]bl[aáà]c[iíï][oóò]n"
    assert query.to_regex("poblacion") == query.to_regex("POBLACIÓN")
    assert query.to_regex("murciélago") == "m[uúü]rc[iíï][eéè]l[aáà]g[oóò]"
    assert query.to_regex("pingüe") == query.to_regex("pingue") == "p[iíï]ng[uúü][eéè]"
    assert query.to_regex("ñandú") == "ñ[aáà]nd[uúü]"


def test_decomposed_accents_are_normalised_before_matching():
    assert query.search_patterns("población") == query.search_patterns("población")


def test_to_regex_neutralises_metacharacters():
    assert query.to_regex("(I+D)") == "[(][iíï][+]d[)]"
    assert query.to_regex("2.0") == "2[.]0"
    # Lo desconocido (y las llaves, que hacen fallar a la API incluso dentro de una clase)
    # pasa a ser «caracteres que no son de palabra»: nunca puede casar una letra o un dígito.
    assert query.to_regex("a[b]c") == f"[aáà]{NOT_WORD}+b{NOT_WORD}+c"
    assert query.to_regex("que? a|b {x}*$") == f"q[uúü][eéè][?] [aáà][|]b {NOT_WORD}+x{NOT_WORD}+[*][$]"
    assert query.to_regex("a<>%#b") == f"[aáà]{NOT_WORD}+b", "una racha de signos es una sola clase"
    unknown = re.compile(query.to_regex("50%"), re.IGNORECASE)
    assert unknown.search("el 50% de") and not unknown.search("1:500.000") and not unknown.search("50")


@pytest.mark.parametrize("hostile", HOSTILE)
def test_hostile_text_never_reaches_the_api_as_syntax(hostile):
    assert SAFE_REGEX.fullmatch(query.to_regex(hostile)), query.to_regex(hostile)
    for exact in (False, True):
        for pattern in query.search_patterns("zz " + hostile + " zz", exact_phrase=exact):
            for forbidden in '"\\\n{}':
                assert forbidden not in pattern
            assert SAFE_REGEX.fullmatch(unwrap(pattern)), pattern


def test_unknown_signs_separate_words_instead_of_becoming_wildcards():
    assert query.search_patterns("50%") == [query.whole_word("50")]
    assert query.search_patterns("de###") == [query.whole_word(query.to_regex("de"))]
    assert query.search_patterns("vivienda/alquiler") == [query.to_regex("vivienda"), query.to_regex("alquiler")]
    # Los signos que sí se saben expresar siguen formando parte de la palabra.
    assert query.search_patterns("I+D+i") == [query.whole_word("[iíï][+]d[+][iíï]")]
    assert query.search_patterns("covid-19") == [query.to_regex("covid-19")]


def test_comma_colon_and_pipe_separate_words_except_between_digits():
    two = [query.to_regex("calidad"), query.whole_word(query.to_regex("aire"))]
    for joined in ("calidad,aire", "calidad:aire", "calidad|aire", "calidad;aire", "calidad, aire"):
        assert query.search_patterns(joined) == two, joined
    assert query.search_patterns("población:edad,sexo") == [
        query.to_regex("población"), query.whole_word(query.to_regex("edad")), query.whole_word(query.to_regex("sexo")),
    ]
    assert query.prepare_search("calidad,aire")[0] == "calidad,aire"
    # Entre cifras siguen siendo parte del número o de la escala.
    assert query.search_patterns("1,5") == [query.whole_word("1,5")]
    assert query.search_patterns("E.1:50.000") == [query.to_regex("E.1:50.000")]
    assert query.search_patterns("12:30") == [query.whole_word("12:30")]


def test_signs_kept_inside_a_word_are_the_ones_the_readme_lists():
    for glued in ("aire.agua", "calidad_aire", "covid-19", "l'aigua", "I+D+i", "1.000", "1,5", "1:50.000"):
        assert len(query.search_patterns(glued)) == 1, glued
    for split in ("calidad,aire", "aire:agua", "aire|agua", "aire;agua", "aire/agua", "aire%agua", "aire€agua", 'aire"agua', "aire–agua"):
        assert len(query.search_patterns(split)) == 2, split
    assert query.search_patterns("calidad, aire") == query.search_patterns("calidad aire")


def test_word_limit_counts_significant_words_and_rejects_instead_of_truncating():
    assert len(query.search_patterns("uno dos tres cuatro cinco seis")) == 6
    assert len(query.search_patterns("uno dos tres cuatro cinco seis de la y")) == 6
    with pytest.raises(InputError, match="máximo 6"):
        query.search_patterns("uno dos tres cuatro cinco seis siete")


def test_invisible_characters_do_not_change_the_search():
    for invisible in ("\u200b", "\ufeff", "\u00ad", "\x00", "\x1b"):
        assert query.prepare_search("IVA" + invisible) == query.prepare_search("IVA") == (
            "IVA", [query.whole_word(query.to_regex("iva"))],
        )
        assert query.clean_text("cali" + invisible + "dad") == "calidad"


def test_a_search_that_would_not_fit_in_a_url_is_rejected():
    assert len(query.search_patterns("a" * 200)) == 1, "200 vocales (el texto más largo admitido) sí caben"
    with pytest.raises(InputError, match="demasiado larga"):
        query.search_patterns("ab " + "%x" * 98, exact_phrase=True)


def test_words_are_anded_longest_first_without_stopwords():
    assert query.search_patterns("aire de calidad") == [
        query.to_regex("calidad"), query.whole_word(query.to_regex("aire")),
    ]
    assert query.prepare_search("  aire  de\tcalidad ")[0] == "aire de calidad"


def test_repeated_words_are_searched_once():
    assert query.search_patterns("Vivienda vivienda VIVIENDA") == [query.to_regex("vivienda")]


def test_short_words_match_only_as_whole_words():
    assert query.search_patterns("paro") == [f"{HEAD}p[aáà]r[oóò](s|es|){TAIL}"]
    assert query.search_patterns("parados") == ["p[aáà]r[aáà]d[oóò]s"]
    assert len("paro") == config.WHOLE_WORD_MAX_CHARS
    bounded = re.compile(query.search_patterns("ruta")[0], re.IGNORECASE)
    assert bounded.search("Ruta del agua") and bounded.search("las rutas verdes") and bounded.search("(RUTA)")
    assert not bounded.search("Rutabaga") and not bounded.search("disfrutar") and not bounded.search("Ñruta")


def test_short_words_do_not_match_inside_a_catalan_word_with_punt_volat():
    sol = re.compile(query.search_patterns("sol")[0], re.IGNORECASE)
    for title in ("Nombre de sol·licituds d’informes urbanístics", "Informació sol·licitada amb més freqüència"):
        assert not sol.search(title), title
    for title in ("Horas de sol", "Sòls de Catalunya", "sol-gel", "el sol.", "Sol"):
        assert sol.search(title), title
    for word, title in (("col", "Col·legis professionals"), ("pel", "Pel·lícules estrenades"), ("il", "Il·luminació pública")):
        assert not re.search(query.search_patterns(word)[0], title, re.IGNORECASE), title
    # La palabra larga escrita con punto volado sigue encontrándose.
    assert re.search(query.search_patterns("sol·licituds")[0], "Nombre de sol·licituds", re.IGNORECASE)


def test_case_never_changes_the_search():
    assert query.search_patterns("PYME") == query.search_patterns("pyme") == [f"{HEAD}pym[eéè](s|es|){TAIL}"]
    acronym = re.compile(query.search_patterns("INE")[0], re.IGNORECASE)
    assert acronym.search("Datos del INE") and acronym.search("INE: censo")
    for other in ("jardines", "Líneas de autobús", "Gasolineras", "Cine"):
        assert not acronym.search(other)
    assert re.search(query.search_patterns("PYME")[0], "Ayudas a PYMES", re.IGNORECASE)


def test_stopwords_kept_when_nothing_else():
    assert query.search_patterns("de la") == [
        query.whole_word(query.to_regex("de")), query.whole_word(query.to_regex("la")),
    ]
    assert query.search_patterns("Plan E") == [query.whole_word(query.to_regex("plan"))]


def test_exact_phrase_is_single_pattern():
    phrase = query.to_regex("consumo de energía")
    assert query.search_patterns("consumo  de energía", exact_phrase=True) == [phrase]
    assert query.search_patterns("EPA", exact_phrase=True) == query.search_patterns("EPA")


def test_exact_phrase_ignores_surrounding_quotes_and_signs():
    plain = query.prepare_search("consumo de energía", exact_phrase=True)
    for wrapped in ('"consumo de energía"', "«consumo de energía»", " (consumo de energía). ", "¿consumo de energía?"):
        assert query.prepare_search(wrapped, exact_phrase=True) == plain
    assert plain[0] == "consumo de energía"
    assert query.prepare_search('"IVA"', exact_phrase=True) == ("IVA", [query.whole_word(query.to_regex("iva"))])
    with pytest.raises(InputError, match="al menos 2"):
        query.prepare_search('"a"', exact_phrase=True)


@pytest.mark.parametrize("signs", ['""', '"¿?"', '"..."', "«»", "?"])
def test_exact_phrase_made_only_of_signs_is_rejected_like_plain_text(signs):
    # Sin texto no hay filtro; con un texto que no deja nada que buscar, error en ambos modos.
    assert query.prepare_search("   ", exact_phrase=True) == ("", [])
    for exact in (False, True):
        with pytest.raises(InputError, match="al menos 2"):
            query.prepare_search(signs, exact_phrase=exact)


def test_exact_phrase_anchors_short_words_at_its_edges():
    ending = query.search_patterns("consumo de gas", exact_phrase=True)[0]
    assert ending == query.whole_word(query.to_regex("consumo de gas"), start=False)
    assert re.search(ending, "Consumo de gas natural", re.IGNORECASE)
    assert re.search(ending, "Consumo de gases", re.IGNORECASE)
    assert not re.search(ending, "Consumo de gasolinas, gasóleos y fuelóleos", re.IGNORECASE)
    starting = query.search_patterns("gas natural", exact_phrase=True)[0]
    assert starting == query.whole_word(query.to_regex("gas natural"), end=False)
    assert re.search(starting, "Red de gas natural", re.IGNORECASE)
    assert not re.search(starting, "Biogas natural", re.IGNORECASE)


def test_surrounding_punctuation_is_trimmed():
    assert query.search_patterns("¿contaminación?") == [query.to_regex("contaminación")]


@pytest.mark.parametrize("bad", ["a", "?", "x" * 201, "uno dos tres cuatro cinco seis siete ocho"])
def test_bad_search_text_is_rejected(bad):
    with pytest.raises(InputError):
        query.search_patterns(bad)


def test_empty_text_means_no_patterns():
    assert query.search_patterns(None) == [] and query.search_patterns("   ") == []


def test_clean_text_bounds_what_is_echoed_back():
    assert query.clean_text("  calidad \n\t  del    aire ") == "calidad del aire"
    assert query.clean_text(None) == ""


def test_dataset_id_accepts_catalog_url():
    assert query.normalize_dataset_id("https://datos.gob.es/catalogo/abc-123/resource/x?y=1") == "abc-123"
    assert query.normalize_dataset_id(" abc-123 ") == "abc-123"


@pytest.mark.parametrize("bad", ["", "ab", "a b c", "../etc/passwd", "abc/def", "abc?x=1", 'abc"def', "a" * 400])
def test_bad_dataset_id_is_rejected(bad):
    with pytest.raises(InputError):
        query.normalize_dataset_id(bad)


def test_publisher_is_uppercased_and_uri_accepted():
    assert query.normalize_publisher("l01280796") == "L01280796"
    assert query.normalize_publisher("http://datos.gob.es/recurso/sector-publico/org/Organismo/EA0042823") == "EA0042823"
    assert query.normalize_publisher(" ") is None
    with pytest.raises(InputError):
        query.normalize_publisher("EA00> <x")


def test_format_validation_and_aliases():
    assert query.normalize_format(".CSV") == "csv"
    assert {alias: query.normalize_format(alias) for alias in query._FORMAT_ALIASES} == {
        "jpg": "jpeg", "tif": "tiff", "htm": "html", "geopackage": "gpkg", "turtle": "ttl",
        "pc-axis": "px", "pcaxis": "px", "json-ld": "jsonld", "ical": "ics", "gz": "gzip",
        "shapefile": "shp", "nc": "netcdf", "text": "txt", "accdb": "mdb", "access": "mdb",
        "js": "javascript",
    }
    assert query.normalize_format("  ") is None and query.normalize_format(None) is None
    # 'format' casaría con el nodo con que el portal identifica todo formato MIME.
    for bad in ("text/csv", "c s v", "csv)", "a" * 30, 'csv"', "c|v", "c$", "format", "Format", ".format"):
        with pytest.raises(InputError):
            query.normalize_format(bad)


URI = "http://publications.europa.eu/resource/authority/file-type/"
# (formato pedido, valores reales del catálogo que debe reconocer, valores que NO debe reconocer)
FORMAT_CASES = [
    ("csv", [URI + "CSV", "text/csv", "CSV"], ["text/tab-separated-values", URI + "TSV"]),
    ("xlsx", [URI + "XLSX", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "Excel xlsx"],
     ["application/vnd.ms-excel", URI + "XLS", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"]),
    ("xls", [URI + "XLS", "application/vnd.ms-excel", "Excel xls"],
     [URI + "XLSX", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "Excel xlsx"]),
    ("excel", [URI + "XLS", URI + "XLSX", "application/vnd.ms-excel", "Excel xlsx", "XLSM",
               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"], ["text/csv"]),
    ("xml", [URI + "XML", "text/xml", "application/xml", "XML"],
     ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "application/vnd.google-earth.kml+xml",
      "application/rss+xml", "application/rdf+xml", "application/xhtml+xml", "application/vnd.ogc.wms_xml", URI + "RDF_XML"]),
    ("json", [URI + "JSON", "application/json", "application/x-json", "JSON"],
     ["application/vnd.geo+json", "application/ld+json", URI + "GEOJSON", URI + "GeoJSON"]),
    ("geojson", [URI + "GEOJSON", URI + "GeoJSON", "application/vnd.geo+json", "application/geo+json"], ["application/json"]),
    ("zip", [URI + "ZIP", "application/zip", "application/x-zip-compressed", "ZIP"],
     ["application/x-zipped-shp", "application/epub+zip", "application/gzip", URI + "GZIP"]),
    ("doc", ["application/msword", URI + "DOC"], ["application/vnd.openxmlformats-officedocument.wordprocessingml.document", URI + "DOCX"]),
    ("docx", [URI + "DOCX", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"], ["application/msword"]),
    ("tsv", [URI + "TSV", "text/tab-separated-values", "TSV"], ["text/csv"]),
    ("px", ["text/pc-axis", URI + "PX", URI + "PC_AXIS"], ["text/plain", "image/png"]),
    ("ods", [URI + "ODS", "application/vnd.oasis.opendocument.spreadsheet", "ODS"], ["application/vnd.oasis.opendocument.text"]),
    ("odt", ["application/vnd.oasis.opendocument.text", URI + "ODT"], ["application/vnd.oasis.opendocument.spreadsheet", URI + "ODS"]),
    ("txt", [URI + "TXT", "text/plain", "Plain text", "text/ascii"], ["text/csv", "text/html", "text/rtf"]),
    ("pdf", [URI + "PDF", "application/pdf", "PDF"], ["application/geo+pdf"]),
    ("html", [URI + "HTML", "text/html", "application/xhtml+xml", "XHTML"], ["text/xml"]),
    ("xhtml", [URI + "XHTML", "application/xhtml+xml", "XHTML"], ["text/html", URI + "HTML", "application/xml"]),
    ("shp", [URI + "SHP", "application/x-zipped-shp", "Esri shape"], ["application/zip"]),
    ("kml", [URI + "KML", "application/vnd.google-earth.kml+xml"], ["application/vnd.google-earth.kmz"]),
    ("kmz", [URI + "KMZ", "application/vnd.google-earth.kmz"], ["application/vnd.google-earth.kml+xml"]),
    ("wms", [URI + "WMS_SRVC", URI + "WMS", "text/wms", "application/vnd.ogc.wms_xml", "WMS"], ["text/wfs", URI + "WMTS"]),
    ("rdf", [URI + "RDF_XML", URI + "RDF", "application/rdf+xml", "RDF"], ["text/turtle", "application/xml", URI + "RDF_TURTLE"]),
    ("jpeg", [URI + "JPEG", "image/jpeg"], ["image/jp2", "image/png"]),
    ("png", [URI + "PNG", "image/png"], ["image/jpeg"]),
    ("gpkg", [URI + "GPKG", "application/geopackage+sqlite3"], ["application/zip"]),
    ("7z", [URI + "application/x-7z-compressed", URI + "7Z", "application/x-7z-compressed"], ["application/zip", URI + "ZIP"]),
    ("tiff", [URI + "TIFF", URI + "tif", "image/tiff"], ["image/png"]),
    ("ttl", ["text/turtle", "application/x-turtle", URI + "RDF_TURTLE", URI + "TTL"], ["application/rdf+xml", "text/n3"]),
    ("gml", [URI + "GML", "application/gml+xml"], ["application/xml", "application/vnd.google-earth.kml+xml"]),
    ("rss", [URI + "RSS", "application/rss+xml"], ["application/atom+xml"]),
    ("wfs", [URI + "WFS_SRVC", URI + "WFS", "text/wfs", "WFS"], ["text/wms", URI + "WMS_SRVC"]),
    ("sparql", [URI + "SPARQL", "application/sparql-query"], ["application/sparql-results+xml"]),
    ("gpx", [URI + "GPX", "application/gpx+xml"], ["application/xml"]),
    ("ics", [URI + "ICS", "text/calendar"], ["text/csv"]),
    ("atom", [URI + "ATOM", "application/atom+xml", "Atom feed"], ["application/rss+xml"]),
    ("mdb", [URI + "MDB", "application/msaccess", "text/ACCDB"], ["application/msword"]),
    ("dwg", [URI + "DWG", "image/vnd.dwg"], ["image/vnd.dgn"]),
    ("dgn", [URI + "DGN", "image/vnd.dgn"], ["image/vnd.dwg"]),
    ("jsonld", [URI + "JSON_LD", "application/ld+json"], ["application/json", "application/vnd.geo+json"]),
    ("n3", [URI + "N3", "text/rdf+n3", "text/n3"], ["text/turtle"]),
    ("parquet", [URI + "PARQUET", "application/vnd.apache.parquet"], ["application/json"]),
    ("svg", [URI + "SVG", "image/svg+xml"], ["image/png"]),
    ("dbf", [URI + "DBF", URI + "dBase", "application/dbf"], ["application/x-zipped-shp"]),
    ("rar", [URI + "RAR", "application/x-rar-compressed"], ["application/x-zip-compressed"]),
    ("epub", [URI + "EPUB", "application/epub+zip"], ["application/zip"]),
    ("tmx", [URI + "TMX", "application/x-tmx+xml"], ["application/x-tbx+xml"]),
    ("tbx", [URI + "TBX", "application/x-tbx+xml"], ["application/x-tmx+xml"]),
    ("georss", [URI + "GEORSS", "text/xml+georss"], ["text/xml", "application/rss+xml"]),
    # Formatos fuera de la tabla: se exige el nombre exacto.
    ("javascript", ["application/javascript", "application/x-javascript"], ["application/json", "application/ecmascript"]),
    ("xlsm", ["XLSM", URI + "XLSM"], ["Excel xlsx", URI + "XLS"]),
]


def test_every_format_in_the_table_has_a_case():
    assert set(query._FORMATS) <= {case[0] for case in FORMAT_CASES}


@pytest.mark.parametrize("fmt, accepted, rejected", FORMAT_CASES)
def test_format_expressions_recognise_real_catalogue_values(fmt, accepted, rejected):
    uri_expression, mime_expression = query.format_expressions(fmt)

    def matches(value: str) -> bool:
        # Igual que el filtro: la URI se compara con una expresión y la etiqueta con otra.
        expression = uri_expression if value.startswith("http") else mime_expression
        return bool(re.search(expression, value, re.IGNORECASE))

    assert all(matches(value) for value in accepted), [v for v in accepted if not matches(v)]
    assert not any(matches(value) for value in rejected), [v for v in rejected if matches(v)]


def test_format_expressions_are_safe_inside_a_sparql_string():
    known = ["csv", "desconocido", "a-b"] + sorted(query._FORMATS)
    for fmt in known:
        for expression in query.format_expressions(fmt):
            assert not set(expression) & set('"\\\n{}?'), (fmt, expression)
            re.compile(expression)


def test_format_filters_look_at_distributions():
    for_datasets = query.dataset_format_filter("csv")
    assert for_datasets.startswith(
        "?item <http://www.w3.org/ns/dcat#distribution> ?dist . ?dist <http://purl.org/dc/terms/format> ?fmt . "
    )
    for_files = query.distribution_format_filter("csv")
    assert for_files.startswith("?item <http://purl.org/dc/terms/format> ?fmt . ")
    for where in (for_datasets, for_files):
        assert 'regex(str(?fmt),"[/#](csv)$","i") || regex(str(?fval),"(^|/)(x-|)csv$","i")' in where
        assert "OPTIONAL { ?fmt <http://www.w3.org/1999/02/22-rdf-syntax-ns#value> ?fval }" in where


def test_date_validation():
    assert query.normalize_date("2026-12-01", "x") == date(2026, 12, 1)
    assert query.normalize_date("2026-12-01T10:00:00Z", "x") == date(2026, 12, 1)
    for bad in ("01/12/2026", "2026-13-01", "ayer", "0001-01-01"):
        with pytest.raises(InputError):
            query.normalize_date(bad, "x")


def test_theme_resolution_by_id_name_or_uri():
    themes = {"medio-ambiente": "Medio ambiente", "salud": "Salud", "cultura-ocio": "Cultura y ocio",
              "medio-rural-pesca": "Medio Rural"}
    assert query.resolve_theme("Medio Ambiente", themes) == "medio-ambiente"
    assert query.resolve_theme("SALUD", themes) == "salud"
    # Nombres que no coinciden con su identificador: solo se resuelven por la etiqueta.
    assert query.resolve_theme("cultura y ocio", themes) == "cultura-ocio"
    assert query.resolve_theme("Medio rural", themes) == "medio-rural-pesca"
    assert query.resolve_theme("http://datos.gob.es/kos/sector-publico/sector/salud", themes) == "salud"
    with pytest.raises(InputError) as error:
        query.resolve_theme("deportes extremos", themes)
    assert "medio-ambiente" in str(error.value)


def test_plan_title_only_uses_documented_route_without_where():
    plan = query.plan_search(patterns=["aire"])
    assert plan.path == "/catalog/dataset/title/aire.json"
    assert plan.params == {"_view": "basic", "_properties": "title,description,publisher,theme,modified"}
    assert plan.by_date is False


def test_plan_combines_filters_in_where():
    plan = query.plan_search(patterns=["calidad", "aire", "madrid"], theme="salud", publisher="EA0042823")
    assert plan.path == "/catalog/dataset/title/calidad.json"
    where = plan.params["_where"]
    assert "?item <http://www.w3.org/ns/dcat#theme> <http://datos.gob.es/kos/sector-publico/sector/salud>" in where
    assert "?item <http://purl.org/dc/terms/publisher> <http://datos.gob.es/recurso/sector-publico/org/Organismo/EA0042823>" in where
    # La primera palabra va en la ruta; el resto, en el filtro.
    assert 'FILTER(regex(str(?titulo),"aire","i") && regex(str(?titulo),"madrid","i"))' in where
    assert '"calidad"' not in where


def test_plan_route_priority():
    by_theme = query.plan_search(patterns=[], theme="salud", publisher="EA0042823")
    assert by_theme.path == "/catalog/dataset/theme/salud.json"
    assert "dcat#theme" not in by_theme.params["_where"] and "Organismo/EA0042823>" in by_theme.params["_where"]
    by_publisher = query.plan_search(patterns=[], publisher="EA0042823")
    assert by_publisher.path == "/catalog/dataset/publisher/EA0042823.json" and "_where" not in by_publisher.params
    assert query.plan_search(patterns=[]).path == "/catalog/dataset.json"


@pytest.mark.parametrize("extra", [{}, {"patterns": ["paro"]}, {"theme": "salud"}, {"publisher": "EA0042823"}])
def test_plan_expresses_format_over_distributions_on_every_route(extra):
    arguments = {"patterns": [], **extra}
    plan = query.plan_search(fmt="csv", until=date(2026, 1, 1), **arguments)
    assert "/format/" not in plan.path and "/modified/" not in plan.path
    assert query.dataset_format_filter("csv") in plan.params["_where"]
    alone = query.plan_search(fmt="csv", **arguments)
    assert alone.params["_where"].endswith(query.dataset_format_filter("csv"))
    assert "_orderBy" not in alone.params and not alone.by_date


XSD = "http://www.w3.org/2001/XMLSchema#"
MODIFIED = "?item <http://purl.org/dc/terms/modified> ?mod"
BY_DATE = 'DESC(IF(bound(?mod) && str(?mod) < "2026-12-14", str(?mod), "0")) ?item'


def instant(stamp: str) -> str:
    return f'"{stamp}"^^<{XSD}dateTime>'


def test_plan_filters_dates_by_day_in_local_time_and_sorts():
    today = date(2026, 12, 13)
    ranged = query.plan_search(patterns=["aire"], since=date(2026, 11, 1), until=date(2026, 12, 12), today=today)
    assert ranged.path == "/catalog/dataset/title/aire.json" and ranged.by_date
    # Fechas sin hora: se compara el día. Fechas con hora: el instante, contra la medianoche
    # peninsular (el límite superior es la medianoche del día siguiente, excluida).
    assert ranged.params["_where"] == (
        f"{MODIFIED} FILTER(IF(datatype(?mod) = <{XSD}date>, "
        'str(?mod) >= "2026-11-01" && str(?mod) <= "2026-12-12", '
        f'?mod >= {instant("2026-11-01T00:00:00+01:00")} && ?mod < {instant("2026-12-13T00:00:00+01:00")}))'
    )
    summer = query.plan_search(patterns=[], since=date(2026, 6, 1), today=today)
    assert summer.params["_where"] == (
        f"{MODIFIED} FILTER(IF(datatype(?mod) = <{XSD}date>, "
        f'str(?mod) >= "2026-06-01", ?mod >= {instant("2026-06-01T00:00:00+02:00")}))'
    )
    until = query.plan_search(patterns=[], until=date(2020, 1, 1), today=today)
    assert until.by_date and until.params["_where"] == (
        f"{MODIFIED} FILTER(IF(datatype(?mod) = <{XSD}date>, "
        f'str(?mod) <= "2020-01-01", ?mod < {instant("2020-01-02T00:00:00+01:00")}))'
    )
    one_day = query.plan_search(patterns=[], since=date(2026, 6, 30), until=date(2026, 6, 30), today=today)
    assert 'str(?mod) >= "2026-06-30" && str(?mod) <= "2026-06-30"' in one_day.params["_where"]
    assert f'?mod < {instant("2026-07-01T00:00:00+02:00")}' in one_day.params["_where"]
    for plan in (ranged, summer, until, one_day):
        # Siempre el mismo orden: las fechas posteriores a hoy (errores del origen) y los
        # datasets sin fecha van al final, se pida o no un límite superior.
        assert plan.params["_orderBy"] == BY_DATE
        assert not {"_sort", "min-modified", "max-modified"} & set(plan.params)


def test_plan_treats_tomorrow_as_a_future_date(monkeypatch):
    monkeypatch.setattr(query, "today_local", lambda: date(2026, 6, 30))
    plan = query.plan_search(patterns=[], recent_first=True)
    assert 'str(?mod) < "2026-07-01"' in plan.params["_orderBy"], "hoy entra entero; mañana ya es futuro"


def test_plan_recent_first_sorts_without_excluding_undated_datasets():
    plain = query.plan_search(patterns=["aire"])
    assert "_orderBy" not in plain.params and "_sort" not in plain.params
    recent = query.plan_search(patterns=["aire"], recent_first=True, today=date(2026, 12, 13))
    assert recent.by_date and recent.params["_where"] == "OPTIONAL { ?item <http://purl.org/dc/terms/modified> ?mod }"
    assert recent.params["_orderBy"] == BY_DATE
    assert BY_DATE.endswith(" ?item"), "el desempate por ?item hace estable la paginación"


def test_plan_joins_every_filter_in_a_fixed_order():
    plan = query.plan_search(
        patterns=["calidad", "aire"], theme="salud", publisher="EA0042823", fmt="csv",
        since=date(2026, 1, 1), recent_first=True, today=date(2026, 12, 12),
    )
    parts = plan.params["_where"].split(" . ")
    assert parts[0].endswith("sector/salud>") and parts[1].endswith("Organismo/EA0042823>")
    assert parts[2].startswith("?item <http://purl.org/dc/terms/title> ?titulo FILTER(")
    assert parts[3] == "?item <http://www.w3.org/ns/dcat#distribution> ?dist"
    assert parts[-1].startswith("?item <http://purl.org/dc/terms/modified> ?mod FILTER(")
    assert plan.params["_where"].count("OPTIONAL") == 1, "con filtro de fechas la fecha no es opcional"


def test_plan_rejects_invalid_combinations():
    with pytest.raises(InputError):
        query.plan_search(patterns=[], since=date(2026, 2, 1), until=date(2026, 1, 1))
    with pytest.raises(InputError):
        query.plan_search(patterns=[], theme="salud> <x")


# --- Añadidos de la verificación final ---------------------------------------


def test_a_sign_on_its_own_is_not_a_search_word():
    expected = [query.to_regex("calidad"), query.whole_word(query.to_regex("aire"))]
    for text in ("calidad - aire", "calidad + aire", "calidad : aire", "calidad ( aire )", "calidad . aire"):
        assert query.search_patterns(text) == expected, text


def test_exact_phrase_ignores_every_kind_of_quote_and_sign_around_it():
    plain = query.prepare_search("gas natural", exact_phrase=True)
    assert plain == ("gas natural", [query.whole_word(query.to_regex("gas natural"), end=False)])
    for wrapped in ("“gas natural”", "‘gas natural’", "« gas natural »", "[gas natural]", "{gas natural}", "¡gas natural!", "gas natural;"):
        assert query.prepare_search(wrapped, exact_phrase=True) == plain, wrapped


@pytest.mark.parametrize("bad", ["a?", "5%", "x.", "¿y?"])
def test_one_letter_or_digit_with_signs_is_rejected(bad):
    with pytest.raises(InputError, match="al menos 2"):
        query.search_patterns(bad)


def test_word_limit_at_its_edge():
    assert len(query.search_patterns("uno dos tres cuatro cinco seis")) == config.MAX_SEARCH_WORDS
    with pytest.raises(InputError, match="Demasiadas palabras"):
        query.search_patterns("uno dos tres cuatro cinco seis siete")


def test_excel_includes_macro_workbooks_declared_with_a_code():
    uri_expression, _mime = query.format_expressions("excel")
    assert re.search(uri_expression, URI + "XLSM", re.IGNORECASE)
