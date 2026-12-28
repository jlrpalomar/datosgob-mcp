"""Construcción de consultas al punto SPARQL de datos.gob.es (Virtuoso).

La búsqueda de texto usa el índice de texto completo de Virtuoso (``bif:contains``),
que responde en menos de un segundo pero tiene dos particularidades medidas:

* distingue tildes: 'trafico' y 'tráfico' son palabras distintas. Por eso cada palabra
  se busca con sus variantes con y sin tilde, unidas con OR;
* casa palabras completas; para que 'contamina' encuentre 'contaminación' las palabras
  largas se buscan como prefijo ('contamina*').

Seguridad: ningún texto del usuario llega tal cual. Las palabras se reducen a letras y
dígitos (``str.isalnum``) antes de ponerlas entre comillas, así que no pueden contener
comillas, barras invertidas ni operadores; los demás valores (temática, publicador,
formato, fechas, ids) llegan validados por :mod:`query`. La frase exacta reutiliza la
expresión regular literal de :func:`query.prepare_search`, que tampoco lleva comillas
ni barras invertidas.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta

from . import config, query
from .normalize import today_local

DCAT = config.DCAT
DCT = config.DCT
DATASET_URI_PREFIX = config.CATALOG_URL + "/"

_TEXT_FIELDS = (f"<{DCT}title>", f"<{DCT}description>", f"<{DCAT}keyword>")
_TITLE_ONLY = (f"<{DCT}title>",)
_ACCENTED = {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú"}
# Palabras vacías inglesas: muchas descripciones están en inglés y, buscadas en todo el
# catálogo, alargan la consulta (medido: 'or' la lleva de 0,2 s a más de 15 s).
_FOREIGN_STOPWORDS = {
    "the", "of", "and", "or", "to", "in", "for", "on", "by", "with", "at", "from", "an", "is",
}


@dataclass
class TextSearch:
    """Texto de búsqueda preparado para el índice de texto completo."""

    searched: str
    words: list[str]
    phrase_regex: str | None = None
    fields: tuple[str, ...] = _TEXT_FIELDS
    title_only: bool = False


def _plain(word: str) -> str:
    """Minúsculas sin tildes (conserva la ñ, que en castellano cambia la palabra)."""
    out = []
    for char in unicodedata.normalize("NFC", word.lower()):
        if char == "ñ":
            out.append(char)
            continue
        base = unicodedata.normalize("NFD", char)[0]
        out.append(base)
    return "".join(out)


def variants(word: str) -> list[str]:
    """Formas de una palabra con y sin tilde, sin repetidos y en orden estable.

    Una palabra castellana lleva como mucho una tilde, así que basta con la forma sin
    tildes, la forma con cada vocal acentuada y, si tiene u, con diéresis. También la
    forma tal como se escribió y, si tiene ñ, la forma con n (por si se tecleó sin ella
    o la fuente la omitió).
    """
    typed = unicodedata.normalize("NFC", word.lower())
    base = _plain(typed)
    forms = [typed, base]
    for index, char in enumerate(base):
        if char in _ACCENTED:
            forms.append(base[:index] + _ACCENTED[char] + base[index + 1:])
        if char == "u":
            forms.append(base[:index] + "ü" + base[index + 1:])
        if char == "n":
            forms.append(base[:index] + "ñ" + base[index + 1:])
    if "ñ" in base:
        forms.append(base.replace("ñ", "n"))
    seen: list[str] = []
    for form in forms:
        if form not in seen:
            seen.append(form)
    return seen


def _is_number(word: str) -> bool:
    return all(c.isdigit() for c in word)


def word_expression(word: str) -> str:
    """Expresión de ``bif:contains`` para una palabra: sus variantes unidas con OR.

    Las palabras de ``PREFIX_MIN_CHARS`` letras o más se buscan como prefijo. Las más
    cortas casan como palabra completa o con su plural (s, es), como en la API.
    """
    terms: list[str] = []
    long_word = len(word) >= config.PREFIX_MIN_CHARS and not _is_number(word)
    for form in variants(word):
        if long_word:
            terms.append(f'"{form}*"')
        else:
            terms.append(f'"{form}"')
    if not long_word and not _is_number(word):
        base = _plain(word)
        for plural in (base + "s", base + "es"):
            if f'"{plural}"' not in terms:
                terms.append(f'"{plural}"')
    return " OR ".join(terms)


def prepare_text(text: str | None, *, exact_phrase: bool = False, title_only: bool = False) -> TextSearch | None:
    """Prepara el texto libre para el índice, con las mismas reglas que la API.

    Devuelve None si no hay texto. Los signos separan palabras; las palabras de una
    sola letra y los artículos y preposiciones se ignoran (salvo que no quede otra
    cosa). Con ``exact_phrase`` las palabras acotan los candidatos con el índice y la
    frase se comprueba después con la expresión regular literal de la API.
    """
    cleaned = query.clean_text(text)
    if not cleaned:
        return None
    # Valida longitud, mínimo de letras y número de palabras con las reglas de siempre;
    # de paso da la expresión regular de la frase exacta.
    searched, patterns = query.prepare_search(cleaned, exact_phrase=exact_phrase)
    tokens: list[str] = []
    current = []
    for char in unicodedata.normalize("NFC", searched):
        if char.isalnum():
            current.append(char)
        else:
            if current:
                tokens.append("".join(current))
            current = []
    if current:
        tokens.append("".join(current))
    words: list[str] = []
    for token in tokens:
        lowered = token.lower()
        if len(lowered) < 2:
            continue
        if lowered not in words:
            words.append(lowered)
    significant = [w for w in words if w not in query.STOPWORDS and w not in _FOREIGN_STOPWORDS]
    words = significant or words
    if not words:
        raise query.InputError("El texto de búsqueda no contiene ninguna palabra utilizable.")
    if len(words) > config.MAX_SEARCH_WORDS:
        raise query.InputError(
            f"Demasiadas palabras en la búsqueda (máximo {config.MAX_SEARCH_WORDS}). "
            "Usa solo las más distintivas."
        )
    fields = _TITLE_ONLY if title_only else _TEXT_FIELDS
    return TextSearch(
        searched=searched,
        words=words,
        phrase_regex=patterns[0] if exact_phrase else None,
        fields=fields,
        title_only=title_only,
    )


def _all_words(words: list[str]) -> str:
    return " AND ".join(f"({word_expression(w)})" for w in words)


def _branches(search: TextSearch, var: str, expr: str, rank: str) -> str:
    """Una rama por campo; la del título marca ``rank`` = 1 para ordenar después."""
    branches = []
    for prop in search.fields:
        flag = 1 if prop == f"<{DCT}title>" else 0
        branches.append(
            f"{{ ?item {prop} {var} . {var} bif:contains '{expr}' . BIND({flag} AS {rank}) }}"
        )
    return " UNION ".join(branches)


def _text_conditions(search: TextSearch, same_field: bool = False) -> tuple[list[str], list[str]]:
    """Condiciones sobre ``?item`` que exigen el texto, y sus marcas de «en el título».

    Por defecto cada palabra puede estar en un campo distinto (una condición por
    palabra): es lo útil con las palabras clave, que son textos sueltos. Con
    ``same_field`` todas deben estar en un mismo texto, lo que el índice resuelve de una
    vez y es siempre rápido. Con frase exacta todas deben estar en el mismo texto, que
    además debe contener la frase.
    """
    if same_field and search.phrase_regex is None:
        block = _branches(search, "?txt", _all_words(search.words), "?r0")
        return [f"{{ {block} }}"], ["?r0"]
    if search.phrase_regex is not None:
        block = _branches(search, "?txt", _all_words(search.words), "?r0")
        return (
            [f'{{ {block} }} FILTER(regex(str(?txt), "{search.phrase_regex}", "i"))'],
            ["?r0"],
        )
    conditions: list[str] = []
    ranks: list[str] = []
    for index, word in enumerate(search.words):
        block = _branches(search, f"?t{index}", word_expression(word), f"?r{index}")
        conditions.append(f"{{ {block} }}")
        ranks.append(f"?r{index}")
    return conditions, ranks


@dataclass
class SparqlPlan:
    where: str
    order_key: str | None = None
    by_date: bool = False
    ranked: bool = False


def plan_search(
    *,
    search: TextSearch | None,
    theme: str | None = None,
    publisher: str | None = None,
    fmt: str | None = None,
    since: date | None = None,
    until: date | None = None,
    recent_first: bool = False,
    today: date | None = None,
    same_field: bool = False,
) -> SparqlPlan:
    """Cuerpo WHERE común a la página y al recuento, y criterio de orden.

    Orden: con fechas o ``recent_first``, por fecha de modificación descendente (las
    futuras, erróneas en origen, y las ausentes al final), como en la API. Si no, con
    texto, primero los que tienen más palabras (o la frase) en el título. El desempate es
    siempre el id, para que las páginas no se solapen.
    """
    if since and until and since > until:
        raise query.InputError("'modificado_desde' no puede ser posterior a 'modificado_hasta'.")
    if theme is not None and not query.valid_theme_slug(theme):
        raise query.InputError("Identificador de temática no válido.")
    parts = [f"?item a <{DCAT}Dataset>"]
    ranks: list[str] = []
    if search is not None:
        conditions, ranks = _text_conditions(search, same_field)
        parts.extend(conditions)
    if theme is not None:
        parts.append(f"?item <{DCAT}theme> <{config.THEME_URI_PREFIX}{theme}>")
    if publisher is not None:
        parts.append(f"?item <{DCT}publisher> <{config.PUBLISHER_URI_PREFIX}{publisher}>")
    if fmt is not None:
        parts.append(query.dataset_format_filter(fmt))
    by_date = recent_first or since is not None or until is not None
    if since is not None or until is not None:
        parts.append(query.modified_filter(since, until))
    elif recent_first:
        parts.append(f"OPTIONAL {{ ?item <{DCT}modified> ?mod }}")
    plan = SparqlPlan(where=" . ".join(parts), by_date=by_date)
    if by_date:
        tomorrow = ((today or today_local()) + timedelta(days=1)).isoformat()
        plan.order_key = f'MAX(IF(bound(?mod) && str(?mod) < "{tomorrow}", str(?mod), "0"))'
    elif ranks and not search.title_only:
        # Cuántas palabras (o si la frase) están en el título: más, antes.
        plan.order_key = " + ".join(f"MAX({r})" for r in ranks)
        plan.ranked = True
    return plan


def page_query(plan: SparqlPlan, *, offset: int, limit: int) -> str:
    """Ids de una página de resultados, en orden estable."""
    if plan.order_key is None:
        return (
            f"SELECT DISTINCT ?item WHERE {{ {plan.where} }} "
            f"ORDER BY ?item LIMIT {int(limit)} OFFSET {int(offset)}"
        )
    return (
        f"SELECT ?item ({plan.order_key} AS ?key) WHERE {{ {plan.where} }} "
        f"GROUP BY ?item ORDER BY DESC(?key) ?item LIMIT {int(limit)} OFFSET {int(offset)}"
    )


def count_query(plan: SparqlPlan) -> str:
    return f"SELECT (COUNT(DISTINCT ?item) AS ?n) WHERE {{ {plan.where} }}"


def dataset_uri(dataset_id: str) -> str:
    """URI del dataset en el grafo. ``dataset_id`` ya está validado."""
    return DATASET_URI_PREFIX + dataset_id


def details_query(uris: list[str]) -> str:
    """Campos de la ficha breve de varios datasets, una fila por valor.

    Cada campo va en su propia rama para no multiplicar filas (títulos en varios idiomas
    por descripciones en varios idiomas por temáticas...). Las URIs vienen de una
    consulta anterior y se comprueban antes de insertarlas.
    """
    values = " ".join(f"<{u}>" for u in uris)
    branches = [
        f'{{ ?item <{DCT}title> ?v . BIND("titulo" AS ?k) }}',
        f'{{ ?item <{DCT}description> ?v . BIND("descripcion" AS ?k) }}',
        f'{{ ?item <{DCT}publisher> ?v . BIND("publicador" AS ?k) }}',
        f'{{ ?item <{DCT}publisher> ?o . ?o <{config.FOAF}name> ?v . BIND("organismo" AS ?k) }}',
        f'{{ ?item <{DCAT}theme> ?v . BIND("tematica" AS ?k) }}',
        f'{{ ?item <{DCT}modified> ?v . BIND("modificado" AS ?k) }}',
    ]
    return f"SELECT ?item ?k ?v WHERE {{ VALUES ?item {{ {values} }} {' UNION '.join(branches)} }}"


def organizations_query() -> str:
    """Todos los organismos que publican algún dataset, con su nombre y recuento."""
    return (
        f"SELECT ?p ?nombre (COUNT(DISTINCT ?d) AS ?n) WHERE {{ ?d a <{DCAT}Dataset> ; "
        f"<{DCT}publisher> ?p . OPTIONAL {{ ?p <{config.FOAF}name> ?nombre }} }} "
        "GROUP BY ?p ?nombre"
    )


def licenses_query(dataset_id: str) -> str:
    """Licencias distintas declaradas en los ficheros de un dataset."""
    return (
        f"SELECT DISTINCT ?l WHERE {{ <{dataset_uri(dataset_id)}> <{DCAT}distribution> ?x . "
        f"?x <{DCT}license> ?l }} LIMIT {config.MAX_LICENSES + 1}"
    )


def safe_uri(value: str | None, prefix: str) -> str | None:
    """URI devuelta por el portal, apta para volver a insertarla en una consulta."""
    if not isinstance(value, str) or not value.startswith(prefix):
        return None
    if len(value) > 400 or any(c in value for c in '<>"{}|\\^` \n\r\t'):
        return None
    return value
