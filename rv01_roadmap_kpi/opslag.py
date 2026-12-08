"""Handeling 4 · Zet de KPI's in de roadmap  →  RAILWAY (vaste code).

- OPSLAG=kwik: de roadmap staat in Kwik (scherm Roadmap). De agent leest en schrijft via de edge
  function kwik-roadmap met het token uit Kwik (KWIK_ROADMAP_TOKEN). Doelen vult het team in Kwik
  in; de agent schrijft ze nooit.
- OPSLAG=bestand: een JSON-bestand op het Railway-volume (ROADMAP_PAD) plus Markdown per kwartaal.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Protocol

from .roadmap import Roadmap, RoadmapFout, maanden_van_kwartaal

KWIK_ROADMAP_URL = "https://kbqlwnlktakrqutqcpfm.supabase.co/functions/v1/kwik-roadmap"


class Opslag(Protocol):
    def laad(self) -> Roadmap: ...
    def bewaar(
        self,
        roadmap: Roadmap,
        kwartaal: str,
        duiding: dict[str, Any] | None = None,
        bronopmerkingen: list[str] | None = None,
        doelen: dict[str, float] | None = None,
    ) -> str: ...


class BestandOpslag:
    def __init__(self, pad: str | Path):
        self.pad = Path(pad)

    def laad(self) -> Roadmap:
        return Roadmap.laad(self.pad)

    def bewaar(self, roadmap: Roadmap, kwartaal: str, duiding=None, bronopmerkingen=None, doelen=None) -> str:
        roadmap.bewaar(self.pad)  # automatische doelen staan al in de roadmap zelf
        md = self.pad.with_name(f"roadmap-{kwartaal}.md")
        md.write_text(roadmap.als_markdown(kwartaal), encoding="utf-8")
        return str(self.pad)


Http = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]


def _http(methode: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=methode)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class KwikOpslag:
    """Roadmap in Kwik via de edge function kwik-roadmap (GET = lezen, POST = één kwartaal schrijven)."""

    def __init__(self, url: str | None = None, token: str | None = None, http: Http = _http) -> None:
        self.url = url or os.environ.get("KWIK_ROADMAP_URL") or KWIK_ROADMAP_URL
        # Spaties, aanhalingstekens of <> die bij het plakken in Railway meekomen, weghalen
        self.token = (token or os.environ.get("KWIK_ROADMAP_TOKEN", "")).strip().strip("'\"<> ")
        if len(self.token) < 32:
            raise RoadmapFout("KWIK_ROADMAP_TOKEN ontbreekt (staat in Kwik: tabel kwik_private, key roadmap_token).")
        self.http = http

    def _vraag(self, methode: str, body: dict[str, Any] | None = None, query: str = "") -> dict[str, Any]:
        headers = {"x-kwik-token": self.token, "Accept": "application/json"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        status, inhoud = self.http(methode, self.url + query, headers, data)
        try:
            antwoord = json.loads(inhoud or b"{}")
        except json.JSONDecodeError:
            antwoord = {"error": inhoud[:200].decode("utf-8", "replace")}
        if status >= 300:
            raise RoadmapFout(f"Kwik gaf {status} op {methode}: {antwoord.get('error', antwoord)}")
        return antwoord

    def adpage_toegangstoken(self) -> str:
        """Een geldig AdPage-toegangstoken; Kwik ververst het zo nodig met de bewaarde koppeling."""
        return self._vraag("GET", query="/adpage/token")["access_token"]

    def mailcampaigns_tokens(self) -> list[dict[str, Any]]:
        """Toegangstokens van alle in Kwik gekoppelde Mailcampaigns-accounts (zo nodig ververst)."""
        return list(self._vraag("GET", query="/mailcampaigns/tokens").get("koppelingen") or [])

    def laad(self) -> Roadmap:
        antwoord = self._vraag("GET")
        defs: dict[str, dict[str, Any]] = {}
        kwartalen: dict[str, dict[str, Any]] = {}
        for r in sorted(antwoord.get("kpis") or [], key=lambda r: (r["kwartaal"], r.get("positie") or 0)):
            defs.setdefault(r["kpi_id"], {
                "id": r["kpi_id"], "naam": r["naam"], "funnelfase": r.get("funnelfase", ""),
                "eenheid": r.get("eenheid", ""), "aggregatie": r["aggregatie"], "richting": r["richting"],
                "webshop": r.get("webshop", ""),
            })
            kw = kwartalen.setdefault(r["kwartaal"], {"kpis": {}, "initiatieven": [], "notities": []})
            kw["kpis"][r["kpi_id"]] = {
                "doel": None if r.get("doel") is None else float(r["doel"]),
                "maanden": dict(r.get("maanden") or {}),
            }
        for q in antwoord.get("kwartalen") or []:
            kw = kwartalen.setdefault(q["kwartaal"], {"kpis": {}, "initiatieven": [], "notities": []})
            # Alle notities in Kwik komen van de agent; zo vervangt een herhaalde run ze netjes
            kw["notities"] = [{**n, "door": "agent-rv01"} for n in q.get("notities") or []]
        rm = Roadmap(data={"kpi_definities": list(defs.values()), "kwartalen": kwartalen})
        if defs:
            rm.valideer()
        return rm

    def bewaar(self, roadmap: Roadmap, kwartaal: str, duiding=None, bronopmerkingen=None, doelen=None) -> str:
        roadmap.herbereken_kwartaal(kwartaal)
        kw = roadmap.kwartaal(kwartaal)
        volgorde = {d["id"]: i for i, d in enumerate(roadmap.data["kpi_definities"])}
        kpis = []
        for kpi_id, e in kw["kpis"].items():
            d = roadmap.definities.get(kpi_id)
            if d is None:
                continue
            kpis.append({
                "kpi_id": kpi_id, "webshop": d.get("webshop", ""), "funnelfase": d["funnelfase"],
                "naam": d["naam"], "eenheid": d.get("eenheid", ""), "aggregatie": d["aggregatie"],
                "richting": d["richting"], "positie": volgorde[kpi_id],
                "maanden": {m: v for m, v in (e.get("maanden") or {}).items() if v is not None},
                "kwartaalstand": e.get("kwartaalstand"), "realisatie_pct": _eindig(e.get("realisatie_pct")),
                "status": e.get("status"),
            })
        met_data = [m for e in kw["kpis"].values() for m, v in (e.get("maanden") or {}).items() if v is not None]
        body: dict[str, Any] = {
            "kwartaal": kwartaal,
            "kpis": kpis,
            "laatste_maand": max(met_data) if met_data else None,
            "notities": [{"kpi_id": n.get("kpi_id"), "maand": n.get("maand"), "tekst": n["tekst"]}
                         for n in kw.get("notities", [])],
        }
        if doelen:  # Kwik zet ze alleen bij KPI's waar nog geen doel staat
            body["doelen"] = {k: float(v) for k, v in doelen.items()}
        if bronopmerkingen is not None:
            body["bronopmerkingen"] = list(bronopmerkingen)
        if duiding is not None:  # zonder Claude blijft de vorige duiding in Kwik staan
            body["samenvatting"] = duiding.get("samenvatting", "")
            body["vragen"] = list(duiding.get("vragen_voor_jaap", []))
        maanden_van_kwartaal(kwartaal)
        antwoord = self._vraag("POST", body)
        return f"kwik:{kwartaal} ({antwoord.get('kpis', len(kpis))} KPI's)"


def _eindig(x: Any) -> Any:
    return None if isinstance(x, float) and x in (float("inf"), float("-inf")) else x


def kies_opslag() -> Opslag:
    soort = os.environ.get("OPSLAG", "bestand")
    if soort == "kwik":
        return KwikOpslag()
    return BestandOpslag(os.environ.get("ROADMAP_PAD", "data/roadmap.json"))
