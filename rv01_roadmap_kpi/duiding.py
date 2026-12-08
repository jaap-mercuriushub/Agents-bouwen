"""Handeling 3 · Duid de kwartaalstand en schrijf de toelichting  →  CLAUDE.

Claude krijgt de door code berekende kwartaalstand (handeling 2) en de bronopmerkingen
(handeling 1) en schrijft:
  - een korte samenvatting per kwartaal,
  - per KPI die 'achter' of 'aandacht' scoort een toelichting,
  - vragen die Jaap moet beslissen.
Claude rekent niets en verandert geen cijfers; die komen uit roadmap.py.
"""

from __future__ import annotations

import json
import os
from typing import Any

import anthropic
from pydantic import BaseModel, Field

MODEL = "claude-opus-5-5"

SYSTEEM = """\
Je bent de roadmapagent van het marketingteam (RV-01 Revenue · Performance, stap "Roadmap met \
KPI's per kwartaal", eigenaar Jaap). Je krijgt de kwartaalstand van de KPI's per webshop en \
funnelfase, al berekend door code, plus opmerkingen over ontbrekende of onvolledige bronnen.

Schrijf in het Nederlands, zakelijk en kort:
- samenvatting: 3 tot 6 zinnen over het kwartaal: wat op koers ligt, wat achterloopt, per webshop \
waar dat verschil maakt.
- toelichtingen: één per KPI met status 'achter' of 'aandacht': stand t.o.v. doel en welke \
funnelfase of welk initiatief uit de roadmap erbij hoort. Noem alleen oorzaken die uit de cijfers \
blijken (bijv. hogere kosten bij gelijke conversiewaarde); geen speculatie.
- vragen_voor_jaap: alleen beslissingen die een mens moet nemen, zoals een KPI zonder doel, een \
ontbrekende bron die gekoppeld moet worden, of een doel dat niet meer haalbaar lijkt.

Neem cijfers letterlijk over uit de invoer en noem bij elk cijfer de maand of het kwartaal. \
Reken niets na en rond niets af op een andere manier dan in de invoer staat."""


class Toelichting(BaseModel):
    kpi_id: str = Field(description="Roadmap-KPI-id, bijv. 'evolar.omzet'.")
    tekst: str = Field(description="Eén of twee zinnen.")


class Duiding(BaseModel):
    samenvatting: str
    toelichtingen: list[Toelichting]
    vragen_voor_jaap: list[str]


def maak_client() -> anthropic.Anthropic:
    """Anthropic-client met de sleutel uit ANTHROPIC_API_KEY, opgeschoond van plakresten (<>, spaties, quotes)."""
    # Ook spaties en regeleinden midden in de sleutel weg (komen mee bij het plakken)
    sleutel = "".join(os.environ.get("ANTHROPIC_API_KEY", "").split()).strip("'\"<>")
    if not sleutel:
        raise RuntimeError("ANTHROPIC_API_KEY ontbreekt. Maak een API-sleutel aan op console.anthropic.com → API Keys.")
    # Het begin van de sleutel controleren we niet: Anthropic beoordeelt zelf of hij geldig is.
    return anthropic.Anthropic(api_key=sleutel)


def duid(
    kwartaal: str,
    maand: str,
    overzicht: dict[str, Any],
    opmerkingen: list[str],
    client: anthropic.Anthropic | None = None,
    model: str = MODEL,
) -> tuple[Duiding, dict[str, int]]:
    client = client or maak_client()
    invoer = {
        "kwartaal": kwartaal,
        "verwerkte_maand": maand,
        "kpi_definities": overzicht["kpi_definities"],
        "kwartaalstand": overzicht["kwartalen"][kwartaal],
        "bronopmerkingen": opmerkingen,
    }
    try:
        antwoord = _vraag_claude(client, model, invoer)
    except anthropic.AuthenticationError as e:
        k = str(client.api_key or "")
        raise RuntimeError(
            f"Anthropic weigert de sleutel in ANTHROPIC_API_KEY ({k[:11]}…{k[-4:]}, {len(k)} tekens). "
            "Vergelijk begin, eind en lengte met de sleutel uit de Console, of maak een nieuwe aan."
        ) from e
    if antwoord.stop_reason == "refusal" or antwoord.parsed_output is None:
        raise RuntimeError(f"Claude gaf geen bruikbare duiding (stop_reason={antwoord.stop_reason}).")
    gebruik = {"input_tokens": antwoord.usage.input_tokens, "output_tokens": antwoord.usage.output_tokens}
    return antwoord.parsed_output, gebruik


def _vraag_claude(client: anthropic.Anthropic, model: str, invoer: dict[str, Any]):
    return client.beta.messages.parse(
        model=model,
        max_tokens=16000,
        system=SYSTEEM,
        thinking={"type": "adaptive"},
        output_config={"effort": "medium"},
        # Weigert het veiligheidsfilter onterecht, dan maakt de API het af op een ander model.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_format=Duiding,
        messages=[{"role": "user", "content": json.dumps(invoer, ensure_ascii=False)}],
    )
