<div align="center">

# datosgob-mcp

**El catálogo de datos abiertos de España, y el BOJA, al alcance de cualquier asistente de IA.**

Un servidor **no oficial** del [Model Context Protocol](https://modelcontextprotocol.io) para el
catálogo nacional de datos abiertos [datos.gob.es](https://datos.gob.es) y el buscador del
Boletín Oficial de la Junta de Andalucía (BOJA).

[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/MCP-server-6E56CF)](https://modelcontextprotocol.io)
![Transport](https://img.shields.io/badge/transport-stdio-0A7EA4)
[![License: EUPL 1.2](https://img.shields.io/badge/license-EUPL%201.2-blue.svg)](LICENSE)
![Read-only](https://img.shields.io/badge/tools-read--only-lightgrey.svg)

[Inicio rápido](#inicio-rápido) ·
[Conectar un cliente](#conectar-un-cliente) ·
[Herramientas disponibles](#herramientas-disponibles) ·
[Referencia](Resources/Reference.es.md)

**Español** · [English](README.en.md)

</div>

---

Da a tu asistente de IA acceso directo al catálogo de datos abiertos de las administraciones
españolas.

Este servidor permite que cualquier cliente MCP (Claude, Codex, Cursor, VS Code, Windsurf,
Gemini CLI, opencode y otros) busque en el catálogo de [datos.gob.es](https://datos.gob.es), el
portal nacional que reúne los conjuntos de datos (*datasets*) que publican ministerios,
comunidades autónomas, diputaciones, ayuntamientos, universidades y otros organismos. Pregunta en
lenguaje natural, por ejemplo *"¿Qué datos abiertos hay sobre calidad del aire en CSV?"*, y el
asistente encontrará los conjuntos de datos, te dirá quién los publica y cuándo se actualizaron
por última vez, y te dará los enlaces para descargar sus ficheros.

Además incluye una herramienta para buscar en el **texto completo del BOJA** desde 1979.

| | |
| --- | --- |
| **Transporte** | `stdio` |
| **Autenticación** | Ninguna: el catálogo y el BOJA son públicos |
| **Cobertura** | Catálogo nacional de datos.gob.es (unos 118.000 conjuntos de datos de unos 240 organismos publicadores) y BOJA desde 1979 |
| **Qué devuelve** | Metadatos y enlaces: ficha del dataset, organismo, temáticas, fechas, licencias y ficheros descargables. **No devuelve cifras ni descarga los ficheros** |
| **Idioma** | Herramientas, descripciones y respuestas en castellano |
| **Estado** | No oficial, sin relación con datos.gob.es, Red.es ni la Junta de Andalucía |

**Por qué usarlo**

- **Búsqueda de verdad en el catálogo.** Busca en el título, la descripción y las palabras clave,
  sin distinguir mayúsculas ni tildes, y da el total de resultados. La API pública del portal
  solo permite buscar en el título; este servidor usa además su punto SPARQL.
- **Filtros combinables.** Temática, organismo publicador, formato de fichero y fechas de
  modificación, todos a la vez y con orden por fecha.
- **Respuestas compactas.** JSON recortado a lo útil, paginado y con un tope de tamaño, para que
  el asistente no se ahogue con las respuestas del portal.
- **Siempre con fuente.** Cada resultado lleva el organismo publicador, la fecha de última
  modificación y la URL del conjunto de datos en datos.gob.es, como exigen las condiciones de
  reutilización.
- **El BOJA, por texto completo.** Búsqueda por palabras o por frase exacta comprobada
  literalmente, con filtros de organismo y fechas.

## Contenido

- [Inicio rápido](#inicio-rápido)
- [Instalación](#instalación)
  - [Ejecutar en local](#ejecutar-en-local)
  - [Conectar un cliente](#conectar-un-cliente)
- [Preguntas de ejemplo](#preguntas-de-ejemplo)
- [Herramientas disponibles](#herramientas-disponibles)
- [Cómo busca](#cómo-busca)
- [Desarrollo](#desarrollo)
- [Solución de problemas](#solución-de-problemas)
- [Limitaciones](#limitaciones)
- [Privacidad](#privacidad)
- [Fuente de los datos y atribución](#fuente-de-los-datos-y-atribución)
- [Enlaces](#enlaces)
- [Trabajo en curso y aviso legal](#trabajo-en-curso-y-aviso-legal)
- [Contribuciones](#contribuciones)
- [Licencia](#licencia)

## Inicio rápido

1. Instala [`uv`](https://docs.astral.sh/uv/) y clona el repositorio ([detalles](#ejecutar-en-local)).
2. Registra el servidor en tu cliente, por ejemplo con Claude Code:

   ```bash
   claude mcp add datosgob -- uv run --directory /path/to/datosgob-mcp datosgob-mcp
   ```

3. Haz una pregunta: *"Busca en datos.gob.es conjuntos de datos sobre calidad del aire con ficheros CSV."*

## Instalación

### Ejecutar en local

**Requisitos:** Python 3.11 o superior y [`uv`](https://docs.astral.sh/uv/). `uv` descarga la
versión de Python que haga falta si no la tienes.

```bash
git clone https://github.com/jlrpalomar/datosgob-mcp.git
```

```bash
cd datosgob-mcp
```

```bash
uv sync
```

```bash
uv run datosgob-mcp
```

El servidor arranca con el transporte `stdio` y espera a un cliente MCP. No muestra nada hasta
que se conecta un cliente; es lo esperado. Para salir, pulsa `Ctrl+C`.

Para actualizar un clon existente, ejecuta `git pull` y después `uv sync` de nuevo.

<details>
<summary>Sin clonar: ejecutarlo directamente desde GitHub con <code>uvx</code></summary>

`uvx` descarga el código, lo instala en un entorno temporal y lo arranca:

```bash
uvx --from git+https://github.com/jlrpalomar/datosgob-mcp datosgob-mcp
```

En los fragmentos de configuración de abajo, usa entonces `"command": "uvx"` y
`"args": ["--from", "git+https://github.com/jlrpalomar/datosgob-mcp", "datosgob-mcp"]`.
Para pasar a una versión nueva, ejecuta `uv cache clean` o añade `--refresh` a los argumentos.

</details>

### Conectar un cliente

En los fragmentos siguientes, sustituye `/path/to/datosgob-mcp` por la ruta absoluta de tu clon.

#### Clientes de línea de comandos (una línea)

| Cliente | Comando |
| --- | --- |
| Claude Code | `claude mcp add datosgob -- uv run --directory /path/to/datosgob-mcp datosgob-mcp` |
| Codex (OpenAI) | `codex mcp add datosgob -- uv run --directory /path/to/datosgob-mcp datosgob-mcp` |
| VS Code | `code --add-mcp '{"name":"datosgob","command":"uv","args":["run","--directory","/path/to/datosgob-mcp","datosgob-mcp"]}'` |

En Claude Code el registro vale por defecto solo para el proyecto en el que lo ejecutas; añade
`--scope user` para tenerlo en todos.

#### Clientes con un fichero JSON

La mayoría de los clientes leen el mismo bloque. Pégalo en el fichero de tu cliente y reinícialo:

```json
{
	"mcpServers": {
		"datosgob": {
			"command": "uv",
			"args": ["run", "--directory", "/path/to/datosgob-mcp", "datosgob-mcp"]
		}
	}
}
```

| Cliente | Fichero de configuración |
| --- | --- |
| Claude Desktop (macOS) | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Claude Desktop (Windows) | `%APPDATA%\Claude\claude_desktop_config.json` |
| Cursor | `~/.cursor/mcp.json` (global) o `.cursor/mcp.json` (proyecto) |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` |
| Gemini CLI | `~/.gemini/settings.json` |
| Cline, LM Studio y otros | El fichero de ajustes MCP del cliente (mismo bloque `mcpServers`) |

Algunos clientes usan un formato distinto:

<details>
<summary>VS Code (<code>.vscode/mcp.json</code>): clave <code>servers</code> y un <code>type</code></summary>

```json
{
	"servers": {
		"datosgob": {
			"type": "stdio",
			"command": "uv",
			"args": ["run", "--directory", "/path/to/datosgob-mcp", "datosgob-mcp"]
		}
	}
}
```

</details>

<details>
<summary>Codex (<code>~/.codex/config.toml</code>): TOML en lugar de JSON</summary>

```toml
[mcp_servers.datosgob]
command = "uv"
args = ["run", "--directory", "/path/to/datosgob-mcp", "datosgob-mcp"]
```

</details>

<details>
<summary>opencode (<code>~/.config/opencode/opencode.jsonc</code>): clave <code>mcp</code> con <code>type</code> y un array de comando</summary>

```json
{
	"mcp": {
		"datosgob": {
			"type": "local",
			"command": ["uv", "run", "--directory", "/path/to/datosgob-mcp", "datosgob-mcp"],
			"enabled": true
		}
	}
}
```

</details>

## Preguntas de ejemplo

- "¿Qué conjuntos de datos sobre calidad del aire hay en datos.gob.es con ficheros CSV?"
- "¿Qué datos abiertos publica el Ayuntamiento de Málaga sobre transporte?"
- "Dame los conjuntos de datos de medio ambiente que se han actualizado este mes."
- "¿Qué licencia tienen los ficheros de este conjunto de datos, y dónde los descargo en JSON?"
- "Busca en el BOJA las disposiciones que mencionan la frase «olivo centenario»."
- "¿Qué ha publicado en el BOJA la Consejería de Sostenibilidad sobre vías pecuarias en 2025?"

## Herramientas disponibles

El servidor expone seis herramientas de solo lectura. Las cinco primeras trabajan sobre el
catálogo de datos.gob.es; la sexta, sobre el BOJA.

| Herramienta | Descripción |
| --- | --- |
| `buscar_datasets` | Busca conjuntos de datos por palabras en el título, la descripción y las palabras clave, con filtros opcionales de temática, organismo publicador, formato y fechas de modificación. Da el total de resultados y el nombre de cada organismo. Paginada. |
| `obtener_dataset` | Ficha de un conjunto de datos: descripción, organismo, temáticas, palabras clave, fechas, frecuencia de actualización, ámbito geográfico, licencias y una muestra de 5 de sus ficheros. |
| `listar_distribuciones` | Ficheros descargables de un conjunto de datos (enlace de acceso y, si existe, de descarga directa), paginados y filtrables por formato. |
| `buscar_organismos` | Busca organismos publicadores por nombre o código y da su código para el filtro `publicador`, con cuántos conjuntos de datos publica cada uno. |
| `listar_tematicas` | Las 22 temáticas oficiales del catálogo (id y nombre), que acepta el filtro `tematica`. |
| `buscar_boja` | Busca disposiciones del Boletín Oficial de la Junta de Andalucía (desde 1979) por palabras o frase exacta, en el sumario, el texto completo o ambos, con filtros de organismo y fechas. |

Los parámetros de cada herramienta, los campos de sus respuestas y ejemplos reales están en la
[referencia](Resources/Reference.es.md#herramientas).

Cómo usa las herramientas (caso habitual):

```mermaid
sequenceDiagram
    participant A as Asistente de IA
    participant S as Servidor datosgob-mcp
    participant P as datos.gob.es

    Note over A,S: Opcional · traducir un nombre en un filtro
    A->>S: buscar_organismos("ayuntamiento malaga")
    S->>P: lista de organismos (en caché 24 h)
    S-->>A: código del organismo (L01290672)

    Note over A,S: Paso 1 · buscar
    A->>S: buscar_datasets(texto, publicador, formato...)
    S->>P: consulta SPARQL (si falla, API de datos)
    S-->>A: resultados (id, título, organismo, fecha) + total

    Note over A,S: Paso 2 · la ficha
    A->>S: obtener_dataset(id)
    S->>P: ficha, licencias y muestra de ficheros
    S-->>A: ficha compacta

    Note over A,S: Paso 3 · los ficheros
    A->>S: listar_distribuciones(id, formato)
    S->>P: distribuciones del dataset
    S-->>A: enlaces de acceso y descarga
```

El servidor envía al cliente unas instrucciones con este flujo y con consejos de búsqueda, así
que no hace falta explicárselo al asistente. El orden es el habitual, no obligatorio: cualquier
herramienta se puede llamar en cualquier momento con un `id` válido.

Las seis herramientas están anotadas con `readOnlyHint`, `idempotentHint` y `openWorldHint`, y
con `destructiveHint` a falso.

## Cómo busca

Un resumen; el detalle completo está en la [referencia](Resources/Reference.es.md#cómo-busca-buscar_datasets).

- **Texto.** Deben aparecer todas las palabras, en cualquier orden, en el título, la descripción
  o las palabras clave, sin distinguir mayúsculas ni tildes. Las palabras de 5 letras o más
  casan también como comienzo de otra (`contamina` encuentra «contaminación»); las más cortas,
  como palabra completa o con su plural. Los artículos y preposiciones se ignoran. Máximo 6
  palabras.
- **Vía de respaldo.** La búsqueda completa va por el punto SPARQL del portal. Si este falla o
  tarda más de 15 segundos, se busca con la API de datos, que solo mira el título y no da el
  total; la respuesta lo indica en `nota_busqueda`.
- **Filtros.** Temática, organismo, formato (`csv`, `json`, `xlsx`, `excel`, `geojson`…) y fechas
  de modificación por día en hora peninsular, combinables entre sí.
- **BOJA.** El buscador de la Junta reduce las palabras a su raíz («olivo» encuentra también
  «olivar» u «olivos»). Con `frase_exacta`, el servidor comprueba en cada candidato que la frase
  aparece literal.

## Desarrollo

El servidor es un paquete pequeño en `src/datosgob_mcp/`:

| Fichero | Función |
| --- | --- |
| `server.py` | Punto de entrada (`datosgob-mcp`); arranca el servidor por `stdio`. |
| `tools.py` | La instancia del servidor MCP, las seis herramientas, la vuelta a la API cuando falla SPARQL y el tope de tamaño de las respuestas. |
| `client.py` | Cliente HTTP de la API de datos del portal (httpx): reintentos solo de errores temporales y mensajes de error cortos. |
| `sparql.py` | Consultas al punto SPARQL del portal (texto completo, totales, nombres de organismo y licencias). |
| `query.py` | Validación de las entradas y construcción de las consultas de la API, incluida la tabla de formatos. |
| `normalize.py` | Normalización de las respuestas del portal, que llegan con tipos distintos para un mismo campo. |
| `boja.py` | Cliente y consultas del buscador del BOJA, y comprobación local de la frase exacta. |
| `config.py` | Direcciones, plazos, límites de tamaño e instrucciones que el servidor envía al cliente. |

Las decisiones de diseño y las particularidades de las APIs del portal están en la
[referencia](Resources/Reference.es.md#notas-de-diseño).

Ejecuta las pruebas (con las APIs simuladas, sin red):

```bash
uv run pytest
```

Comprobación contra los servicios reales (alrededor de un centenar de peticiones pequeñas a
datos.gob.es y al BOJA):

```bash
DATOSGOB_LIVE=1 uv run pytest tests/test_live.py
```

Las pruebas en vivo usan conjuntos de datos y disposiciones concretos como referencia: si el
portal los retira habrá que elegir otros. Las que llevan `sparql` en el nombre usan el punto
SPARQL, las de `boja` el buscador de la Junta y el resto fuerzan la vía de respaldo de la API.

## Solución de problemas

| Síntoma | Solución |
| --- | --- |
| El servidor no aparece en el cliente | Comprueba que `/path/to/datosgob-mcp` es una ruta absoluta y reinicia el cliente por completo. En Claude Code, mira el alcance con `claude mcp list` desde el directorio del proyecto. |
| `datos.gob.es falló al procesar la consulta (HTTP 900)` u otro error del portal | El portal está caído o limitando peticiones durante un rato. Inténtalo más tarde. |
| Las respuestas traen `nota_busqueda` | El punto SPARQL no respondió y se buscó solo en el título, sin total. Suele ser temporal. |
| Una búsqueda no encuentra nada | Prueba con menos palabras, sinónimos o la raíz de la palabra (`contamina`). Para los datos de un organismo, usa el filtro `publicador` con su código en lugar de su nombre en el texto. |
| El filtro de temática no sirve con un organismo | Algunos organismos clasifican todo bajo una misma temática (por ejemplo, «Sector público»). Busca por texto. |
| Los cambios en el código no se notan | El cliente arranca el servidor al abrir la sesión: abre una nueva o reinicia el cliente. |

## Limitaciones

- Los datos dependen de los servicios públicos de datos.gob.es y de la Junta de Andalucía; la
  disponibilidad y los tiempos de respuesta son los suyos.
- Solo metadatos y enlaces: el servidor no descarga ni lee el contenido de los ficheros.
- La calidad de los metadatos es la que declara cada organismo: si un fichero no declara su
  formato, o lo declara de forma genérica, el filtro de formato no lo encuentra.
- El punto SPARQL del portal no tiene límites de uso publicados. Si falla, la búsqueda cae a la
  API, que solo mira el título.
- Parte del funcionamiento depende de parámetros de la API que funcionan pero no están en su
  documentación; si el portal cambia de plataforma pueden dejar de funcionar
  ([detalle](Resources/Reference.es.md#notas-de-diseño)).
- El BOJA no cuenta ni pagina más allá de 10.000 resultados, y una frase exacta revisa como
  mucho 200 candidatos.
- No hay herramienta para el BOE ni para otros boletines autonómicos.

La lista completa está en la [referencia](Resources/Reference.es.md#limitaciones-conocidas).

## Privacidad

No se necesita autenticación ni datos personales. El servidor solo envía a datos.gob.es y al
buscador del BOJA las consultas necesarias para responder, con un identificador de cliente
genérico (`datosgob-mcp/<versión>`) que no lleva datos del equipo ni del usuario. No guarda
nada en disco: la lista de temáticas y la de organismos se guardan 24 horas en memoria.

## Fuente de los datos y atribución

Los metadatos proceden del catálogo [datos.gob.es](https://datos.gob.es), que gestiona Red.es
para el Ministerio para la Transformación Digital y de la Función Pública, y se obtienen de su
[API de datos](https://datos.gob.es/es/apidata) y su
[punto SPARQL](https://datos.gob.es/es/sparql). Su reutilización exige citar la fuente y la fecha
de última actualización, sin sugerir que el titular respalda el uso que se haga de ellos.

Las disposiciones del BOJA proceden de la API de búsqueda de la Junta de Andalucía, la misma
que enlazan sus conjuntos de datos «BOJA - Disposiciones del año…» en el catálogo.

El proyecto se inspiró en el ejercicio «Agente conversacional con MCP Server para datos.gob.es»,
elaborado en el marco de la Iniciativa Aporta (Ministerio para la Transformación Digital y de la
Función Pública, a través de Red.es) y publicado bajo licencia
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). De él se tomaron el concepto de las
herramientas y el mapa de rutas de la API; el código es nuevo.

## Enlaces

- [Model Context Protocol](https://modelcontextprotocol.io)
- [datos.gob.es](https://datos.gob.es) · [API de datos](https://datos.gob.es/es/apidata) · [Punto SPARQL](https://datos.gob.es/es/sparql)
- [Boletín Oficial de la Junta de Andalucía](https://www.juntadeandalucia.es/eboja.html)
- [Referencia de herramientas y búsqueda](Resources/Reference.es.md)
- [MCP oficial del INE](https://github.com/es-ine/mcp), para estadísticas oficiales (paro, IPC, población…)

## Trabajo en curso y aviso legal

### Trabajo en curso

Este proyecto está en desarrollo. Las herramientas y el formato de sus respuestas pueden cambiar
entre versiones.

### Aviso legal

Este proyecto **no es oficial** y no tiene relación con datos.gob.es, Red.es, el Ministerio para
la Transformación Digital y de la Función Pública, la Junta de Andalucía ni los organismos que
publican los datos.

El software se ofrece **"tal cual"**, sin garantía de ningún tipo, ni expresa ni implícita, en
los términos de la licencia. El uso que se haga de él y de los datos que devuelve es
responsabilidad de quien lo utiliza; antes de basar una decisión en un dato, compruébalo en la
fuente original.

## Contribuciones

Las contribuciones son bienvenidas mediante incidencias (*issues*) y *pull requests*. Las *pull
requests* deben incluir pruebas y, si cambia el comportamiento, la documentación actualizada (este
README, su versión en inglés y la referencia). Las pruebas no deben depender de la red: usa las
APIs simuladas de `tests/conftest.py`, y deja las comprobaciones contra los servicios reales para
`tests/test_live.py`.

No uses nombres de personas reales en ejemplos, pruebas ni documentación.

Para comunicar un problema de seguridad, consulta [SECURITY.md](SECURITY.md).

## Licencia

El código de este proyecto se publica bajo la
[Licencia Pública de la Unión Europea v. 1.2 (EUPL-1.2)](LICENSE). La EUPL tiene la misma validez
en todas las lenguas oficiales de la UE; puedes leer el
[texto oficial en castellano](https://interoperable-europe.ec.europa.eu/collection/eupl/eupl-text-eupl-12).
