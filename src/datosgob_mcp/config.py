"""Constantes de configuración y texto de instrucciones del servidor."""

from __future__ import annotations

from . import __version__

# API pública del catálogo (Linked Data API, solo lectura, sin clave).
API_BASE = "https://datos.gob.es/apidata"
CATALOG_URL = "https://datos.gob.es/catalogo"
# Punto SPARQL público del portal (solo lectura). Da búsqueda de texto en título,
# descripción y palabras clave, totales, nombres de organismo y licencias.
SPARQL_URL = "https://datos.gob.es/virtuoso/sparql"

# Vocabularios usados para reconocer y construir URIs.
THEME_URI_PREFIX = "http://datos.gob.es/kos/sector-publico/sector/"
PUBLISHER_URI_PREFIX = "http://datos.gob.es/recurso/sector-publico/org/Organismo/"
DCT = "http://purl.org/dc/terms/"
DCAT = "http://www.w3.org/ns/dcat#"
RDF_VALUE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#value"
FOAF = "http://xmlns.com/foaf/0.1/"

# Cliente HTTP. El User-Agent es genérico: no lleva datos del equipo ni del usuario.
USER_AGENT = f"datosgob-mcp/{__version__}"
# Las combinaciones de filtros más pesadas medidas tardan unos 12 s.
HTTP_TIMEOUT = 30.0
HTTP_CONNECT_TIMEOUT = 10.0
HTTP_RETRIES = 2
HTTP_BACKOFF = 0.6
MAX_CONCURRENCY = 4
# Ninguna petición de este servidor debería acercarse a este tamaño (vista compacta).
MAX_RESPONSE_BYTES = 3_000_000

# Presupuesto de salida. Claude Code avisa a 10.000 tokens y corta a 25.000.
DEFAULT_PAGE_SIZE = 10
MAX_PAGE_SIZE = 25
SEARCH_DESCRIPTION_CHARS = 300
DETAIL_DESCRIPTION_CHARS = 2000
TITLE_CHARS = 300
MAX_KEYWORDS = 25
KEYWORD_CHARS = 100
FORMAT_CHARS = 100
# La taxonomía de territorios del portal (país, autonomías y provincias) tiene 72 valores.
MAX_TERRITORIES = 80
# Una URL más larga que esto no se muestra: se remite a la ficha del catálogo.
MAX_URL_CHARS = 2000
DETAIL_DISTRIBUTION_SAMPLE = 5
MAX_OUTPUT_CHARS = 30_000

# SPARQL. Las consultas medidas tardan menos de 1 s (5 s el recuento de un formato sobre
# todo el catálogo): pasado este plazo se busca con la API, solo en el título.
SPARQL_TIMEOUT = 15.0
# Con varias palabras comunes, exigir que cada una esté en cualquier campo puede tardar
# más de 30 s; pasado este plazo se repite exigiendo todas en un mismo campo (<1 s).
SPARQL_CROSS_FIELD_TIMEOUT = 6.0
# El total es un extra: si tarda más que esto se responde sin él.
SPARQL_COUNT_TIMEOUT = 10.0
# Lista de organismos publicadores (unos 240): caché en memoria como las temáticas.
ORGS_TTL_SECONDS = 24 * 3600
ORGS_OPTIONAL_TIMEOUT = 5.0
ORGS_RETRY_AFTER_SECONDS = 90.0
MAX_ORG_RESULTS = 25
# Licencias distintas que se muestran en la ficha de un dataset.
MAX_LICENSES = 5
# Las palabras de al menos estas letras se buscan también como prefijo ('contamina'
# encuentra 'contaminación'); el buscador de texto exige 4 letras antes del comodín.
PREFIX_MIN_CHARS = 5

# Caché en memoria de la lista de temáticas (cambia muy rara vez).
THEMES_TTL_SECONDS = 24 * 3600
# En la ficha de un dataset las temáticas solo aportan el nombre legible: no se espera
# por ellas más que esto, ni se reintentan durante un rato tras un fallo.
THEMES_OPTIONAL_TIMEOUT = 5.0
THEMES_RETRY_AFTER_SECONDS = 90.0

# Plazo de la comprobación de si queda algo tras una página llena; si se agota, se
# responde que sí (como hasta ahora).
HAS_MORE_PROBE_TIMEOUT = 5.0

MAX_SEARCH_WORDS = 6
MAX_SEARCH_CHARS = 200
# El portal rechaza (HTTP 414) las rutas muy largas y tarda con las medianas: una
# expresión de búsqueda, ya codificada para la URL, no puede pasar de este tamaño.
MAX_PATTERN_URL_CHARS = 4096
# Las palabras de hasta esta longitud se buscan como palabra completa ('ine' no casa 'línea').
WHOLE_WORD_MAX_CHARS = 4

# Las fechas se muestran en la hora oficial peninsular, que es la que usan los publicadores.
TIMEZONE = "Europe/Madrid"

ATTRIBUTION = (
    "Fuente: datos.gob.es (catálogo nacional de datos abiertos). Al reutilizar, cita el "
    "organismo publicador y la fecha de última modificación de cada conjunto de datos."
)
ATTRIBUTION_FILES_ONLY = (
    "Fuente: datos.gob.es (catálogo nacional de datos abiertos). Al reutilizar, cita el "
    "organismo publicador y la fecha de última modificación: los da obtener_dataset."
)

INSTRUCTIONS = """\
Servidor NO oficial para consultar el catálogo de datos abiertos de España (datos.gob.es).

Qué hace: localiza conjuntos de datos (datasets) publicados por las administraciones \
españolas y devuelve su ficha (título, descripción, organismo, temática, fechas, licencia) \
y los enlaces de descarga de sus ficheros (distribuciones).

Qué NO hace: no devuelve cifras ni el contenido de los ficheros; solo metadatos y enlaces. \
Para estadísticas oficiales del INE (paro, IPC, población, PIB...) usa las herramientas del \
servidor del INE, no este.

Flujo habitual:
1. buscar_datasets: busca por palabras, con filtros opcionales. Da el total de resultados.
2. obtener_dataset: ficha de un resultado, usando su 'id'.
3. listar_distribuciones: ficheros descargables del dataset.
buscar_organismos da el código de un organismo a partir de su nombre (para el filtro \
'publicador'); listar_tematicas, los identificadores del filtro 'tematica'.

buscar_boja es aparte: busca en el texto de las disposiciones del Boletín Oficial de la \
Junta de Andalucía (desde 1979) con la API de la Junta, no en el catálogo. Para nombres de \
personas o empresas usa frase_exacta. No hay herramienta equivalente para el BOE.

Consejos de búsqueda: la búsqueda mira el título, la descripción y las palabras clave \
(con solo_titulo, solo el título). Cada palabra puede estar en un campo distinto; los \
resultados con todas en el título salen primero. Usa 1-3 palabras distintivas en \
castellano; si no hay resultados, prueba sinónimos o menos palabras. No distingue \
mayúsculas ni tildes. Las palabras de 5 letras o más casan también como comienzo de otra \
('contamina' encuentra 'contaminación'); las más cortas, como palabra completa o con su \
plural. Artículos y preposiciones se ignoran. Los textos se miran en todos sus idiomas y \
se muestra el castellano: un resultado puede mostrar un título sin la palabra buscada. Para los datos de un organismo usa \
'publicador' con su código (búscalo con buscar_organismos), no su nombre en 'texto'. \
'consulta' refleja los filtros realmente aplicados. Si la respuesta trae 'nota_busqueda', \
el buscador completo no respondió y se buscó solo en el título, sin total. Las fechas van \
en hora peninsular.

Al presentar resultados, cita la fuente (datos.gob.es y el organismo publicador), incluye \
la URL del catálogo de cada dataset y su fecha de modificación cuando exista. Los títulos \
se repiten entre organismos: identifica cada dataset por su 'id'.
"""
