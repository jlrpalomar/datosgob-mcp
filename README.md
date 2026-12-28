<div align="center">

# datosgob-mcp

**Spain's open data catalogue, and the BOJA, within reach of any AI assistant.**

An **unofficial** [Model Context Protocol](https://modelcontextprotocol.io) server for Spain's
national open data catalogue, [datos.gob.es](https://datos.gob.es), and the search service of the
Official Gazette of the Regional Government of Andalusia (BOJA).

[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/MCP-server-6E56CF)](https://modelcontextprotocol.io)
![Transport](https://img.shields.io/badge/transport-stdio-0A7EA4)
[![License: EUPL 1.2](https://img.shields.io/badge/license-EUPL%201.2-blue.svg)](LICENSE)
![Read-only](https://img.shields.io/badge/tools-read--only-lightgrey.svg)

[Quick start](#quick-start) ·
[Connect a client](#connect-a-client) ·
[Available tools](#available-tools) ·
[Reference](Resources/Reference.md)

**English** · [Spanish](README.es.md)

</div>

---

Give your AI assistant direct access to the open data catalogue of the Spanish public sector.

This server lets any MCP client (Claude, Codex, Cursor, VS Code, Windsurf, Gemini CLI, opencode and
others) search the catalogue of [datos.gob.es](https://datos.gob.es), the national portal that
gathers the datasets published by ministries, regional governments, provincial councils, city
councils, universities and other bodies. Ask in natural language, for example *"What open data is
there on air quality in CSV?"*, and the assistant will find the datasets, tell you who publishes
them and when they were last updated, and give you the links to download their files.

It also includes a tool to search the **full text of the BOJA** since 1979.

| | |
| --- | --- |
| **Transport** | `stdio` |
| **Authentication** | None: the catalogue and the BOJA are public |
| **Coverage** | The datos.gob.es national catalogue (about 118,000 datasets from about 240 publishers) and the BOJA since 1979 |
| **What it returns** | Metadata and links: dataset record, publisher, themes, dates, licences and downloadable files. **It does not return figures or download the files** |
| **Language** | Tool names, descriptions and responses in Spanish |
| **Status** | Unofficial, not affiliated with datos.gob.es, Red.es or the Regional Government of Andalusia |

**Why use it**

- **Real search over the catalogue.** It searches titles, descriptions and keywords, ignoring case
  and accents, and gives the total number of results. The portal's public API can only search
  titles; this server also uses the portal's SPARQL endpoint.
- **Combinable filters.** Theme, publisher, file format and modification dates, all at once and
  sorted by date.
- **Compact responses.** JSON trimmed to what is useful, paginated and size-capped, so the
  assistant is not flooded by the portal's responses.
- **Always sourced.** Each result includes the publisher, the last modification date and the
  dataset URL on datos.gob.es, as the reuse terms require.
- **The BOJA, full text.** Search by words or by an exact phrase checked literally, with publisher
  and date filters.

## Contents

- [Quick start](#quick-start)
- [Installation](#installation)
  - [Run locally](#run-locally)
  - [Connect a client](#connect-a-client)
- [Example questions](#example-questions)
- [Available tools](#available-tools)
- [How it searches](#how-it-searches)
- [Development](#development)
- [Troubleshooting](#troubleshooting)
- [Limitations](#limitations)
- [Privacy](#privacy)
- [Data source and attribution](#data-source-and-attribution)
- [Links](#links)
- [Work in progress and disclaimer](#work-in-progress-and-disclaimer)
- [Contributing](#contributing)
- [Licensing](#licensing)

## Quick start

1. Install [`uv`](https://docs.astral.sh/uv/) and clone the repository ([details](#run-locally)).
2. Register the server in your client, for example with Claude Code:

   ```bash
   claude mcp add datosgob -- uv run --directory /path/to/datosgob-mcp datosgob-mcp
   ```

3. Ask a question: *"Search datos.gob.es for datasets about air quality with CSV files."*

## Installation

### Run locally

**Requirements:** Python 3.11 or later and [`uv`](https://docs.astral.sh/uv/). `uv` downloads the
Python version it needs if you do not have it.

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

The server starts on the `stdio` transport and waits for an MCP client. It prints nothing until a
client connects; this is expected. Press `Ctrl+C` to stop it.

To update an existing clone, run `git pull` and then `uv sync` again.

<details>
<summary>Without cloning: run it straight from GitHub with <code>uvx</code></summary>

`uvx` downloads the code, installs it in a temporary environment and starts it:

```bash
uvx --from git+https://github.com/jlrpalomar/datosgob-mcp datosgob-mcp
```

In the configuration snippets below, use `"command": "uvx"` and
`"args": ["--from", "git+https://github.com/jlrpalomar/datosgob-mcp", "datosgob-mcp"]` instead.
To move to a new version, run `uv cache clean` or add `--refresh` to the arguments.

</details>

### Connect a client

In the snippets below, replace `/path/to/datosgob-mcp` with the absolute path of your clone.

#### Command-line clients (one line)

| Client | Command |
| --- | --- |
| Claude Code | `claude mcp add datosgob -- uv run --directory /path/to/datosgob-mcp datosgob-mcp` |
| Codex (OpenAI) | `codex mcp add datosgob -- uv run --directory /path/to/datosgob-mcp datosgob-mcp` |
| VS Code | `code --add-mcp '{"name":"datosgob","command":"uv","args":["run","--directory","/path/to/datosgob-mcp","datosgob-mcp"]}'` |

In Claude Code the registration applies by default only to the project where you run it; add
`--scope user` to have it in every project.

#### Clients with a JSON file

Most clients read the same block. Paste it into your client's file and restart it:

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

| Client | Configuration file |
| --- | --- |
| Claude Desktop (macOS) | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Claude Desktop (Windows) | `%APPDATA%\Claude\claude_desktop_config.json` |
| Cursor | `~/.cursor/mcp.json` (global) or `.cursor/mcp.json` (project) |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` |
| Gemini CLI | `~/.gemini/settings.json` |
| Cline, LM Studio and others | The client's MCP settings file (same `mcpServers` block) |

Some clients use a different format:

<details>
<summary>VS Code (<code>.vscode/mcp.json</code>): <code>servers</code> key and a <code>type</code></summary>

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
<summary>Codex (<code>~/.codex/config.toml</code>): TOML instead of JSON</summary>

```toml
[mcp_servers.datosgob]
command = "uv"
args = ["run", "--directory", "/path/to/datosgob-mcp", "datosgob-mcp"]
```

</details>

<details>
<summary>opencode (<code>~/.config/opencode/opencode.jsonc</code>): <code>mcp</code> key with <code>type</code> and a command array</summary>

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

## Example questions

The catalogue's metadata is mostly in Spanish, so questions and search terms in Spanish work best.

- "¿Qué conjuntos de datos sobre calidad del aire hay en datos.gob.es con ficheros CSV?" (*What air quality datasets with CSV files are there on datos.gob.es?*)
- "¿Qué datos abiertos publica el Ayuntamiento de Málaga sobre transporte?" (*What open data on transport does Málaga City Council publish?*)
- "Dame los conjuntos de datos de medio ambiente que se han actualizado este mes." (*Give me the environment datasets updated this month.*)
- "¿Qué licencia tienen los ficheros de este conjunto de datos, y dónde los descargo en JSON?" (*What licence do this dataset's files have, and where can I download them in JSON?*)
- "Busca en el BOJA las disposiciones que mencionan la frase «olivo centenario»." (*Search the BOJA for provisions mentioning the phrase "olivo centenario".*)
- "¿Qué ha publicado en el BOJA la Consejería de Sostenibilidad sobre vías pecuarias en 2025?" (*What has the Regional Ministry of Sustainability published in the BOJA on livestock trails in 2025?*)

## Available tools

The server exposes six read-only tools. The first five work on the datos.gob.es catalogue; the
sixth, on the BOJA.

| Tool | Description |
| --- | --- |
| `buscar_datasets` | Searches datasets by words in the title, description and keywords, with optional theme, publisher, format and modification date filters. Gives the total number of results and each publisher's name. Paginated. |
| `obtener_dataset` | A dataset's record: description, publisher, themes, keywords, dates, update frequency, geographic coverage, licences and a sample of 5 of its files. |
| `listar_distribuciones` | A dataset's downloadable files (access link and, if any, direct download link), paginated and filterable by format. |
| `buscar_organismos` | Searches publishers by name or code and gives their code for the `publicador` filter, with how many datasets each one publishes. |
| `listar_tematicas` | The catalogue's 22 official themes (id and name), accepted by the `tematica` filter. |
| `buscar_boja` | Searches BOJA provisions (since 1979) by words or exact phrase, in the summary, the full text or both, with publisher and date filters. |

The parameters of each tool, the fields of its responses and real examples are in the
[reference](Resources/Reference.md#tools).

How the assistant uses the tools (usual case):

```mermaid
sequenceDiagram
    participant A as AI assistant
    participant S as datosgob-mcp server
    participant P as datos.gob.es

    Note over A,S: Optional · turn a name into a filter
    A->>S: buscar_organismos("ayuntamiento malaga")
    S->>P: list of publishers (cached 24 h)
    S-->>A: publisher code (L01290672)

    Note over A,S: Step 1 · search
    A->>S: buscar_datasets(texto, publicador, formato...)
    S->>P: SPARQL query (if it fails, data API)
    S-->>A: results (id, title, publisher, date) + total

    Note over A,S: Step 2 · the record
    A->>S: obtener_dataset(id)
    S->>P: record, licences and sample of files
    S-->>A: compact record

    Note over A,S: Step 3 · the files
    A->>S: listar_distribuciones(id, formato)
    S->>P: dataset distributions
    S-->>A: access and download links
```

The server sends the client instructions with this flow and search tips, so there is no need to
explain it to the assistant. The order is the usual one, not a requirement: any tool can be called
at any time with a valid `id`.

All six tools are annotated with `readOnlyHint`, `idempotentHint` and `openWorldHint`, and with
`destructiveHint` set to false.

## How it searches

A summary; the full details are in the [reference](Resources/Reference.md#how-buscar_datasets-searches).

- **Text.** All words must appear, in any order, in the title, description or keywords, ignoring
  case and accents. Words of 5 letters or more also match as the start of another word
  (`contamina` finds "contaminación"); shorter ones match as whole words or with their plural.
  Spanish articles and prepositions are ignored. Up to 6 words.
- **Fallback.** The full search goes through the portal's SPARQL endpoint. If it fails or takes
  longer than 15 seconds, the server searches with the data API, which only looks at titles and
  gives no total; the response says so in `nota_busqueda`.
- **Filters.** Theme, publisher, format (`csv`, `json`, `xlsx`, `excel`, `geojson`…) and
  modification dates by day in peninsular Spanish time, all combinable.
- **BOJA.** The Andalusian search service reduces words to their stem ("olivo" also finds "olivar"
  or "olivos"). With `frase_exacta`, the server checks that each candidate contains the literal
  phrase.

## Development

The server is a small package in `src/datosgob_mcp/`:

| File | Role |
| --- | --- |
| `server.py` | Entry point (`datosgob-mcp`); starts the server on `stdio`. |
| `tools.py` | The MCP server instance, the six tools, the fallback to the API when SPARQL fails, and the response size cap. |
| `client.py` | HTTP client for the portal's data API (httpx): retries only temporary errors and produces short error messages. |
| `sparql.py` | Queries to the portal's SPARQL endpoint (full text, totals, publisher names and licences). |
| `query.py` | Input validation and API query building, including the format table. |
| `normalize.py` | Normalisation of the portal's responses, which deliver the same field with different types. |
| `boja.py` | Client and queries for the BOJA search service, and local exact-phrase checking. |
| `config.py` | Endpoints, timeouts, size limits and the instructions the server sends to the client. |

Design decisions and quirks of the portal's APIs are described in the
[reference](Resources/Reference.md#design-notes).

Run the tests (with mocked APIs, no network):

```bash
uv run pytest
```

Check against the real services (about a hundred small requests to datos.gob.es and the BOJA):

```bash
DATOSGOB_LIVE=1 uv run pytest tests/test_live.py
```

The live tests use specific datasets and provisions as references: if the portal removes them,
others will have to be chosen. Tests with `sparql` in their name use the SPARQL endpoint, those
with `boja` the Andalusian search service, and the rest force the API fallback.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| The server does not show up in the client | Check that `/path/to/datosgob-mcp` is an absolute path and restart the client completely. In Claude Code, check the scope with `claude mcp list` from the project directory. |
| `datos.gob.es falló al procesar la consulta (HTTP 900)` or another portal error | The portal is down or rate-limiting for a while. Try again later. |
| Responses include `nota_busqueda` | The SPARQL endpoint did not answer and only titles were searched, with no total. Usually temporary. |
| A search finds nothing | Try fewer words, synonyms or the word stem (`contamina`). For a publisher's data, use the `publicador` filter with its code rather than its name in the text. |
| The theme filter does not work with a publisher | Some publishers classify everything under the same theme (for example, "Sector público"). Search by text. |
| Code changes have no effect | The client starts the server when the session opens: open a new one or restart the client. |

## Limitations

- The data depends on the public services of datos.gob.es and the Regional Government of
  Andalusia; availability and response times are theirs.
- Metadata and links only: the server does not download or read the files' content.
- Metadata quality is whatever each publisher declares: if a file does not declare its format, or
  declares a generic one, the format filter will not find it.
- The portal's SPARQL endpoint has no published usage limits. If it fails, the search falls back
  to the API, which only looks at titles.
- Part of the behaviour relies on API parameters that work but are not in its documentation; if the
  portal changes platform they may stop working ([details](Resources/Reference.md#design-notes)).
- The BOJA does not count or paginate beyond 10,000 results, and an exact phrase checks at most
  200 candidates.
- There is no tool for the BOE (the national gazette) or other regional gazettes.

The full list is in the [reference](Resources/Reference.md#known-limitations).

## Privacy

No authentication or personal data is required. The server only sends datos.gob.es and the BOJA
search service the queries needed to answer, with a generic client identifier
(`datosgob-mcp/<version>`) that carries no data about the machine or the user. Nothing is stored on
disk: the lists of themes and publishers are kept in memory for 24 hours.

## Data source and attribution

The metadata comes from the [datos.gob.es](https://datos.gob.es) catalogue, run by Red.es for the
Spanish Ministry for Digital Transformation and the Civil Service, and is retrieved from its
[data API](https://datos.gob.es/es/apidata) and its [SPARQL endpoint](https://datos.gob.es/es/sparql).
Reuse requires citing the source and the date of last update, without suggesting that the owner
endorses the use made of it.

BOJA provisions come from the search API of the Regional Government of Andalusia, the same one
linked from its "BOJA - Disposiciones del año…" datasets in the catalogue.

The project was inspired by the exercise "Agente conversacional con MCP Server para datos.gob.es"
(Conversational agent with an MCP server for datos.gob.es), produced under the Aporta Initiative
(Spanish Ministry for Digital Transformation and the Civil Service, through Red.es) and published
under the [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) licence. The tool concept and
the map of API routes were taken from it; the code is new.

## Links

- [Model Context Protocol](https://modelcontextprotocol.io)
- [datos.gob.es](https://datos.gob.es) · [Data API](https://datos.gob.es/es/apidata) · [SPARQL endpoint](https://datos.gob.es/es/sparql)
- [Official Gazette of the Regional Government of Andalusia (BOJA)](https://www.juntadeandalucia.es/eboja.html)
- [Tools and search reference](Resources/Reference.md)
- [Official INE MCP server](https://github.com/es-ine/mcp), for official statistics (unemployment, CPI, population…)

## Work in progress and disclaimer

### Work in progress

This project is under development. The tools and the format of their responses may change between
versions.

### Disclaimer

This project is **unofficial** and is not affiliated with datos.gob.es, Red.es, the Spanish
Ministry for Digital Transformation and the Civil Service, the Regional Government of Andalusia or
the bodies that publish the data.

The software is provided **"as is"**, without warranty of any kind, express or implied, under the
terms of the licence. Any use of it and of the data it returns is the user's responsibility; before
basing a decision on a piece of data, check it at the original source.

## Contributing

Contributions are welcome through issues and pull requests. Pull requests must include tests and,
if behaviour changes, updated documentation (this README, its Spanish version and the reference).
Tests must not depend on the network: use the mocked APIs in `tests/conftest.py`, and keep checks
against the real services in `tests/test_live.py`.

Do not use real people's names in examples, tests or documentation.

To report a security problem, see [SECURITY.md](SECURITY.md).

## Licensing

The code of this project is released under the
[European Union Public Licence v. 1.2 (EUPL-1.2)](LICENSE). The EUPL is equally valid in all
official EU languages; see the
[official texts](https://interoperable-europe.ec.europa.eu/collection/eupl/eupl-text-eupl-12).
