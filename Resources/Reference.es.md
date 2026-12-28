# Referencia de herramientas y búsqueda

[Inglés](Reference.md) · **Español** · [Volver al README](../README.es.md)

Referencia detallada de datosgob-mcp: parámetros y respuestas de cada herramienta, cómo se
comportan la búsqueda y los filtros, notas de diseño y limitaciones conocidas.

## Contenido

- [Convenciones comunes](#convenciones-comunes)
- [Herramientas](#herramientas)
  - [`buscar_datasets`](#buscar_datasets)
  - [`obtener_dataset`](#obtener_dataset)
  - [`listar_distribuciones`](#listar_distribuciones)
  - [`buscar_organismos`](#buscar_organismos)
  - [`listar_tematicas`](#listar_tematicas)
  - [`buscar_boja`](#buscar_boja)
- [Cómo busca `buscar_datasets`](#cómo-busca-buscar_datasets)
- [Cómo busca `buscar_boja`](#cómo-busca-buscar_boja)
- [Notas de diseño](#notas-de-diseño)
- [Limitaciones conocidas](#limitaciones-conocidas)

## Convenciones comunes

- **Respuestas.** Todas las herramientas devuelven un único objeto JSON compacto, con las claves
  en castellano. Los campos sin valor se omiten o van a `null`.
- **Tamaño.** Cada respuesta se limita a 30.000 caracteres. Si una página no cabe, se recorta por
  el final y la respuesta lo indica con `truncado`.
- **Paginación.** `pagina` empieza en 0; `por_pagina` va de 1 a 25 (10 por defecto). `hay_mas`
  dice si queda algo después de la página.
- **Identificadores.** Un conjunto de datos se identifica por su `id` (el último tramo de su URL
  en `https://datos.gob.es/catalogo/...`). Las herramientas aceptan el `id` o la URL completa. Los
  títulos se repiten entre organismos: identifica cada conjunto por su `id`.
- **Fechas.** Las de entrada van en formato `AAAA-MM-DD`. Las de salida se muestran en hora
  peninsular española (`Europe/Madrid`); cuando el origen solo da el día, se muestra el día sin
  hora.
- **Fuente.** Cada respuesta acaba con `fuente`, el texto de atribución que hay que citar al
  reutilizar los datos.
- **Errores.** Una entrada no válida o un fallo del servicio de origen se devuelven como error de
  la herramienta, con un mensaje corto en castellano que dice qué corregir o que se reintente más
  tarde.

## Herramientas

### `buscar_datasets`

Busca conjuntos de datos en el catálogo de datos.gob.es.

| Parámetro | Tipo | Por defecto | Descripción |
| --- | --- | --- | --- |
| `texto` | texto | — | Palabras a buscar en el título, la descripción y las palabras clave. Máximo 6 palabras y 200 caracteres. Ver [cómo busca](#cómo-busca-buscar_datasets). |
| `tematica` | texto | — | Id o nombre de una temática oficial, por ejemplo `medio-ambiente` o `Salud` (ver `listar_tematicas`). |
| `publicador` | texto | — | Código del organismo publicador, por ejemplo `EA0042823` (INE) o `L01280796` (Ayuntamiento de Madrid). Se obtiene con `buscar_organismos`. |
| `formato` | texto | — | Solo conjuntos con algún fichero declarado en este formato: `csv`, `json`, `xlsx`, `xls`, `excel` (xls y xlsx), `xml`, `pdf`, `px`, `shp`, `geojson`… |
| `modificado_desde` | fecha | — | Día mínimo de última modificación, incluido. |
| `modificado_hasta` | fecha | — | Día máximo de última modificación, incluido. |
| `frase_exacta` | booleano | `false` | `texto` debe aparecer como frase contigua en uno de los campos. |
| `solo_titulo` | booleano | `false` | Busca `texto` solo en el título. |
| `recientes_primero` | booleano | `false` | Ordena por fecha de modificación descendente. |
| `pagina`, `por_pagina` | entero | `0`, `10` | Paginación. |

Todos los parámetros son opcionales y combinables. Sin ninguno, lista el catálogo completo
(unos 118.000 conjuntos en diciembre de 2026) y lo avisa en una `nota`.

**Respuesta.** `consulta` (los filtros realmente aplicados, dónde se buscó y el orden), `total`
(cuando se puede contar), `pagina`, `por_pagina`, `resultados`, `hay_mas`, `fuente` y, si la
búsqueda cayó a la API, `nota_busqueda`. Cada resultado trae `id`, `titulo`, `descripcion`
(recortada a 300 caracteres), `publicador` (código), `organismo` (nombre), `tematicas`,
`modificado` y `url`.

Ejemplo real (diciembre de 2026), `{"texto": "calidad del aire", "formato": "csv", "por_pagina": 2}`,
con las descripciones acortadas:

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

Ficha compacta de un conjunto de datos.

| Parámetro | Tipo | Por defecto | Descripción |
| --- | --- | --- | --- |
| `dataset_id` | texto | obligatorio | El `id` devuelto por `buscar_datasets`, o la URL del conjunto en datos.gob.es/catalogo. |

**Respuesta.** `id`, `url`, `titulo`, `descripcion` (hasta 2.000 caracteres), `publicador`
(`codigo`, `nombre` y `uri`), `tematicas` (`id` y `nombre`), `palabras_clave` (hasta 25),
`publicado`, `modificado`, `frecuencia_actualizacion`, `idiomas`, `ambito_geografico`,
`licencia` (la del conjunto), `licencias_ficheros` (las que declaran sus ficheros, hasta 5),
`identificador_origen`, `distribuciones_muestra` (5 ficheros, con los mismos campos que
`listar_distribuciones`), `hay_mas_distribuciones` y `fuente`.

Puede traer además avisos: `aviso_fecha` (fecha de modificación posterior a hoy, un error en
origen), `nota_licencia` / `nota_licencias` (sin licencia declarada, o más licencias de las que
se muestran) y `nota_distribuciones` (no se pudo consultar la lista de ficheros). Los nombres de
las temáticas y del organismo y las licencias de los ficheros son opcionales: si el portal tarda
o falla al darlos, se omiten.

### `listar_distribuciones`

Ficheros descargables (distribuciones) de un conjunto de datos.

| Parámetro | Tipo | Por defecto | Descripción |
| --- | --- | --- | --- |
| `dataset_id` | texto | obligatorio | El `id` devuelto por `buscar_datasets`, o la URL del conjunto. |
| `formato` | texto | — | Solo ficheros declarados en este formato (mismos valores que en `buscar_datasets`). |
| `pagina`, `por_pagina` | entero | `0`, `10` | Paginación. |

**Respuesta.** `dataset_id`, `url`, `publicador`, `organismo`, `modificado`, `distribuciones`,
`hay_mas`, `fuente` y, si hace falta, `nota` (por ejemplo, que el conjunto no tiene ficheros
registrados). Cada distribución trae `titulo`, `formato`, `url_acceso` (la página o servicio de
acceso), `url_descarga` (solo si el origen da además un enlace directo distinto) y
`tamano_bytes` (si se conoce). Los enlaces de más de 2.000 caracteres no se muestran; en su lugar
va una `nota` que remite a la ficha del catálogo.

### `buscar_organismos`

Busca organismos publicadores y da su código para el filtro `publicador`.

| Parámetro | Tipo | Por defecto | Descripción |
| --- | --- | --- | --- |
| `texto` | texto | — | Palabras del nombre (todas, sin distinguir mayúsculas ni tildes), por ejemplo `ayuntamiento malaga` o `junta andalucia`, o un código. Sin él, devuelve los que más conjuntos publican. |

**Respuesta.** `consulta`, `total`, `organismos` (hasta 25, cada uno con `codigo`, `nombre` y
`datasets`, el número de conjuntos que publica) y `fuente`. Solo conoce organismos con algún
conjunto en el catálogo; la lista se guarda 24 horas en memoria.

Ejemplo real, `{"texto": "ayuntamiento malaga"}`:

```json
{
  "consulta": "ayuntamiento malaga",
  "total": 1,
  "organismos": [{"codigo": "L01290672", "nombre": "Ayuntamiento de Málaga", "datasets": 1381}],
  "fuente": "Fuente: datos.gob.es (catálogo nacional de datos abiertos). Al reutilizar, cita el organismo publicador y la fecha de última modificación de cada conjunto de datos."
}
```

### `listar_tematicas`

Las 22 temáticas oficiales del catálogo. Sin parámetros.

**Respuesta.** `tematicas` (cada una con `id`, por ejemplo `medio-ambiente`, y `nombre`, por
ejemplo «Medio ambiente»), `total` y `fuente`. La lista se guarda 24 horas en memoria.

### `buscar_boja`

Busca disposiciones del Boletín Oficial de la Junta de Andalucía, desde 1979. No usa el catálogo:
consulta la API de búsqueda de la Junta.

| Parámetro | Tipo | Por defecto | Descripción |
| --- | --- | --- | --- |
| `texto` | texto | obligatorio | Palabras o frase a buscar. Sin `frase_exacta` deben aparecer todas, en cualquier orden. Máximo 8 palabras y 200 caracteres. |
| `frase_exacta` | booleano | `false` | Solo devuelve disposiciones que contienen la frase literal. Recomendado para nombres de organismos, empresas o lugares. |
| `campo` | `todo` · `sumario` · `texto` | `todo` | Dónde buscar: el sumario (el título de la disposición), el cuerpo o ambos. |
| `organismo` | texto | — | Palabras del organismo emisor, por ejemplo `Consejería de Sostenibilidad` o `Servicio Andaluz de Salud`. |
| `desde`, `hasta` | fecha | — | Fechas mínima y máxima de publicación, incluidas. |
| `pagina`, `por_pagina` | entero | `0`, `10` | Paginación. |

**Respuesta.** `consulta`, `total` (y `total_es_minimo` cuando llega al tope de 10.000),
`pagina`, `por_pagina`, `resultados`, `hay_mas` y `fuente`. Con `frase_exacta` trae además
`candidatos_api` (cuántos candidatos dio la API) y `candidatos_revisados`, y una `nota` si no se
revisaron todos o no hubo ninguno literal. Cada resultado trae `fecha`, `boja` (número de
boletín), `disposicion` (número de disposición), `organismo`, `tipo`, `sumario`, `url`, `pdf`,
hasta dos `fragmentos` con el texto alrededor de lo buscado y, con `frase_exacta`,
`frase_exacta_encontrada`.

Ejemplo real, `{"texto": "olivo centenario", "frase_exacta": true, "desde": "2000-03-01", "hasta": "2000-03-31"}`
(`tipo` llega vacío en las disposiciones antiguas):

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

## Cómo busca `buscar_datasets`

Todos los filtros se pueden combinar entre sí.

La búsqueda va por el punto SPARQL del portal. Si este falla o tarda más de 15 segundos, se
repite con la API de datos, que solo busca en el título y no da el total; la respuesta lo indica
en `nota_busqueda`. Las reglas de esa vía de respaldo son las de los puntos «Texto (vía de
respaldo)» y «Frase exacta» de abajo.

- **Texto.** Deben aparecer todas las palabras, en cualquier orden, en el título, la descripción
  o las palabras clave (con `solo_titulo`, solo en el título), sin distinguir mayúsculas ni
  tildes. Cada palabra puede estar en un campo distinto; si con varias palabras muy comunes esa
  búsqueda tarda más de 6 segundos, se repite exigiendo todas en un mismo campo, que es siempre
  rápido, y la respuesta lo indica en `consulta.coincidencia`. Las palabras de 5 letras o más
  casan también como comienzo de otra (`contamina` encuentra «contaminación»); las más cortas,
  como palabra completa o con su plural (`EPA`, `epas`). Los signos separan palabras y las de
  una sola letra se ignoran; si no queda ninguna de dos letras o más (`I+D+i`), se busca tal
  cual en el título por la vía de respaldo. Se ignoran los artículos y preposiciones castellanos
  y las palabras vacías inglesas más comunes (*the*, *of*, *and*, *or*…). Máximo 6 palabras. Sin
  fechas ni `recientes_primero`, salen primero los resultados con más palabras en el título.
- **Texto (vía de respaldo).** Deben aparecer todas las palabras en el título, en cualquier
  orden, sin distinguir mayúsculas ni tildes. Las palabras de hasta 4 letras casan solo como
  palabra completa, con su plural (`IVA` no encuentra «deportivas»; `ruta` encuentra «rutas» y
  `PYME`, «pymes»). Las más largas casan también dentro de otra (`contamin` encuentra
  «contaminación»). Los signos separan palabras (`50%` busca «50», no «500»; `calidad,aire`
  busca las dos palabras), salvo los que pueden formar parte de una: el guion, el punto, el
  apóstrofo, el guion bajo y `+` se buscan tal cual dentro de una palabra (`covid-19`, `I+D+i`,
  `1.000`), y la coma y los dos puntos, solo entre cifras (`1,5`). Los artículos y preposiciones
  se ignoran. Se admiten como máximo 6 palabras, sin contar esas: con más, la búsqueda se rechaza
  con un error que pide reducirlas. El título se mira en todos sus idiomas, pero se muestra el
  castellano: un resultado puede enseñar un título que no contiene la palabra buscada porque esta
  aparece en otro idioma.
- **Frase exacta.** Con `frase_exacta` el texto debe aparecer contiguo en uno de los campos (en
  la vía de respaldo, en el título). Se descartan las comillas o signos de sus extremos, y si la
  frase empieza o acaba en una palabra corta, ese extremo casa como palabra completa.
- **Formato.** Se mira el formato que cada organismo declara en sus ficheros, ya sea con el
  vocabulario europeo de tipos de fichero o con un tipo MIME. La correspondencia es exacta: `xml`
  no devuelve ficheros Excel ni KML, y `xlsx` no devuelve `xls` (`excel` devuelve ambos).
- **Fechas.** `modificado_desde` y `modificado_hasta` filtran por **día** en hora peninsular
  española, ambos incluidos: el día que se filtra es el mismo que se muestra, también cuando el
  organismo guarda la fecha en otra zona horaria.
- **Orden.** Con fechas o con `recientes_primero`, los resultados salen por fecha de modificación
  descendente; los conjuntos sin fecha, o con una fecha futura (errónea en origen), van al final.
  Sin ellos, el orden es el que da el portal.
- **Organismos.** Para los datos de un organismo, usa `publicador` con su código (búscalo con
  `buscar_organismos`), no su nombre en `texto`: el nombre del organismo no suele figurar en el
  título ni en la descripción de sus conjuntos.

## Cómo busca `buscar_boja`

Usa la API de búsqueda que la Junta de Andalucía enlaza desde sus conjuntos «BOJA - Disposiciones
del año…» del catálogo
(`https://www.juntadeandalucia.es/ssdigitales/datasets/contentapi/search/boja.json`), un
Elasticsearch con consultas en sintaxis Lucene.

- **Palabras.** Deben aparecer todas, en cualquier orden. El buscador de la Junta reduce las
  palabras a su raíz: «olivo» encuentra también «olivar» u «olivos».
- **Frase exacta.** Con `frase_exacta`, se piden a la API los candidatos de la frase y se
  comprueba en el sumario y el texto de cada uno que la frase aparece literal (sin distinguir
  mayúsculas, tildes ni espacios). Por ejemplo, «olivo centenario» da unos 70 candidatos por las
  variantes de las palabras, y solo 3 tienen la frase literal. Se revisan como mucho 200
  candidatos, de los más recientes a los más antiguos; si hay más, la respuesta lo dice y
  conviene acotar con fechas u organismo.
- **Organismo.** Los anuncios municipales figuran como «Ayuntamientos», sin el nombre del pueblo:
  para un ayuntamiento concreto, pon su nombre en `texto` con `campo="sumario"`.
- **Total.** La API no cuenta más allá de 10.000 (`total_es_minimo`) ni pagina más allá.
- **Caracteres especiales.** Los signos que tienen significado en Lucene (`+`, `(`, `/`…) se
  tratan como separadores, así que el texto del usuario no puede alterar la consulta.

## Notas de diseño

- **Dos fuentes para una búsqueda.** La [API de datos](https://datos.gob.es/es/apidata) del portal
  solo filtra por una ruta cada vez (por título, por temática, por organismo…), no combina
  filtros, no busca en la descripción y no da totales. El
  [punto SPARQL](https://datos.gob.es/es/sparql) (Virtuoso) sí permite todo eso, así que
  `buscar_datasets` lo usa primero y vuelve a la API si falla. La ficha y las distribuciones se
  leen de la API.
- **Parámetros no documentados de la API.** Para combinar filtros, recortar respuestas y ordenar,
  el servidor usa cuatro parámetros que funcionan pero **no están en la documentación** del
  portal: `_view`, `_properties`, `_where` y `_orderBy`. Si el portal cambia de plataforma pueden
  dejar de funcionar; `tests/test_live.py` lo detecta.
- **Entradas seguras.** La API interpreta el texto de búsqueda como expresión regular, así que se
  convierte en un patrón literal antes de enviarlo. En SPARQL, cada palabra se reduce a letras y
  dígitos antes de ponerla entre comillas en `bif:contains`, y los demás filtros reutilizan los
  fragmentos ya validados de `query.py`: el texto del usuario no puede alterar la consulta.
- **Particularidades del punto SPARQL**, medidas al construirlo:
  - Rechaza `Accept: application/json` (HTTP 406): hay que pedir
    `application/sparql-results+json`.
  - `bif:contains` distingue tildes, así que cada palabra se busca con sus variantes (con y sin
    tilde, con ñ y sin ella) unidas con OR; y tiene que ir dentro de cada rama del `UNION`.
  - Con varias palabras comunes en campos distintos puede tardar más de 30 segundos: por eso, a
    los 6 segundos, se repite exigiendo todas en un mismo campo.
  - Algunas palabras inglesas cortas (como *or*) lo ralentizan mucho: se ignoran.
  - Los nombres de los organismos están en `foaf:name`; las licencias, en las distribuciones y no
    en el conjunto; el ámbito geográfico (`dct:spatial`) llega a provincia, no a municipio.
- **Cliente HTTP prudente.** Nunca sigue el enlace `next` de la API (usa http, pierde el tamaño
  de página y aparece aunque no queden resultados): la paginación se construye aparte. Reintenta solo errores temporales, como mucho 4 peticiones a la vez, y convierte las
  páginas HTML de error en mensajes cortos.
- **Presupuesto de salida.** Los clientes MCP avisan o cortan cuando una respuesta es muy grande
  (Claude Code avisa a 10.000 *tokens* y corta a 25.000), así que las respuestas se recortan a lo
  útil y se limitan a 30.000 caracteres.

## Limitaciones conocidas

- La búsqueda de texto completo depende del punto SPARQL del portal, que no tiene límites de uso
  publicados. Si falla, se busca solo en el título y sin total.
- El buscador de texto distingue tildes; el servidor lo compensa buscando cada palabra con sus
  variantes. Una palabra con dos tildes o una grafía rara puede quedarse sin alguna variante.
- Con varias palabras muy comunes, la búsqueda puede pasar a exigirlas en un mismo campo (ver
  «Texto»): entonces encuentra menos, sobre todo cuando las palabras están en palabras clave
  distintas.
- El total cuenta conjuntos de datos distintos; si su recuento tarda más de 10 segundos, la
  respuesta sale sin `total`.
- El **formato** es el que declara cada organismo: si falta o es genérico, el filtro no encuentra
  el fichero.
- La **temática** también la elige cada organismo: algunos clasifican todo bajo una misma
  temática, y con ellos ese filtro no sirve.
- El orden por fecha es aproximado en el detalle: el catálogo mezcla fechas con hora y sin ella,
  y en zonas horarias distintas, así que dentro de un mismo día, o entre dos modificaciones
  separadas por pocas horas alrededor de la medianoche, el orden puede no ser exacto. El filtro
  por día sí lo es.
- En las fichas, los nombres de las temáticas y de los organismos y las licencias de los ficheros
  son opcionales: si el portal tarda o falla al darlos, se omiten.
- `buscar_organismos` solo conoce organismos con algún conjunto en el catálogo.
- Las combinaciones más pesadas tardan unos 6-7 segundos (varias palabras comunes, o un formato
  sobre todo el catálogo). En la vía de respaldo, hasta unos 13 segundos; a los 30 se abandona la
  consulta y se pide acotarla.
- En el BOJA, una frase exacta revisa como mucho 200 candidatos, y la API no cuenta ni pagina más
  allá de 10.000 resultados.
