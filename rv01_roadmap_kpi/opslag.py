"""Handeling 4 · Zet de KPI's in de roadmap  →  RAILWAY (vaste code).

Nu: een JSON-bestand op het Railway-volume (ROADMAP_PAD) plus een Markdown-export per kwartaal.
Straks: Kwik. Vul daarvoor KwikOpslag in; de rest van de agent hoeft niet te veranderen.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Protocol

from .roadmap import Roadmap


class Opslag(Protocol):
    def laad(self) -> Roadmap: ...
    def bewaar(self, roadmap: Roadmap, kwartaal: str) -> str: ...


class BestandOpslag:
    def __init__(self, pad: str | Path):
        self.pad = Path(pad)

    def laad(self) -> Roadmap:
        return Roadmap.laad(self.pad)

    def bewaar(self, roadmap: Roadmap, kwartaal: str) -> str:
        roadmap.bewaar(self.pad)
        md = self.pad.with_name(f"roadmap-{kwartaal}.md")
        md.write_text(roadmap.als_markdown(kwartaal), encoding="utf-8")
        return str(self.pad)


class KwikOpslag:
    """Placeholder voor Kwik. Nodig: API-endpoint, token (KWIK_API_TOKEN) en hoe een
    kwartaal/KPI daar heet (bord, lijst, kaart of veld)."""

    def __init__(self) -> None:
        raise NotImplementedError(
            "Kwik-koppeling is nog niet gebouwd. Gebruik OPSLAG=bestand tot de Kwik-API bekend is."
        )

    def laad(self) -> Roadmap:  # pragma: no cover
        raise NotImplementedError

    def bewaar(self, roadmap: Roadmap, kwartaal: str) -> str:  # pragma: no cover
        raise NotImplementedError


def kies_opslag() -> Opslag:
    soort = os.environ.get("OPSLAG", "bestand")
    if soort == "kwik":
        return KwikOpslag()
    return BestandOpslag(os.environ.get("ROADMAP_PAD", "data/roadmap.json"))
