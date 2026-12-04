"""RV-01 stap 4 – agent die het maandrapport per funnelfase in de kwartaalroadmap zet.

Draait op de AI-server en wordt aangeroepen door n8n (zie n8n/rv01-roadmap-kpi.json).
Claude leest alleen; de enige schrijfactie is de roadmap zelf, via de tools hieronder,
en alle berekeningen gebeuren deterministisch in roadmap.py.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import anthropic
from anthropic import beta_tool

from .prompts import SYSTEM_PROMPT
from .roadmap import Roadmap, RoadmapFout, kwartaal_van_maand, valideer_maandrapport

MODEL = "claude-opus-5-5"


@dataclass
class Afronding:
    samenvatting: str = ""
    afwijkingen: list[str] = field(default_factory=list)
    niet_gemapt: list[str] = field(default_factory=list)
    vragen_voor_jaap: list[str] = field(default_factory=list)
    aangeroepen: bool = False


def _json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def maak_tools(roadmap: Roadmap, rapport: dict[str, Any], afronding: Afronding) -> list:
    """Tools als closures rond deze run: de agent ziet alleen dit rapport en deze roadmap."""

    @beta_tool
    def lees_maandrapport() -> str:
        """Lees het maandrapport per funnelfase (output van stap 3) dat in deze run verwerkt wordt."""
        return _json(rapport)

    @beta_tool
    def lees_roadmap(kwartaal: str | None = None) -> str:
        """Lees de KPI-definities en de kwartaalroadmap.

        Args:
            kwartaal: Kwartaal als JJJJ-QN (bijv. 2026-Q4). Leeg laten voor alle kwartalen.
        """
        try:
            return _json(roadmap.overzicht(kwartaal))
        except RoadmapFout as e:
            return _json({"fout": str(e)})

    @beta_tool
    def zet_kpi_in_roadmap(kpi_id: str, maand: str, waarde: float, bron_kpi: str) -> str:
        """Zet één maandwaarde uit het maandrapport bij een roadmap-KPI en herbereken de kwartaalstand.

        Geeft de herberekende kwartaalstand, realisatie en status terug. Weigert als er voor die maand
        al een andere waarde staat; meld dat dan als afwijking.

        Args:
            kpi_id: Id van de roadmap-KPI uit kpi_definities.
            maand: Maand als JJJJ-MM, gelijk aan de maand van het rapport.
            waarde: De waarde in de eenheid van de KPI-definitie.
            bron_kpi: Funnelfase en KPI-naam zoals in het maandrapport, bijv. "conversie/conversieratio".
        """
        if maand != rapport["maand"]:
            return _json({"fout": f"Deze run verwerkt alleen maand {rapport['maand']}."})
        try:
            return _json(roadmap.zet_maandwaarde(kpi_id, maand, waarde, bron=f"maandrapport:{bron_kpi}"))
        except (RoadmapFout, KeyError) as e:
            return _json({"fout": str(e)})

    @beta_tool
    def voeg_notitie_toe(kwartaal: str, tekst: str, kpi_id: str | None = None) -> str:
        """Voeg een korte notitie toe aan het kwartaal in de roadmap (bijv. waarom een KPI achterloopt).

        Args:
            kwartaal: Kwartaal als JJJJ-QN.
            tekst: De notitie, één of twee zinnen.
            kpi_id: Optioneel: de KPI waar de notitie over gaat.
        """
        try:
            return _json(roadmap.voeg_notitie_toe(kwartaal, tekst, kpi_id))
        except RoadmapFout as e:
            return _json({"fout": str(e)})

    @beta_tool
    def rond_af(
        samenvatting: str,
        afwijkingen: list[str],
        niet_gemapt: list[str],
        vragen_voor_jaap: list[str],
    ) -> str:
        """Rond de run af. Roep dit precies één keer aan, als laatste stap.

        Args:
            samenvatting: 3-6 zinnen voor Teams: stand van het kwartaal, wat op koers ligt en wat niet.
            afwijkingen: Conflicterende of ontbrekende waarden, eenheidstwijfels. Leeg als er geen zijn.
            niet_gemapt: KPI's uit het rapport zonder passende roadmap-KPI, met waarde. Leeg als er geen zijn.
            vragen_voor_jaap: Beslissingen die een mens moet nemen. Leeg als er geen zijn.
        """
        afronding.samenvatting = samenvatting
        afronding.afwijkingen = list(afwijkingen)
        afronding.niet_gemapt = list(niet_gemapt)
        afronding.vragen_voor_jaap = list(vragen_voor_jaap)
        afronding.aangeroepen = True
        return "Afgerond. Stop nu; er is geen verdere actie nodig."

    return [lees_maandrapport, lees_roadmap, zet_kpi_in_roadmap, voeg_notitie_toe, rond_af]


def koppel_op_alias(roadmap: Roadmap, rapport: dict[str, Any], afronding: Afronding) -> None:
    """Modus zonder AI: koppel alleen exacte id's/aliassen. Handig om de n8n-keten te testen."""
    index: dict[str, str] = {}
    for d in roadmap.data["kpi_definities"]:
        for sleutel in [d["id"], d["naam"], *d.get("aliassen", [])]:
            index[sleutel.strip().lower()] = d["id"]
    gezien = set()
    for fase, inhoud in rapport["funnelfases"].items():
        for naam, waarde in inhoud["kpis"].items():
            kpi_id = index.get(naam.strip().lower()) or index.get(f"{fase}/{naam}".lower())
            if kpi_id is None or not isinstance(waarde, (int, float)):
                afronding.niet_gemapt.append(f"{fase}/{naam} = {waarde}")
                continue
            try:
                roadmap.zet_maandwaarde(kpi_id, rapport["maand"], waarde, bron=f"maandrapport:{fase}/{naam}")
                gezien.add(kpi_id)
            except RoadmapFout as e:
                afronding.afwijkingen.append(str(e))
    kwartaal = kwartaal_van_maand(rapport["maand"])
    for kpi_id in roadmap.kwartaal(kwartaal, maak_aan=True)["kpis"]:
        if kpi_id not in gezien:
            afronding.afwijkingen.append(f"{kpi_id} ontbreekt in het maandrapport van {rapport['maand']}.")
    afronding.samenvatting = f"Alias-koppeling zonder AI uitgevoerd voor {rapport['maand']}."
    afronding.aangeroepen = True


def voer_uit(
    roadmap: Roadmap,
    rapport: dict[str, Any],
    *,
    gebruik_ai: bool = True,
    client: anthropic.Anthropic | None = None,
    model: str = MODEL,
) -> dict[str, Any]:
    """Verwerk één maandrapport. Geeft een JSON-serialiseerbaar resultaat voor n8n terug."""
    gestart = datetime.now(timezone.utc)
    t0 = time.monotonic()
    maand = valideer_maandrapport(rapport)
    kwartaal = kwartaal_van_maand(maand)
    afronding = Afronding()
    stop_reason = None
    gebruik = {"input_tokens": 0, "output_tokens": 0}

    if gebruik_ai:
        client = client or anthropic.Anthropic()
        runner = client.beta.messages.tool_runner(
            model=model,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            thinking={"type": "adaptive"},
            output_config={"effort": "medium"},
            # Bij een (onterechte) weigering door het veiligheidsfilter neemt de API een ander model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            tools=maak_tools(roadmap, rapport, afronding),
            max_iterations=40,
            messages=[
                {
                    "role": "user",
                    "content": (
                        f"Verwerk het maandrapport van {maand} in de roadmap van {kwartaal}. "
                        "Begin met lees_maandrapport en lees_roadmap."
                    ),
                }
            ],
        )
        for bericht in runner:
            stop_reason = bericht.stop_reason
            gebruik["input_tokens"] += bericht.usage.input_tokens
            gebruik["output_tokens"] += bericht.usage.output_tokens
    else:
        koppel_op_alias(roadmap, rapport, afronding)

    if not afronding.aangeroepen:
        afronding.afwijkingen.append(
            f"Agent stopte zonder af te ronden (stop_reason={stop_reason}). Controleer de roadmap handmatig."
        )

    handwerk = bool(afronding.afwijkingen or afronding.niet_gemapt or afronding.vragen_voor_jaap)
    return {
        "status": "fout" if not afronding.aangeroepen else ("handwerk_nodig" if handwerk else "ok"),
        "maand": maand,
        "kwartaal": kwartaal,
        "samenvatting": afronding.samenvatting,
        "afwijkingen": afronding.afwijkingen,
        "niet_gemapt": afronding.niet_gemapt,
        "vragen_voor_jaap": afronding.vragen_voor_jaap,
        "wijzigingen": roadmap.wijzigingen,
        "roadmap_markdown": roadmap.als_markdown(kwartaal) if kwartaal in roadmap.data["kwartalen"] else "",
        "ai_gebruikt": gebruik_ai,
        "model": model if gebruik_ai else None,
        "tokens": gebruik if gebruik_ai else None,
        # Voor "Doorlooptijd van de lijn gemeten vóór en na":
        "gestart": gestart.isoformat(timespec="seconds"),
        "klaar": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "doorlooptijd_s": round(time.monotonic() - t0, 1),
    }
