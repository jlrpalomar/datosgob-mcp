"""Punto de entrada: arranca el servidor MCP por stdio.

En un servidor stdio la salida estándar es el canal del protocolo, así que todo el
registro va a la salida de error.
"""

from __future__ import annotations

import logging
import sys

from .tools import mcp

__all__ = ["mcp", "main"]


def main() -> None:
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.WARNING,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
