"""Validación de entradas y construcción de consultas a la API.

Todo texto que llega del modelo se trata como no fiable. La API interpreta el texto
de búsqueda como una EXPRESIÓN REGULAR (sin distinguir mayúsculas pero sí acentos) y
un paréntesis o un '?' sueltos la hacen fallar con HTTP 500; además parte de los
filtros se combinan con un patrón SPARQL (parámetro ``_where``). Por eso aquí:

* el texto libre se convierte carácter a carácter en una expresión regular literal,
  sin que ningún carácter del usuario llegue como metacarácter ni pueda cerrar la
  cadena SPARQL en la que se inserta (los únicos metacaracteres los pone este módulo);
* identificadores, códigos y fechas se validan contra patrones estrictos antes de
  usarse en una ruta o en una URI.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from urllib.parse import quote

from . import config
from .client import build_path
from .normalize import local_midnight, today_local


class InputError(ValueError):
    """Entrada no válida; el mensaje explica al modelo cómo corregirla."""


# --- Texto de búsqueda -------------------------------------------------------

_VOWEL_CLASSES = {
    "a": "[aáà]", "e": "[eéè]", "i": "[iíï]", "o": "[oóò]", "u": "[uúü]",
}
_ACCENT_BASE = {
    "á": "a", "à": "a", "é": "e", "è": "e", "í": "i", "ï": "i",
    "ó": "o", "ò": "o", "ú": "u", "ü": "u",
}
# Metacaracteres que se pueden hacer literales con una clase de un solo carácter.
# Las llaves no están: la API falla con HTTP 500 si ve una llave, incluso dentro de una clase.
_CLASSABLE = set("+*?()|$.")
# Signos que ya son literales fuera de una clase de caracteres.
_PLAIN_PUNCTUATION = set("-_,:'’ºª·")
_STOPWORDS = {
    "a", "al", "con", "de", "del", "e", "el", "en", "la", "las", "lo", "los",
    "o", "para", "por", "que", "se", "su", "un", "una", "y",
}
# Público: el buscador SPARQL aplica la misma lista.
STOPWORDS = _STOPWORDS
_TRIM = ".,;:!?¿¡()[]{}\"'«»“”‘’"
# Cualquier carácter que no forme parte de una palabra (la búsqueda no distingue mayúsculas).
_NOT_WORD = "[^a-z0-9áàéèíïóòúüñç·]"
_PLURAL = "(s|es|)"


def clean_text(text: str | None) -> str:
    """Texto en forma canónica (NFC), sin caracteres invisibles y con espacios compactados."""
    if text is None:
        return ""
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFC", text))
    # Los caracteres de control y de formato (espacio de ancho cero, BOM, guion opcional)
    # no se ven en el texto que se devuelve y alterarían la búsqueda.
    text = "".join(c for c in text if unicodedata.category(c) not in ("Cc", "Cf"))
    return re.sub(r" +", " ", text).strip()


def _is_known(char: str) -> bool:
    """Indica si to_regex() sabe expresar el carácter como literal."""
    return char.isalnum() or char.isspace() or char in _CLASSABLE or char in _PLAIN_PUNCTUATION


def to_regex(text: str) -> str:
    """Convierte texto literal en una expresión regular que lo busca tal cual.

    Las vocales casan con o sin tilde, de modo que 'poblacion' encuentra 'población'.
    Una racha de caracteres que no son letra, dígito, espacio ni un signo conocido se
    sustituye por «uno o más caracteres que no son de palabra»: casa con esos mismos
    signos sin riesgo de inyección y sin poder tragarse una letra o un dígito.
    """
    parts: list[str] = []
    for char in text.lower():
        base = _ACCENT_BASE.get(char, char)
        if base in _VOWEL_CLASSES:
            parts.append(_VOWEL_CLASSES[base])
        elif char.isalnum():
            parts.append(char)
        elif char.isspace():
            if parts and parts[-1] != " ":
                parts.append(" ")
        elif char in _CLASSABLE:
            parts.append(f"[{char}]")
        elif char in _PLAIN_PUNCTUATION:
            parts.append(char)
        elif not parts or parts[-1] != _NOT_WORD + "+":
            parts.append(_NOT_WORD + "+")
    return "".join(parts).strip()


def whole_word(pattern: str, *, start: bool = True, end: bool = True) -> str:
    """Exige que ``pattern`` empiece y/o acabe en límite de palabra (con plural opcional).

    Sin esto una sigla casa dentro de cualquier palabra: 'ine' en 'línea' o 'jardines'.
    Se escribe con alternativas vacías, sin '?', porque la API trata '?x' como variable.
    """
    head = f"(^|{_NOT_WORD})" if start else ""
    tail = f"{_PLURAL}($|{_NOT_WORD})" if end else ""
    return f"{head}{pattern}{tail}"


def _is_short(word: str) -> bool:
    """Palabra corta (sigla o similar): se cuentan solo sus letras y dígitos."""
    return 1 <= sum(1 for c in word if c.isalnum()) <= config.WHOLE_WORD_MAX_CHARS


def _checked(pattern: str) -> str:
    if len(quote(pattern, safe="")) > config.MAX_PATTERN_URL_CHARS:
        raise InputError(
            "El texto de búsqueda genera una consulta demasiado larga para datos.gob.es. "
            "Usa menos palabras y solo letras y números."
        )
    return pattern


def prepare_search(text: str | None, *, exact_phrase: bool = False) -> tuple[str, list[str]]:
    """Devuelve ``(texto que realmente se busca, expresiones regulares)``.

    Por defecto cada palabra es una expresión (deben aparecer todas en el título, en
    cualquier orden) y los signos desconocidos separan palabras. Con ``exact_phrase``
    el texto completo, sin los signos de los extremos, es una única expresión. Las
    palabras de hasta ``WHOLE_WORD_MAX_CHARS`` letras casan solo como palabra completa;
    en una frase exacta eso se aplica a la primera y a la última palabra.
    """
    text = clean_text(text)
    if not text:
        return "", []
    if exact_phrase:
        # Un texto hecho solo de signos queda vacío y se rechaza abajo, como sin frase exacta.
        text = text.strip(_TRIM + " ")
    if len(text) > config.MAX_SEARCH_CHARS:
        raise InputError(
            f"El texto de búsqueda es demasiado largo (máximo {config.MAX_SEARCH_CHARS} caracteres)."
        )
    if sum(1 for c in text if c.isalnum()) < 2:
        raise InputError("El texto de búsqueda debe tener al menos 2 letras o números.")

    if exact_phrase:
        tokens = text.split(" ")
        pattern = whole_word(to_regex(text), start=_is_short(tokens[0]), end=_is_short(tokens[-1]))
        return text, [_checked(pattern)]

    words: list[str] = []
    separated = "".join(c if _is_known(c) else " " for c in text)
    # Coma, dos puntos y barra vertical separan también, salvo entre dos cifras ('1,5', '1:50.000').
    separated = re.sub(r"(?<!\d)[,:|]|[,:|](?!\d)", " ", separated)
    for raw in separated.split():
        word = raw.strip(_TRIM)
        if not any(c.isalnum() for c in word):
            continue
        if word.lower() not in {w.lower() for w in words}:
            words.append(word)
    significant = [w for w in words if w.lower() not in _STOPWORDS]
    words = significant or words
    if not words:
        raise InputError("El texto de búsqueda no contiene ninguna palabra utilizable.")
    if len(words) > config.MAX_SEARCH_WORDS:
        raise InputError(
            f"Demasiadas palabras en la búsqueda (máximo {config.MAX_SEARCH_WORDS}). "
            "Usa solo las más distintivas."
        )
    # La palabra más larga va en la ruta: suele ser la más selectiva.
    words.sort(key=len, reverse=True)
    patterns = [
        _checked(whole_word(to_regex(w)) if _is_short(w) else to_regex(w)) for w in words
    ]
    return text, patterns


def search_patterns(text: str | None, *, exact_phrase: bool = False) -> list[str]:
    """Solo las expresiones de :func:`prepare_search`."""
    return prepare_search(text, exact_phrase=exact_phrase)[1]


def fold(text: str) -> str:
    """Forma comparable de un texto: minúsculas, sin tildes ni signos."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", plain).strip()


# --- Identificadores y filtros ----------------------------------------------

_DATASET_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._~-]{2,299}")
_PUBLISHER_RE = re.compile(r"[A-Za-z0-9]{5,15}")
_FORMAT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,19}")
_THEME_SLUG_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,60}")


def normalize_dataset_id(value: str) -> str:
    """Acepta el id de un dataset o su URL del catálogo y devuelve el id validado."""
    text = (value or "").strip()
    marker = "/catalogo/"
    if marker in text:
        text = text.split(marker, 1)[1]
        text = re.split(r"[/?#]", text, maxsplit=1)[0]
    if not _DATASET_ID_RE.fullmatch(text):
        raise InputError(
            "Identificador de dataset no válido. Usa el campo 'id' que devuelve "
            "buscar_datasets (por ejemplo 'l01280796-calidad-del-aire-estaciones-de-control1')."
        )
    return text


def normalize_publisher(value: str | None) -> str | None:
    """Código de organismo (DIR3), p. ej. 'EA0042823'. Admite también su URI."""
    if value is None or not value.strip():
        return None
    text = value.strip().rstrip("/").rsplit("/", 1)[-1]
    if not _PUBLISHER_RE.fullmatch(text):
        raise InputError(
            "Código de publicador no válido. Debe ser el código del organismo que aparece "
            "en el campo 'publicador' de los resultados (por ejemplo 'EA0042823' para el INE)."
        )
    # La API distingue mayúsculas en este código.
    return text.upper()


_FORMAT_ALIASES = {
    "jpg": "jpeg", "tif": "tiff", "htm": "html", "geopackage": "gpkg", "turtle": "ttl",
    "pc-axis": "px", "pcaxis": "px", "json-ld": "jsonld", "ical": "ics", "gz": "gzip",
    "shapefile": "shp", "nc": "netcdf", "text": "txt", "accdb": "mdb", "access": "mdb",
    "js": "javascript",
}
# Cada organismo declara el formato a su manera: con un código del vocabulario europeo
# de tipos de fichero (.../file-type/CSV) o con un tipo MIME o una etiqueta libre
# ('text/csv', 'Excel xlsx'). Para cada formato: (códigos europeos, expresión sobre el
# tipo MIME o la etiqueta). Tabla construida a partir de los valores reales del catálogo.
# Las expresiones no llevan comillas, barras invertidas ni '?' (ver whole_word).
_FORMATS: dict[str, tuple[str, str]] = {
    "7z": ("7z|x-7z-compressed", "7z"),
    "atom": ("atom", "atom[+]xml$|^atom feed$"),
    "dbf": ("dbf|dbase", "(^|/)dbf$"),
    "dgn": ("dgn", "vnd[.]dgn$"),
    "doc": ("doc", "msword$"),
    "docx": ("docx", "wordprocessingml[.]document$"),
    "dwg": ("dwg", "vnd[.]dwg$"),
    "epub": ("epub", "epub[+]zip$"),
    "excel": ("xlsx|xls|xlsm", "spreadsheetml[.]sheet$|ms-excel$|^excel |^xlsm$"),
    "georss": ("georss", "georss$"),
    "geojson": ("geojson", "geo[+]json$"),
    "gml": ("gml", "gml[+]xml$"),
    "gpkg": ("gpkg", "geopackage"),
    "gpx": ("gpx", "gpx[+]xml$"),
    "html": ("html", "(^|/)(x|)html([+]xml|)$"),
    "ics": ("ics", "text/calendar$"),
    "json": ("json", "(^|/)(x-|)json$"),
    "jsonld": ("json_ld", "ld[+]json$"),
    "kml": ("kml", "kml[+]xml$"),
    "kmz": ("kmz", "[.]kmz$"),
    "mdb": ("mdb", "msaccess$|accdb$"),
    "n3": ("n3", "(^|[/+])n3$"),
    "ods": ("ods", "opendocument[.]spreadsheet$|^ods$"),
    "odt": ("odt", "opendocument[.]text$"),
    "parquet": ("parquet", "parquet$"),
    "px": ("px|pc_axis", "pc-axis$"),
    "rar": ("rar", "rar(-compressed|)$"),
    "rdf": ("rdf|rdf_xml", "rdf[+]xml$|^rdf$"),
    "rss": ("rss", "rss[+]xml$"),
    "shp": ("shp", "zipped-shp$|^esri shape$"),
    "sparql": ("sparql", "sparql-query$"),
    "svg": ("svg", "svg[+]xml$"),
    "tbx": ("tbx", "tbx[+]xml$"),
    "tiff": ("tiff|tif", "(^|/)tiff$"),
    "tmx": ("tmx", "tmx[+]xml$"),
    "tsv": ("tsv", "tab-separated-values$|(^|/)tsv$"),
    "ttl": ("ttl|rdf_turtle", "turtle$"),
    "txt": ("txt", "text/plain$|^plain text$|text/ascii$"),
    "wfs": ("wfs|wfs_srvc", "(^|/)wfs$"),
    "wms": ("wms|wms_srvc", "(^|/)wms$|wms_xml$"),
    "xhtml": ("xhtml", "(^|/)xhtml([+]xml|)$"),
    "xls": ("xls", "ms-excel$|(^| )xls$"),
    "xlsx": ("xlsx", "spreadsheetml[.]sheet$|xlsx$"),
    "zip": ("zip", "(^|/)(x-|)zip(-compressed|)$"),
}


def normalize_format(value: str | None) -> str | None:
    """Formato validado y en su forma canónica ('.JPG' -> 'jpeg')."""
    if value is None or not value.strip():
        return None
    text = value.strip().lstrip(".").lower()
    # 'format' es el último segmento de la URI con que el portal identifica cualquier
    # formato declarado como tipo MIME: como filtro casaría con casi todos los ficheros.
    if not _FORMAT_RE.fullmatch(text) or text == "format":
        raise InputError(
            "Formato no válido. Usa una extensión simple como 'csv', 'json', 'xlsx', 'xml' o 'pdf'."
        )
    return _FORMAT_ALIASES.get(text, text)


def format_expressions(fmt: str) -> tuple[str, str]:
    """Expresiones que reconocen un formato: (sobre la URI del código, sobre el tipo MIME).

    Para un formato fuera de la tabla se exige el nombre exacto ('pdf' casa
    'application/pdf' pero no 'application/geo+pdf'). ``fmt`` ya está validado.
    """
    codes, mime = _FORMATS.get(fmt, (fmt, f"(^|/)(x-|){fmt}$"))
    return f"[/#]({codes})$", mime


def _format_condition(fmt: str) -> str:
    uri, mime = format_expressions(fmt)
    return (
        f"OPTIONAL {{ ?fmt <{config.RDF_VALUE}> ?fval }} "
        f'FILTER(regex(str(?fmt),"{uri}","i") || regex(str(?fval),"{mime}","i"))'
    )


def dataset_format_filter(fmt: str) -> str:
    """Patrón ``_where`` para datasets con algún fichero declarado en ese formato."""
    return (
        f"?item <{config.DCAT}distribution> ?dist . ?dist <{config.DCT}format> ?fmt . "
        + _format_condition(fmt)
    )


def distribution_format_filter(fmt: str) -> str:
    """Patrón ``_where`` que filtra las distribuciones de un dataset por formato."""
    return f"?item <{config.DCT}format> ?fmt . " + _format_condition(fmt)


def normalize_date(value: str | None, name: str) -> date | None:
    if value is None or not value.strip():
        return None
    text = value.strip()[:10]
    try:
        parsed = date.fromisoformat(text)
    except ValueError:
        raise InputError(f"'{name}' debe ser una fecha con formato AAAA-MM-DD.") from None
    if not 1900 <= parsed.year <= 2200:
        raise InputError(f"'{name}' está fuera del rango de años admitido.")
    return parsed


def resolve_theme(value: str | None, themes: dict[str, str]) -> str | None:
    """Devuelve el identificador de una temática a partir de su id o de su nombre."""
    if value is None or not value.strip():
        return None
    text = value.strip()
    if text.startswith(config.THEME_URI_PREFIX):
        text = text[len(config.THEME_URI_PREFIX):].strip("/")
    if text.lower() in themes:
        return text.lower()
    wanted = fold(text)
    for slug, label in themes.items():
        if wanted in (fold(slug), fold(label)):
            return slug
    options = ", ".join(sorted(themes)) if themes else "(usa listar_tematicas)"
    raise InputError(f"Temática '{text[:60]}' no reconocida. Valores válidos: {options}.")


def valid_theme_slug(slug: str) -> bool:
    return bool(_THEME_SLUG_RE.fullmatch(slug))


# --- Plan de búsqueda --------------------------------------------------------

SEARCH_PROPERTIES = "title,description,publisher,theme,modified"
_XSD = "http://www.w3.org/2001/XMLSchema#"


@dataclass
class SearchPlan:
    path: str
    params: dict[str, str] = field(default_factory=dict)
    by_date: bool = False


def _title_filter(patterns: list[str]) -> str:
    # Los patrones salen de to_regex(): no pueden contener comillas ni barras invertidas.
    conditions = " && ".join(f'regex(str(?titulo),"{p}","i")' for p in patterns)
    return f"?item <{config.DCT}title> ?titulo FILTER({conditions})"


def _modified_filter(since: date | None, until: date | None) -> str:
    """Filtro por día de modificación, ambos extremos incluidos, en hora peninsular.

    El catálogo mezcla fechas sin hora y fechas con hora. Las primeras se comparan como
    texto con el día pedido; las segundas, como instante contra la medianoche peninsular,
    que es como luego se muestran. Así el día que filtra es siempre el que se ve.
    """
    days: list[str] = []
    instants: list[str] = []
    if since is not None:
        days.append(f'str(?mod) >= "{since.isoformat()}"')
        instants.append(f'?mod >= "{local_midnight(since)}"^^<{_XSD}dateTime>')
    if until is not None:
        days.append(f'str(?mod) <= "{until.isoformat()}"')
        following = local_midnight(until + timedelta(days=1))
        instants.append(f'?mod < "{following}"^^<{_XSD}dateTime>')
    return (
        f"?item <{config.DCT}modified> ?mod "
        f"FILTER(IF(datatype(?mod) = <{_XSD}date>, {' && '.join(days)}, {' && '.join(instants)}))"
    )


# Público: el buscador SPARQL usa el mismo filtro de fechas.
modified_filter = _modified_filter


def plan_search(
    *,
    patterns: list[str],
    theme: str | None = None,
    publisher: str | None = None,
    fmt: str | None = None,
    since: date | None = None,
    until: date | None = None,
    recent_first: bool = False,
    today: date | None = None,
) -> SearchPlan:
    """Elige la ruta documentada de la API y expresa el resto de filtros.

    Cada filtro tiene una ruta propia y la API no los combina por sí misma: se usa
    una ruta como base (título, temática o publicador) y los demás filtros viajan en
    ``_where`` (patrón SPARQL sobre ``?item``). Todos los valores llegan ya validados.

    Con filtro de fechas o ``recent_first`` el resultado se ordena por fecha de
    modificación descendente; las fechas posteriores a hoy (errores del origen) y los
    datasets sin fecha van al final. Se ordena por el texto de la fecha y no por su
    valor porque la API no sabe ordenar juntas las fechas con hora y sin ella.
    """
    if since and until and since > until:
        raise InputError("'modificado_desde' no puede ser posterior a 'modificado_hasta'.")
    if theme is not None and not valid_theme_slug(theme):
        raise InputError("Identificador de temática no válido.")

    where: list[str] = []
    params: dict[str, str] = {"_view": "basic", "_properties": SEARCH_PROPERTIES}

    rest: list[str] = []
    if patterns:
        base = "title"
        path = build_path("catalog", "dataset", "title", patterns[0])
        rest = patterns[1:]
    elif theme is not None:
        base = "theme"
        path = build_path("catalog", "dataset", "theme", theme)
    elif publisher is not None:
        base = "publisher"
        path = build_path("catalog", "dataset", "publisher", publisher)
    else:
        base = "all"
        path = build_path("catalog", "dataset")

    if theme is not None and base != "theme":
        where.append(f"?item <{config.DCAT}theme> <{config.THEME_URI_PREFIX}{theme}>")
    if publisher is not None and base != "publisher":
        where.append(f"?item <{config.DCT}publisher> <{config.PUBLISHER_URI_PREFIX}{publisher}>")
    if rest:
        where.append(_title_filter(rest))
    if fmt is not None:
        where.append(dataset_format_filter(fmt))

    by_date = recent_first or since is not None or until is not None
    if since is not None or until is not None:
        where.append(_modified_filter(since, until))
    elif recent_first:
        # Opcional: ordenar no debe excluir los datasets que no declaran fecha.
        where.append(f"OPTIONAL {{ ?item <{config.DCT}modified> ?mod }}")
    if by_date:
        tomorrow = ((today or today_local()) + timedelta(days=1)).isoformat()
        params["_orderBy"] = (
            f'DESC(IF(bound(?mod) && str(?mod) < "{tomorrow}", str(?mod), "0")) ?item'
        )

    if where:
        params["_where"] = " . ".join(where)
    return SearchPlan(path=path, params=params, by_date=by_date)
