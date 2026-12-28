"""Normalización tolerante de las respuestas de la API.

Los mismos campos llegan con tipos distintos según el dataset (cadena, objeto o
lista; URI u objeto con ``value``; texto multilingüe), así que nada aquí asume una
forma concreta: ante un valor inesperado se devuelve ``None`` o lista vacía.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from . import config

try:
    _LOCAL_ZONE: ZoneInfo | None = ZoneInfo(config.TIMEZONE)
except Exception:  # noqa: BLE001 - sin base de datos de zonas horarias se muestra UTC
    _LOCAL_ZONE = None


def as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def uri_of(value: Any) -> str | None:
    """Devuelve la URI de un valor que puede ser cadena u objeto con ``_about``."""
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):
        about = value.get("_about")
        if isinstance(about, str) and about.strip():
            return about.strip()
    return None


def last_segment(uri: str | None) -> str | None:
    if not uri:
        return None
    segment = uri.rstrip("/#").rsplit("/", 1)[-1].rsplit("#", 1)[-1]
    return segment or None


def clip(text: str | None, limit: int) -> str | None:
    """Compacta espacios y recorta a ``limit`` caracteres, marcando el corte con '…'."""
    if text is None:
        return None
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return None
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def pick_text(value: Any, preferred: tuple[str, ...] = ("es",)) -> tuple[str | None, str | None]:
    """Elige un texto de un campo multilingüe. Devuelve ``(texto, idioma)``.

    Prefiere castellano; si no existe, el primer texto no vacío en cualquier idioma.
    """
    candidates: list[tuple[str, str | None]] = []
    for entry in as_list(value):
        if isinstance(entry, str):
            text, lang = entry, None
        elif isinstance(entry, dict):
            raw = entry.get("_value")
            text = raw if isinstance(raw, str) else None
            raw_lang = entry.get("_lang")
            lang = raw_lang if isinstance(raw_lang, str) else None
        else:
            continue
        if text and text.strip():
            candidates.append((text.strip(), lang))
    for wanted in preferred:
        for text, lang in candidates:
            if lang == wanted:
                return text, lang
    return candidates[0] if candidates else (None, None)


def unique_texts(value: Any) -> list[str]:
    """Textos únicos de un campo multilingüe, castellano primero."""
    spanish: list[str] = []
    other: list[str] = []
    for entry in as_list(value):
        if isinstance(entry, str):
            text, lang = entry, None
        elif isinstance(entry, dict) and isinstance(entry.get("_value"), str):
            text, lang = entry["_value"], entry.get("_lang")
        else:
            continue
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            (spanish if lang == "es" else other).append(text)
    seen: set[str] = set()
    result: list[str] = []
    for text in spanish + other:
        key = text.casefold()
        if key not in seen:
            seen.add(key)
            result.append(text)
    return result


def all_texts(value: Any, limit: int) -> list[str]:
    """Los ``limit`` primeros textos únicos de un campo multilingüe."""
    return unique_texts(value)[:limit]


_MONTHS = {
    "ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6,
    "jul": 7, "ago": 8, "sep": 9, "sept": 9, "set": 9, "oct": 10, "nov": 11, "dic": 12,
}
_DATE_RE = re.compile(
    r"(?:[^\W\d_]+\.?,\s*)?(\d{1,2})\s+([^\W\d_]+)\.?\s+(\d{4})"
    r"(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\s*(?:GMT|UTC)?\s*([+-])(\d{2}):?(\d{2}))?)?",
)
_ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})?)?")


def _local(stamp: datetime) -> str:
    """Instante en hora peninsular; una medianoche en punto se da solo como día.

    Una medianoche exacta es un día sin hora que el origen guardó con ella: en hora
    local (lo habitual) o, algunos organismos, en UTC. En ambos casos el día que se
    muestra es el que publicó el organismo.
    """
    utc = stamp.astimezone(timezone.utc)
    if (utc.hour, utc.minute, utc.second) == (0, 0, 0):
        return utc.date().isoformat()
    if _LOCAL_ZONE is None:
        return utc.replace(tzinfo=None).isoformat() + "Z"
    local = stamp.astimezone(_LOCAL_ZONE)
    if (local.hour, local.minute, local.second) == (0, 0, 0):
        return local.date().isoformat()
    return local.isoformat()


def parse_date(value: Any) -> str | None:
    """Convierte las fechas de la API a ISO 8601 en hora peninsular española.

    La API las da en texto español y en UTC: ``"vie, 04 dic 2026 06:46:25 GMT+0000"``
    o, cuando el origen no indica hora, ``"mié, 15 abr 2026"``. Los organismos publican
    en hora local, así que una medianoche local llega como las 22:00 o 23:00 del día
    anterior: por eso se convierte a la hora peninsular y una medianoche en punto se
    muestra solo como día. Si el formato no se reconoce se devuelve el texto tal cual.
    """
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, dict):
        value = value.get("_value")
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    match = _DATE_RE.fullmatch(text)
    if match:
        day, month_name, year, hour, minute, second, sign, off_h, off_m = match.groups()
        month = _MONTHS.get(month_name.lower())
        if month:
            try:
                if hour is None:
                    return date(int(year), month, int(day)).isoformat()
                offset = timedelta(hours=int(off_h or 0), minutes=int(off_m or 0))
                zone = timezone(-offset if sign == "-" else offset)
                stamp = datetime(
                    int(year), month, int(day), int(hour), int(minute), int(second or 0), tzinfo=zone
                )
                return _local(stamp)
            except (ValueError, OverflowError):
                return clip(text, 60)
    iso = _ISO_RE.match(text)
    if iso:
        return iso.group(0)
    return clip(text, 60)


def parse_iso_date(value: str | None) -> str | None:
    """Fecha ISO 8601 del punto SPARQL, en hora peninsular como las de la API.

    Llegan como día ('2026-04-15'), como instante con zona ('2026-12-06T00:00:00+01:00',
    '...Z') o, raras veces, sin zona; estas últimas se toman como hora peninsular.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            return clip(text, 60)
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return clip(text, 60)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=_LOCAL_ZONE or timezone.utc)
    try:
        return _local(stamp)
    except (ValueError, OverflowError):
        return clip(text, 60)


def today_local() -> date:
    return datetime.now(_LOCAL_ZONE or timezone.utc).date()


def local_midnight(day: date) -> str:
    """Instante ISO en que empieza ``day`` en la hora peninsular, con su desfase."""
    zone = _LOCAL_ZONE or timezone.utc
    return datetime(day.year, day.month, day.day, tzinfo=zone).isoformat()


def is_future(iso: str | None) -> bool:
    """Indica si una fecha ISO es posterior a hoy (hay fechas erróneas en el catálogo)."""
    if not iso or not _ISO_RE.match(iso):
        return False
    try:
        return date.fromisoformat(iso[:10]) > today_local()
    except ValueError:
        return False


def dataset_id_from_uri(uri: str | None) -> str | None:
    if not uri:
        return None
    marker = "/catalogo/"
    if marker in uri:
        return uri.split(marker, 1)[1].split("/", 1)[0] or None
    return last_segment(uri)


def theme_ids(value: Any) -> tuple[list[str], list[str]]:
    """Separa las temáticas oficiales (NTI) de las de otros vocabularios.

    Devuelve ``(identificadores NTI, URIs de otros vocabularios)``.
    """
    nti: list[str] = []
    other: list[str] = []
    for entry in as_list(value):
        uri = uri_of(entry)
        if not uri:
            continue
        if uri.startswith(config.THEME_URI_PREFIX):
            slug = uri[len(config.THEME_URI_PREFIX):].strip("/")
            if slug and slug not in nti:
                nti.append(slug)
        elif uri not in other:
            other.append(uri)
    return nti, other


def publisher_code(value: Any) -> str | None:
    for entry in as_list(value):
        code = last_segment(uri_of(entry))
        if code:
            return code
    return None


def format_label(value: Any) -> str | None:
    """Nombre legible del formato de una distribución.

    Llega como URI (``.../file-type/CSV``) o como objeto con ``value`` (tipo MIME).
    """
    for entry in as_list(value):
        if isinstance(entry, dict):
            for key in ("value", "label", "_value"):
                raw = entry.get(key)
                if isinstance(raw, str) and raw.strip():
                    return clip(raw, config.FORMAT_CHARS)
            segment = last_segment(uri_of(entry))
            # El nodo de formato de la API acaba en ".../format": no es un nombre útil.
            if segment and segment.lower() != "format":
                return clip(segment, config.FORMAT_CHARS)
        elif isinstance(entry, str) and entry.strip():
            segment = last_segment(entry.strip())
            if segment and segment.lower() != "format":
                return clip(segment, config.FORMAT_CHARS)
    return None


def to_int(value: Any) -> int | None:
    """Entero no negativo, o None. Nunca lanza, por desmesurado que sea el valor."""
    if isinstance(value, dict):
        value = value.get("_value")
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value < 10**18 else None
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and 0 <= value < 1e18 else None
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"[0-9]{1,18}(\.0+)?", text):
            return int(text.split(".")[0])
    return None


def uri_labels(value: Any, limit: int = 10) -> list[str]:
    """Últimos segmentos legibles de una o varias URIs (idioma, ámbito geográfico...)."""
    labels: list[str] = []
    for entry in as_list(value):
        label = last_segment(uri_of(entry))
        if label and label not in labels:
            labels.append(label)
        if len(labels) >= limit:
            break
    return labels


def catalog_url(dataset_id: str) -> str:
    return f"{config.CATALOG_URL}/{dataset_id}"


def dataset_summary(item: Any) -> dict[str, Any] | None:
    """Ficha breve de un dataset para listas de resultados."""
    if not isinstance(item, dict):
        return None
    dataset_id = dataset_id_from_uri(uri_of(item))
    # Un identificador desmesurado no es un dataset que se pueda pedir después.
    if not dataset_id or len(dataset_id) > 300:
        return None
    title, lang = pick_text(item.get("title"))
    description, _ = pick_text(item.get("description"))
    nti, _other = theme_ids(item.get("theme"))
    modified = parse_date(item.get("modified"))
    summary: dict[str, Any] = {
        "id": dataset_id,
        "titulo": clip(title, config.TITLE_CHARS) or "(sin título)",
        "descripcion": clip(description, config.SEARCH_DESCRIPTION_CHARS),
        "publicador": clip(publisher_code(item.get("publisher")), 60),
        "tematicas": [slug[:80] for slug in nti[:25]],
        "modificado": modified,
        "url": catalog_url(dataset_id),
    }
    if title and lang and lang != "es":
        summary["idioma_titulo"] = lang[:20]
    if is_future(modified):
        summary["aviso_fecha"] = "fecha de modificación posterior a hoy (dato erróneo en origen)"
    return summary


def _url(value: Any) -> tuple[str | None, bool]:
    """URL de un campo, y si se ha omitido por ser desmesurada (nunca se recorta)."""
    url = uri_of(value[0] if isinstance(value, list) and value else value)
    if url and len(url) > config.MAX_URL_CHARS:
        return None, True
    return url, False


def distribution_summary(item: Any) -> dict[str, Any] | None:
    """Ficha de un fichero descargable (distribución).

    ``url_acceso`` es la página o servicio de acceso; ``url_descarga`` solo aparece
    cuando el origen da además un enlace directo de descarga distinto.
    """
    if not isinstance(item, dict):
        return None
    title, _ = pick_text(item.get("title"))
    access, access_omitted = _url(item.get("accessURL"))
    download, download_omitted = _url(item.get("downloadURL"))
    if access is None and not access_omitted:
        access, download = download, None
    entry: dict[str, Any] = {
        "titulo": clip(title, config.TITLE_CHARS),
        "formato": format_label(item.get("format")),
        "url_acceso": access,
    }
    if download and download != access:
        entry["url_descarga"] = download
    size = to_int(item.get("byteSize"))
    if size is not None:
        entry["tamano_bytes"] = size
    if access_omitted or download_omitted:
        entry["nota"] = "enlace demasiado largo para mostrarlo: consúltalo en la ficha del catálogo"
    if not entry["titulo"] and not access and not download and "nota" not in entry:
        return None
    return entry
