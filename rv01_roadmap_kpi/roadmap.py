"""Deterministische roadmaplogica voor RV-01 stap 4: "Zet KPI's in roadmap".

Alle rekenwerk (kwartaalstand, status, voortgang) gebeurt hier in code, niet in
het model. De agent beslist alleen WELKE maandwaarde bij WELKE roadmap-KPI hoort
en schrijft de toelichting; de cijfers zelf komen altijd uit deze module.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAAND_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
KWARTAAL_RE = re.compile(r"^(\d{4})-Q([1-4])$")

AGGREGATIES = {"som", "gemiddelde", "laatste"}
RICHTINGEN = {"hoger_is_beter", "lager_is_beter"}


class RoadmapFout(ValueError):
    """Fout die de agent als tool-resultaat terugkrijgt (geen crash)."""


def kwartaal_van_maand(maand: str) -> str:
    m = MAAND_RE.match(maand)
    if not m:
        raise RoadmapFout(f"Ongeldige maand '{maand}', verwacht JJJJ-MM.")
    jaar, mnd = int(m.group(1)), int(m.group(2))
    return f"{jaar}-Q{(mnd - 1) // 3 + 1}"


def maanden_van_kwartaal(kwartaal: str) -> list[str]:
    m = KWARTAAL_RE.match(kwartaal)
    if not m:
        raise RoadmapFout(f"Ongeldig kwartaal '{kwartaal}', verwacht JJJJ-QN.")
    jaar, q = int(m.group(1)), int(m.group(2))
    return [f"{jaar}-{mnd:02d}" for mnd in range(3 * q - 2, 3 * q + 1)]


def vorig_jaar(kwartaal: str) -> str:
    """Hetzelfde kwartaal een jaar eerder: 2027-Q1 -> 2026-Q1."""
    maanden_van_kwartaal(kwartaal)
    jaar, q = kwartaal.split("-")
    return f"{int(jaar) - 1}-{q}"


@dataclass
class Drempels:
    """Wanneer is een KPI op koers / vraagt hij aandacht / loopt hij achter."""

    op_koers: float = 1.00  # >= 100% van (pro-rata) doel
    aandacht: float = 0.90  # >= 90% van (pro-rata) doel, anders 'achter'


@dataclass
class Roadmap:
    data: dict[str, Any]
    pad: Path | None = None
    drempels: Drempels = field(default_factory=Drempels)
    wijzigingen: list[dict[str, Any]] = field(default_factory=list)

    # ------------------------------------------------------------------ io
    @classmethod
    def laad(cls, pad: str | Path) -> "Roadmap":
        pad = Path(pad)
        with pad.open(encoding="utf-8") as f:
            data = json.load(f)
        rm = cls(data=data, pad=pad)
        rm.valideer()
        return rm

    def bewaar(self, pad: str | Path | None = None) -> Path:
        doel = Path(pad) if pad else self.pad
        if doel is None:
            raise RoadmapFout("Geen pad om de roadmap te bewaren.")
        self.data["laatst_bijgewerkt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        doel.parent.mkdir(parents=True, exist_ok=True)
        # Atomair schrijven: nooit een half bestand als n8n of de server halverwege stopt.
        fd, tmp = tempfile.mkstemp(dir=doel.parent, prefix=".roadmap-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, doel)
        return doel

    def valideer(self) -> None:
        defs = self.data.get("kpi_definities")
        if not isinstance(defs, list) or not defs:
            raise RoadmapFout("Roadmap mist 'kpi_definities'.")
        ids = set()
        for d in defs:
            for veld in ("id", "naam", "funnelfase", "aggregatie", "richting"):
                if veld not in d:
                    raise RoadmapFout(f"KPI-definitie mist '{veld}': {d}")
            if d["aggregatie"] not in AGGREGATIES:
                raise RoadmapFout(f"KPI {d['id']}: aggregatie moet een van {sorted(AGGREGATIES)} zijn.")
            if d["richting"] not in RICHTINGEN:
                raise RoadmapFout(f"KPI {d['id']}: richting moet een van {sorted(RICHTINGEN)} zijn.")
            if d["id"] in ids:
                raise RoadmapFout(f"Dubbele KPI-id {d['id']}.")
            ids.add(d["id"])
        self.data.setdefault("kwartalen", {})
        for kw in self.data["kwartalen"]:
            maanden_van_kwartaal(kw)

    # -------------------------------------------------------------- lezen
    @property
    def definities(self) -> dict[str, dict[str, Any]]:
        return {d["id"]: d for d in self.data["kpi_definities"]}

    def kwartaal(self, kwartaal: str, maak_aan: bool = False) -> dict[str, Any]:
        maanden_van_kwartaal(kwartaal)
        kws = self.data["kwartalen"]
        if kwartaal not in kws:
            if not maak_aan:
                raise RoadmapFout(
                    f"Kwartaal {kwartaal} staat niet in de roadmap. Bekende kwartalen: {sorted(kws)}."
                )
            kws[kwartaal] = {"kpis": {}, "initiatieven": [], "notities": []}
        kw = kws[kwartaal]
        kw.setdefault("kpis", {})
        kw.setdefault("notities", [])
        return kw

    def overzicht(self, kwartaal: str | None = None) -> dict[str, Any]:
        kwartalen = [kwartaal] if kwartaal else sorted(self.data["kwartalen"])
        for k in kwartalen:
            self.herbereken_kwartaal(k)
        return {
            "kpi_definities": self.data["kpi_definities"],
            "kwartalen": {k: self.kwartaal(k) for k in kwartalen},
        }

    # ------------------------------------------------------------- rekenen
    def herbereken_kwartaal(self, kwartaal: str) -> None:
        for kpi_id in self.kwartaal(kwartaal)["kpis"]:
            if kpi_id in self.definities:
                self.bereken(kwartaal, kpi_id)

    def bereken(self, kwartaal: str, kpi_id: str) -> dict[str, Any]:
        """Herbereken de kwartaalstand van één KPI uit de maandwaarden."""
        d = self.definities[kpi_id]
        entry = self.kwartaal(kwartaal)["kpis"][kpi_id]
        maanden = {m: v for m, v in sorted(entry.get("maanden", {}).items()) if v is not None}
        doel = entry.get("doel")

        if not maanden:
            stand = None
        elif d["aggregatie"] == "som":
            stand = sum(maanden.values())
        elif d["aggregatie"] == "gemiddelde":
            stand = sum(maanden.values()) / len(maanden)
        else:  # laatste
            stand = maanden[max(maanden)]

        # Bij 'som' vergelijken we met een pro-rata doel (2 van 3 maanden binnen = 2/3 van het doel).
        vergelijk_doel = doel
        if doel is not None and d["aggregatie"] == "som" and maanden:
            vergelijk_doel = doel * len(maanden) / 3

        realisatie = None
        status = "geen_data" if stand is None else "geen_doel"
        if stand is not None and vergelijk_doel not in (None, 0):
            if d["richting"] == "hoger_is_beter":
                realisatie = stand / vergelijk_doel
            else:
                realisatie = vergelijk_doel / stand if stand else float("inf")
            if realisatie >= self.drempels.op_koers:
                status = "op_koers"
            elif realisatie >= self.drempels.aandacht:
                status = "aandacht"
            else:
                status = "achter"

        entry["kwartaalstand"] = None if stand is None else round(stand, 4)
        entry["realisatie_pct"] = None if realisatie is None else round(realisatie * 100, 1)
        entry["status"] = status
        entry["maanden_binnen"] = len(maanden)
        return {"kpi_id": kpi_id, "kwartaal": kwartaal, **entry}

    # ------------------------------------------------------------ schrijven
    def zet_maandwaarde(
        self, kpi_id: str, maand: str, waarde: float, bron: str, overschrijf: bool = False
    ) -> dict[str, Any]:
        if kpi_id not in self.definities:
            raise RoadmapFout(
                f"Onbekende KPI '{kpi_id}'. Gebruik een id uit kpi_definities: {sorted(self.definities)}."
            )
        if not isinstance(waarde, (int, float)) or isinstance(waarde, bool):
            raise RoadmapFout(f"Waarde voor {kpi_id} moet een getal zijn, kreeg {waarde!r}.")
        kwartaal = kwartaal_van_maand(maand)
        kw = self.kwartaal(kwartaal, maak_aan=True)
        entry = kw["kpis"].setdefault(kpi_id, {"doel": None, "maanden": {}})
        entry.setdefault("maanden", {})
        oud = entry["maanden"].get(maand)
        if oud is not None and oud != waarde and not overschrijf:
            raise RoadmapFout(
                f"{kpi_id} heeft voor {maand} al waarde {oud}. Nieuwe waarde {waarde} niet gezet; "
                "dit is een afwijking die een mens moet beoordelen (meld het in rond_af)."
            )
        entry["maanden"][maand] = waarde
        entry.setdefault("bronnen", {})[maand] = bron
        resultaat = self.bereken(kwartaal, kpi_id)
        self.wijzigingen.append(
            {"kpi_id": kpi_id, "maand": maand, "oud": oud, "nieuw": waarde, "status": resultaat["status"]}
        )
        return resultaat

    def voeg_notitie_toe(
        self, kwartaal: str, tekst: str, kpi_id: str | None = None, maand: str | None = None
    ) -> dict[str, Any]:
        if kpi_id is not None and kpi_id not in self.definities:
            raise RoadmapFout(f"Onbekende KPI '{kpi_id}'.")
        kw = self.kwartaal(kwartaal, maak_aan=True)
        notitie = {
            "kpi_id": kpi_id,
            "maand": maand,
            "tekst": tekst.strip(),
            "door": "agent-rv01",
            "op": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        kw["notities"].append(notitie)
        return notitie

    def wis_agentnotities(self, kwartaal: str, maand: str) -> None:
        """Bij een herhaalde run voor dezelfde maand vervangen we de eigen notities, niet stapelen."""
        kw = self.kwartaal(kwartaal, maak_aan=True)
        kw["notities"] = [
            n for n in kw["notities"] if not (n.get("door") == "agent-rv01" and n.get("maand") == maand)
        ]

    def zorg_voor_definitie(self, definitie: dict[str, Any]) -> bool:
        """Voeg een KPI-definitie toe als die nog niet bestaat (geen doel: dat zet Jaap). True = toegevoegd."""
        if definitie["id"] in self.definities:
            return False
        self.data["kpi_definities"].append(definitie)
        self.valideer()
        return True

    # -------------------------------------------------------------- export
    def als_markdown(self, kwartaal: str) -> str:
        self.herbereken_kwartaal(kwartaal)
        kw = self.kwartaal(kwartaal)
        defs = self.definities
        icoon = {"op_koers": "🟢", "aandacht": "🟠", "achter": "🔴", "geen_doel": "⚪", "geen_data": "⚪"}
        regels = [
            f"## Roadmap {kwartaal} – KPI's per funnelfase",
            "",
            "| Webshop | Funnelfase | KPI | Doel | Stand | Realisatie | Status | Maanden |",
            "|---|---|---|---|---|---|---|---|",
        ]
        volgorde = {d["id"]: i for i, d in enumerate(self.data["kpi_definities"])}
        for kpi_id in sorted(kw["kpis"], key=lambda k: volgorde.get(k, 999)):
            e = kw["kpis"][kpi_id]
            d = defs.get(kpi_id, {"naam": kpi_id, "funnelfase": "?", "eenheid": ""})
            eenheid = d.get("eenheid", "")
            fmt = lambda v: "–" if v is None else _nl(v) + (f" {eenheid}" if eenheid else "")
            real = "–" if e.get("realisatie_pct") is None else f"{_nl(e['realisatie_pct'])}%"
            regels.append(
                f"| {d.get('webshop', '')} | {d['funnelfase']} | {d['naam']} | {fmt(e.get('doel'))} | {fmt(e.get('kwartaalstand'))} "
                f"| {real} | {icoon.get(e.get('status'), '')} {e.get('status', '')} | {e.get('maanden_binnen', 0)}/3 |"
            )
        if kw.get("initiatieven"):
            regels += ["", "### Initiatieven"]
            for ini in kw["initiatieven"]:
                kpis = ", ".join(ini.get("kpis", []))
                regels.append(f"- **{ini.get('naam')}** ({ini.get('eigenaar', '?')}) → {kpis}")
        if kw.get("notities"):
            regels += ["", "### Notities"]
            for n in kw["notities"][-10:]:
                pre = (f"{n['maand']} " if n.get("maand") else "") + (f"[{n['kpi_id']}] " if n.get("kpi_id") else "")
                regels.append(f"- {pre}{n['tekst']}")
        return "\n".join(regels) + "\n"


def _nl(v: float) -> str:
    """Nederlandse notatie: 1.350.000 en 2,31."""
    tekst = f"{v:,.2f}".rstrip("0").rstrip(".")
    return tekst.replace(",", "_").replace(".", ",").replace("_", ".")


def valideer_maandrapport(rapport: dict[str, Any]) -> str:
    """Controleer de vorm van het maandrapport (output van stap 3, Steyn). Geeft de maand terug."""
    maand = rapport.get("maand")
    if not isinstance(maand, str) or not MAAND_RE.match(maand):
        raise RoadmapFout("Maandrapport mist een geldig veld 'maand' (JJJJ-MM).")
    fases = rapport.get("funnelfases")
    if not isinstance(fases, dict) or not fases:
        raise RoadmapFout("Maandrapport mist 'funnelfases'.")
    for naam, fase in fases.items():
        if not isinstance(fase, dict) or not isinstance(fase.get("kpis"), dict):
            raise RoadmapFout(f"Funnelfase '{naam}' mist een 'kpis'-object.")
    return maand
