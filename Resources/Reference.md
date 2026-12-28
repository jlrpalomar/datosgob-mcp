# Tools and search reference

[Español](Reference.es.md) · **English** · [Back to the README](../README.en.md)

Detailed reference for datosgob-mcp: parameters and responses of each tool, how search and filters
behave, design notes and known limitations. Tool names, parameters and response keys are in
Spanish, as the server exposes them.

## Contents

- [Common conventions](#common-conventions)
- [Tools](#tools)
  - [`buscar_datasets`](#buscar_datasets)
  - [`obtener_dataset`](#obtener_dataset)
  - [`listar_distribuciones`](#listar_distribuciones)
  - [`buscar_organismos`](#buscar_organismos)
  - [`listar_tematicas`](#listar_tematicas)
  - [`buscar_boja`](#buscar_boja)
- [How `buscar_datasets` searches](#how-buscar_datasets-searches)
- [How `buscar_boja` searches](#how-buscar_boja-searches)
- [Design notes](#design-notes)
- [Known limitations](#known-limitations)

## Common conventions

- **Responses.** Every tool returns a single compact JSON object with Spanish keys. Fields with no
  value are omitted or set to `null`.
- **Size.** Each response is capped at 30,000 characters. If a page does not fit, it is trimmed
  from the end and the response says so with `truncado`.
- **Pagination.** `pagina` starts at 0; `por_pagina` goes from 1 to 25 (10 by default). `hay_mas`
  says whether there is anything after the page.
- **Identifiers.** A dataset is identified by its `id` (the last segment of its URL at
  `https://datos.gob.es/catalogo/...`). Tools accept the `id` or the full URL. Titles repeat across
  publishers: identify each dataset by its `id`.
- **Dates.** Input dates use the `YYYY-MM-DD` format. Output dates are shown in peninsular Spanish
  time (`Europe/Madrid`); when the source only gives the day, the day is shown without a time.
- **Source.** Every response ends with `fuente`, the attribution text to cite when reusing the data.
- **Errors.** Invalid input or a failure of the upstream service is returned as a tool error, with
  a short message in Spanish saying what to fix or that the call should be retried later.

## Tools

### `buscar_datasets`

Searches datasets in the datos.gob.es catalogue.

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `texto` | string | — | Words to search in the title, description and keywords. Up to 6 words and 200 characters. See [how it searches](#how-buscar_datasets-searches). |
| `tematica` | string | — | Id or name of an official theme, for example `medio-ambiente` or `Salud` (see `listar_tematicas`). |
| `publicador` | string | — | Publisher code, for example `EA0042823` (INE) or `L01280796` (Madrid City Council). Get it with `buscar_organismos`. |
| `formato` | string | — | Only datasets with at least one file declared in this format: `csv`, `json`, `xlsx`, `xls`, `excel` (xls and xlsx), `xml`, `pdf`, `px`, `shp`, `geojson`… |
| `modificado_desde` | date | — | Earliest day of last modification, inclusive. |
| `modificado_hasta` | date | — | Latest day of last modification, inclusive. |
| `frase_exacta` | boolean | `false` | `texto` must appear as a contiguous phrase in one of the fields. |
| `solo_titulo` | boolean | `false` | Search `texto` in the title only. |
| `recientes_primero` | boolean | `false` | Sort by modification date, newest first. |
| `pagina`, `por_pagina` | integer | `0`, `10` | Pagination. |

All parameters are optional and combinable. With none, it lists the whole catalogue (about
118,000 datasets in December 2026) and says so in a `nota`.

**Response.** `consulta` (the filters actually applied, where it searched and the order), `total`
(when it can be counted), `pagina`, `por_pagina`, `resultados`, `hay_mas`, `fuente` and, if the
search fell back to the API, `nota_busqueda`. Each result has `id`, `titulo`, `descripcion`
(trimmed to 300 characters), `publicador` (code), `organismo` (name), `tematicas`, `modificado`
and `url`.

Real example (December 2026), `{"texto": "calidad del aire", "formato": "csv", "por_pagina": 2}`,
with descriptions shortened:

```json
{
  "consulta": {
    "texto": "calidad del aire",
    "formato": "csv",
    "busca_en": "título, descripción y palabras clave",
    "orden": "primero los que tienen más palabras en el título"
  },
  "total": 310,
  "pagina": 0,
  "por_pagina": 2,
  "resultados": [
    {
      "id": "a02002834-datos-de-calidad-del-aire-de-aragon-procedentes-de-la-web-del-indice-de-calidad-del-aire-...",
      "titulo": "Datos de calidad del aire de Aragón procedentes de la web del Índice de Calidad del Aire ...",
      "descripcion": "Datos sobre la calidad de aire en Aragón procedentes de la web del Índice de Calidad del Aire ...",
      "publicador": "A02002834",
      "organismo": "Gobierno de Aragón",
      "tematicas": ["medio-ambiente"],
      "modificado": "2026-03-17",
      "url": "https://datos.gob.es/catalogo/a02002834-datos-de-calidad-del-aire-de-aragon-..."
    },
    {
      "id": "a03002951-calidad-aire-asturias",
      "titulo": "Calidad del aire en Asturias",
      "descripcion": "Medidas de la red de control de la calidad del aire en Asturias y características de las estaciones ...",
      "publicador": "A03002951",
      "organismo": "Principado de Asturias",
      "tematicas": ["medio-ambiente", "salud"],
      "modificado": "2026-03-17",
      "url": "https://datos.gob.es/catalogo/a03002951-calidad-aire-asturias"
    }
  ],
  "hay_mas": true,
  "fuente": "Fuente: datos.gob.es (catálogo nacional de datos abiertos). Al reutilizar, cita el organismo publicador y la fecha de última modificación de cada conjunto de datos."
}
```

### `obtener_dataset`

A compact record of a dataset.

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `dataset_id` | string | required | The `id` returned by `buscar_datasets`, or the dataset's URL at datos.gob.es/catalogo. |

**Response.** `id`, `url`, `titulo`, `descripcion` (up to 2,000 characters), `publicador` (`codigo`,
`nombre` and `uri`), `tematicas` (`id` and `nombre`), `palabras_clave` (up to 25), `publicado`,
`modificado`, `frecuencia_actualizacion`, `idiomas`, `ambito_geografico`, `licencia` (the
dataset's), `licencias_ficheros` (those declared by its files, up to 5), `identificador_origen`,
`distribuciones_muestra` (5 files, with the same fields as `listar_distribuciones`),
`hay_mas_distribuciones` and `fuente`.

It may also include warnings: `aviso_fecha` (modification date later than today, an upstream
error), `nota_licencia` / `nota_licencias` (no licence declared, or more licences than shown) and
`nota_distribuciones` (the file list could not be retrieved). Theme and publisher names and file
licences are optional: if the portal is slow or fails to provide them, they are omitted.

### `listar_distribuciones`

A dataset's downloadable files (distributions).

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `dataset_id` | string | required | The `id` returned by `buscar_datasets`, or the dataset's URL. |
| `formato` | string | — | Only files declared in this format (same values as in `buscar_datasets`). |
| `pagina`, `por_pagina` | integer | `0`, `10` | Pagination. |

**Response.** `dataset_id`, `url`, `publicador`, `organismo`, `modificado`, `distribuciones`,
`hay_mas`, `fuente` and, when needed, `nota` (for example, that the dataset has no registered
files). Each distribution has `titulo`, `formato`, `url_acceso` (the access page or service),
`url_descarga` (only if the source also gives a different direct link) and `tamano_bytes` (if
known). Links longer than 2,000 characters are not shown; a `nota` pointing to the catalogue record
is given instead.

### `buscar_organismos`

Searches publishers and gives their code for the `publicador` filter.

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `texto` | string | — | Words of the name (all of them, ignoring case and accents), for example `ayuntamiento malaga` or `junta andalucia`, or a code. Without it, returns those that publish the most datasets. |

**Response.** `consulta`, `total`, `organismos` (up to 25, each with `codigo`, `nombre` and
`datasets`, the number of datasets it publishes) and `fuente`. It only knows publishers with at
least one dataset in the catalogue; the list is kept in memory for 24 hours.

Real example, `{"texto": "ayuntamiento malaga"}`:

```json
{
  "consulta": "ayuntamiento malaga",
  "total": 1,
  "organismos": [{"codigo": "L01290672", "nombre": "Ayuntamiento de Málaga", "datasets": 1381}],
  "fuente": "Fuente: datos.gob.es (catálogo nacional de datos abiertos). Al reutilizar, cita el organismo publicador y la fecha de última modificación de cada conjunto de datos."
}
```

### `listar_tematicas`

The catalogue's 22 official themes. No parameters.

**Response.** `tematicas` (each with an `id`, for example `medio-ambiente`, and a `nombre`, for
example "Medio ambiente"), `total` and `fuente`. The list is kept in memory for 24 hours.

### `buscar_boja`

Searches provisions of the Official Gazette of the Regional Government of Andalusia, since 1979. It
does not use the catalogue: it queries the Andalusian government's search API.

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `texto` | string | required | Words or phrase to search. Without `frase_exacta`, all words must appear, in any order. Up to 8 words and 200 characters. |
| `frase_exacta` | boolean | `false` | Only return provisions containing the literal phrase. Recommended for names of bodies, companies or places. |
| `campo` | `todo` · `sumario` · `texto` | `todo` | Where to search: the summary (the provision's title), the body or both. |
| `organismo` | string | — | Words of the issuing body, for example `Consejería de Sostenibilidad` or `Servicio Andaluz de Salud`. |
| `desde`, `hasta` | date | — | Earliest and latest publication dates, inclusive. |
| `pagina`, `por_pagina` | integer | `0`, `10` | Pagination. |

**Response.** `consulta`, `total` (and `total_es_minimo` when it reaches the 10,000 cap), `pagina`,
`por_pagina`, `resultados`, `hay_mas` and `fuente`. With `frase_exacta` it also includes
`candidatos_api` (how many candidates the API returned) and `candidatos_revisados`, and a `nota` if
not all were checked or none was literal. Each result has `fecha`, `boja` (gazette number),
`disposicion` (provision number), `organismo`, `tipo`, `sumario`, `url`, `pdf`, up to two
`fragmentos` with the text around the match and, with `frase_exacta`, `frase_exacta_encontrada`.

Real example, `{"texto": "olivo centenario", "frase_exacta": true, "desde": "2000-03-01", "hasta": "2000-03-31"}`
(`tipo` is empty in old provisions):

```json
{
  "consulta": {"texto": "olivo centenario", "frase_exacta": true, "campo": "todo", "desde": "2000-03-01", "hasta": "2000-03-31"},
  "candidatos_api": 1,
  "candidatos_revisados": 1,
  "pagina": 0,
  "por_pagina": 10,
  "resultados": [
    {
      "fecha": "2000-03-11",
      "boja": 30,
      "disposicion": 32,
      "organismo": "Consejería de Medio Ambiente",
      "tipo": "",
      "sumario": "RESOLUCION de 28 de enero de 2000, de la Secretaría General Técnica, por la que se aprueba la clasificación de las Vías Pecuarias del término municipal de Cantoria, provincia de Almería.",
      "url": "https://www.juntadeandalucia.es/boja/2000/30/32",
      "pdf": "https://www.juntadeandalucia.es/boja/2000/30/d32.pdf",
      "fragmentos": ["…Seguimos por el camino en tierra, hasta llegar a un balate que sujeta la tierra de una terraza con un olivo centenario, continuando la vía pecuaria por el camino hasta llegar a una trocha, abandonando en este punto el ca…"],
      "frase_exacta_encontrada": true
    }
  ],
  "hay_mas": false,
  "total": 1,
  "fuente": "Fuente: Boletín Oficial de la Junta de Andalucía (BOJA), API de búsqueda de la Junta de Andalucía."
}
```

## How `buscar_datasets` searches

All filters can be combined.

The search goes through the portal's SPARQL endpoint. If it fails or takes longer than 15 seconds,
it is repeated with the data API, which only searches titles and gives no total; the response says
so in `nota_busqueda`. The rules for that fallback are those in the "Text (fallback)" and "Exact
phrase" points below.

- **Text.** All words must appear, in any order, in the title, description or keywords (with
  `solo_titulo`, only in the title), ignoring case and accents. Each word may be in a different
  field; if with several very common words that search takes longer than 6 seconds, it is repeated
  requiring all of them in the same field, which is always fast, and the response says so in
  `consulta.coincidencia`. Words of 5 letters or more also match as the start of another word
  (`contamina` finds "contaminación"); shorter ones match as whole words or with their plural
  (`EPA`, `epas`). Punctuation separates words and single-letter words are ignored; if no word of
  two letters or more remains (`I+D+i`), the text is searched as is in the title through the
  fallback. Spanish articles and prepositions and the most common English stop words (*the*, *of*,
  *and*, *or*…) are ignored. Up to 6 words. Without dates or `recientes_primero`, results with more
  words in the title come first.
- **Text (fallback).** All words must appear in the title, in any order, ignoring case and accents.
  Words of up to 4 letters match only as whole words, with their plural (`IVA` does not find
  "deportivas"; `ruta` finds "rutas" and `PYME`, "pymes"). Longer ones also match inside another
  word (`contamin` finds "contaminación"). Punctuation separates words (`50%` searches "50", not
  "500"; `calidad,aire` searches both words), except characters that can be part of a word: the
  hyphen, the full stop, the apostrophe, the underscore and `+` are searched as is inside a word
  (`covid-19`, `I+D+i`, `1.000`), and the comma and the colon only between digits (`1,5`). Articles
  and prepositions are ignored. At most 6 words are accepted, not counting those: with more, the
  search is rejected with an error asking to reduce them. The title is checked in all its
  languages, but the Spanish one is shown: a result may show a title without the searched word
  because the word appears in another language.
- **Exact phrase.** With `frase_exacta` the text must appear contiguously in one of the fields (in
  the fallback, in the title). Quotes or punctuation at its ends are discarded, and if the phrase
  starts or ends with a short word, that end matches as a whole word.
- **Format.** The format each publisher declares for its files is used, whether expressed with the
  European file type vocabulary or as a MIME type. The match is exact: `xml` does not return Excel
  or KML files, and `xlsx` does not return `xls` (`excel` returns both).
- **Dates.** `modificado_desde` and `modificado_hasta` filter by **day** in peninsular Spanish time,
  both inclusive: the day filtered is the same day shown, also when the publisher stores the date in
  another time zone.
- **Order.** With dates or `recientes_primero`, results come sorted by modification date, newest
  first; datasets without a date, or with a future date (an upstream error), go last. Without them,
  the order is the portal's.
- **Publishers.** For a publisher's data, use `publicador` with its code (find it with
  `buscar_organismos`), not its name in `texto`: the publisher's name rarely appears in the title or
  description of its datasets.

## How `buscar_boja` searches

It uses the search API that the Regional Government of Andalusia links from its "BOJA -
Disposiciones del año…" datasets in the catalogue
(`https://www.juntadeandalucia.es/ssdigitales/datasets/contentapi/search/boja.json`), an
Elasticsearch service queried with Lucene syntax.

- **Words.** All must appear, in any order. The Andalusian search service reduces words to their
  stem: "olivo" also finds "olivar" or "olivos".
- **Exact phrase.** With `frase_exacta`, the API is asked for the phrase's candidates and each one's
  summary and text is checked for the literal phrase (ignoring case, accents and spacing). For
  example, "olivo centenario" gives about 70 candidates because of word variants, and only 3 contain
  the literal phrase. At most 200 candidates are checked, newest first; if there are more, the
  response says so and it is best to narrow the search with dates or the issuing body.
- **Issuing body.** Municipal notices appear as "Ayuntamientos", without the town's name: for a
  specific city council, put its name in `texto` with `campo="sumario"`.
- **Total.** The API does not count or paginate beyond 10,000 (`total_es_minimo`).
- **Special characters.** Characters with a meaning in Lucene (`+`, `(`, `/`…) are treated as
  separators, so the user's text cannot alter the query.

## Design notes

- **Two sources for one search.** The portal's [data API](https://datos.gob.es/es/apidata) filters
  by only one route at a time (by title, by theme, by publisher…), does not combine filters, does
  not search descriptions and gives no totals. The [SPARQL endpoint](https://datos.gob.es/es/sparql)
  (Virtuoso) allows all of that, so `buscar_datasets` uses it first and falls back to the API if it
  fails. Records and distributions are read from the API.
- **Undocumented API parameters.** To combine filters, trim responses and sort, the server uses four
  parameters that work but are **not in the portal's documentation**: `_view`, `_properties`,
  `_where` and `_orderBy`. If the portal changes platform they may stop working;
  `tests/test_live.py` detects it.
- **Safe input.** The API interprets the search text as a regular expression, so it is turned into a
  literal pattern before being sent. In SPARQL, each word is reduced to letters and digits before
  being quoted in `bif:contains`, and the other filters reuse the already validated fragments from
  `query.py`: the user's text cannot alter the query.
- **Quirks of the SPARQL endpoint**, measured while building it:
  - It rejects `Accept: application/json` (HTTP 406): you must ask for
    `application/sparql-results+json`.
  - `bif:contains` is accent-sensitive, so each word is searched with its variants (with and
    without accents, with ñ and without it) joined with OR; and it must go inside each branch of the
    `UNION`.
  - With several common words in different fields it can take over 30 seconds: hence, after 6
    seconds, the query is repeated requiring all of them in the same field.
  - Some short English words (such as *or*) slow it down a lot: they are ignored.
  - Publisher names are in `foaf:name`; licences are on the distributions, not on the dataset;
    geographic coverage (`dct:spatial`) goes down to province, not municipality.
- **Careful HTTP client.** It never follows the API's `next` link (it uses http, drops the page size
  and appears even when there are no results left): pagination is built separately. It retries only
  temporary errors, sends at most 4 requests at a time, and turns HTML error pages into short
  messages.
- **Output budget.** MCP clients warn or cut off when a response is very large (Claude Code warns at
  10,000 tokens and cuts off at 25,000), so responses are trimmed to what is useful and capped at
  30,000 characters.

## Known limitations

- Full-text search depends on the portal's SPARQL endpoint, which has no published usage limits. If
  it fails, only titles are searched, with no total.
- The text search engine is accent-sensitive; the server makes up for it by searching each word with
  its variants. A word with two accents or an unusual spelling may miss a variant.
- With several very common words, the search may switch to requiring them in the same field (see
  "Text"): it then finds less, especially when the words are in different keywords.
- The total counts distinct datasets; if counting takes longer than 10 seconds, the response comes
  without `total`.
- The **format** is whatever each publisher declares: if it is missing or generic, the filter will
  not find the file.
- The **theme** is also chosen by each publisher: some classify everything under the same theme, and
  with them that filter is useless.
- Date ordering is approximate in the details: the catalogue mixes dates with and without time, and
  in different time zones, so within the same day, or between two modifications a few hours apart
  around midnight, the order may not be exact. The day filter is exact.
- In records, theme and publisher names and file licences are optional: if the portal is slow or
  fails to provide them, they are omitted.
- `buscar_organismos` only knows publishers with at least one dataset in the catalogue.
- The heaviest combinations take about 6-7 seconds (several common words, or a format over the whole
  catalogue). In the fallback, up to about 13 seconds; at 30 the query is abandoned and the user is
  asked to narrow it.
- In the BOJA, an exact phrase checks at most 200 candidates, and the API does not count or paginate
  beyond 10,000 results.
