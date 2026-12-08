"""RV-01 · stap 4 · Roadmap met KPI's per kwartaal (eigenaar Jaap).

De agent voert vier handelingen uit. Per handeling is gekozen wat het beste past:

| # | Handeling                                   | Waar     | Waarom                                         |
|---|---------------------------------------------|----------|------------------------------------------------|
| 1 | Haal maandcijfers per funnelfase op         | Railway  | Vaste API-aanroepen, moet elke maand gelijk zijn |
| 2 | Bereken kwartaalstand, realisatie en status | Railway  | Rekenwerk: code, nooit het model                |
| 3 | Duid de stand en schrijf toelichting/vragen | Claude   | Taal en oordeel                                  |
| 4 | Zet de KPI's in de roadmap in Kwik          | Railway  | Vaste schrijfactie                              |

Railway start dit maandelijks als cronjob (railway.json). Niets wordt geschreven in Magento,
AdPage of andere bronnen; de enige schrijfactie is de roadmap.
"""

from __future__ import annotations

import time
from datetime import date, datetime, timezone
from typing import Any, Callable

from .bronnen import DOELGROEI, KPI_SJABLONEN, Maandcijfers
from .opslag import Opslag
from .roadmap import RoadmapFout, kwartaal_van_maand, maanden_van_kwartaal, vorig_jaar

Haler = Callable[[list[dict[str, Any]], str], Maandcijfers]
BasisHaler = Callable[[list[dict[str, Any]], str], tuple[dict[str, float], list[str]]]
Duider = Callable[..., tuple[Any, dict[str, int]]]


def vorige_maand(vandaag: date | None = None) -> str:
    vandaag = vandaag or date.today()
    jaar, mnd = (vandaag.year, vandaag.month - 1) if vandaag.month > 1 else (vandaag.year - 1, 12)
    return f"{jaar}-{mnd:02d}"


def definities_voor(webshops: list[dict[str, Any]]) -> list[dict[str, Any]]:
    uit = []
    for shop in webshops:
        if not shop.get("actief", True):
            continue
        for s in KPI_SJABLONEN:
            d = {k: v for k, v in s.items() if k != "kpi"}
            d.update(id=f"{shop['id']}.{s['kpi']}", naam=f"{s['naam']}", webshop=shop["naam"])
            uit.append(d)
    return uit


def _groeidoelen(
    kpi: str, webshops: list[dict[str, Any]], kwartaal: str, kw: dict[str, Any], haal_basis: BasisHaler
) -> tuple[dict[str, float], list[str]]:
    zonder = [s for s in webshops if s.get("actief", True) and f"{s['id']}.{kpi}" in kw["kpis"]
              and kw["kpis"][f"{s['id']}.{kpi}"].get("doel") is None]
    if not zonder:
        return {}, []
    basiskwartaal = vorig_jaar(kwartaal)
    try:
        basis, opmerkingen = haal_basis(zonder, basiskwartaal)
    except Exception as e:  # noqa: BLE001 - zonder basis geen automatisch doel; de run gaat door
        return {}, [f"{kpi} {basiskwartaal} niet opgehaald, dus geen automatische {kpi}doelen: {type(e).__name__}: {e}"[:500]]
    doelen: dict[str, float] = {}
    for shop in zonder:
        waarde = basis.get(shop["id"])
        if not waarde or waarde <= 0:
            continue
        doel = float(round(waarde * DOELGROEI))
        kw["kpis"][f"{shop['id']}.{kpi}"]["doel"] = doel
        doelen[f"{shop['id']}.{kpi}"] = doel
        opmerkingen.append(
            f"{shop['naam']}: {kpi}doel {kwartaal} automatisch gezet op € {doel:,.0f} "
            f"({kpi} {basiskwartaal} € {waarde:,.0f} + {round((DOELGROEI - 1) * 100)}%).".replace(",", ".")
        )
    return doelen, opmerkingen


def voer_uit(
    opslag: Opslag,
    webshops: list[dict[str, Any]],
    maand: str,
    haal: Haler,
    duider: Duider | None,
    bewaar: bool = True,
    basishalers: dict[str, BasisHaler] | None = None,
) -> dict[str, Any]:
    gestart = datetime.now(timezone.utc)
    t0 = time.monotonic()
    kwartaal = kwartaal_van_maand(maand)
    stappen: dict[str, float] = {}

    roadmap = opslag.laad()
    actieve_defs = definities_voor(webshops)
    actieve_ids = {d["id"] for d in actieve_defs}
    nieuwe_kpis = [d["id"] for d in actieve_defs if roadmap.zorg_voor_definitie(d)]
    kw = roadmap.kwartaal(kwartaal, maak_aan=True)
    # KPI's die niet meer in de sjablonen staan (bijv. Google Ads) of van een inactieve webshop zijn
    # verdwijnen uit het lopende kwartaal
    for kpi_id in [k for k in kw["kpis"] if k not in actieve_ids]:
        del kw["kpis"][kpi_id]
    for kpi_id in sorted(actieve_ids):
        kw["kpis"].setdefault(kpi_id, {"doel": None, "maanden": {}})

    # 0 · Railway: leeg omzet- of mailomzetdoel = hetzelfde kwartaal vorig jaar + 30%.
    # Een doel dat het team heeft ingevuld wordt nooit overschreven.
    t = time.monotonic()
    nieuwe_doelen: dict[str, float] = {}
    doelopmerkingen: list[str] = []
    for kpi, haal_basis in (basishalers or {}).items():
        d, o = _groeidoelen(kpi, webshops, kwartaal, kw, haal_basis)
        nieuwe_doelen.update(d)
        doelopmerkingen += o
    stappen["0_doelen_s"] = round(time.monotonic() - t, 1)

    # 1 · Railway: cijfers ophalen
    t = time.monotonic()
    cijfers = haal(webshops, maand)
    stappen["1_ophalen_s"] = round(time.monotonic() - t, 1)

    # 2 · Railway: in de roadmap zetten en doorrekenen
    t = time.monotonic()
    opmerkingen = list(cijfers.opmerkingen) + doelopmerkingen
    for kpi_id, waarde in sorted(cijfers.waarden.items()):
        try:
            roadmap.zet_maandwaarde(kpi_id, maand, waarde, bron="adpage", overschrijf=True)
        except RoadmapFout as e:
            opmerkingen.append(str(e))
    roadmap.herbereken_kwartaal(kwartaal)
    zonder_doel = sorted(k for k, e in kw["kpis"].items() if k in actieve_ids and e.get("doel") is None)
    stappen["2_rekenen_s"] = round(time.monotonic() - t, 1)

    # 3 · Claude: duiden
    duiding: dict[str, Any] = {"samenvatting": "", "toelichtingen": [], "vragen_voor_jaap": []}
    tokens = None
    t = time.monotonic()
    resultaat = None
    if duider is not None:
        try:
            resultaat, tokens = duider(kwartaal, maand, roadmap.overzicht(kwartaal), opmerkingen)
        except Exception as e:  # noqa: BLE001 - zonder duiding komen de cijfers toch in de roadmap
            opmerkingen.append(f"Duiding door Claude mislukt, cijfers wel opgeslagen: {type(e).__name__}: {e}"[:500])
    if resultaat is not None:
        duiding = resultaat.model_dump()
        roadmap.wis_agentnotities(kwartaal, maand)
        for tl in resultaat.toelichtingen:
            try:
                roadmap.voeg_notitie_toe(kwartaal, tl.tekst, tl.kpi_id, maand=maand)
            except RoadmapFout:
                roadmap.voeg_notitie_toe(kwartaal, f"{tl.kpi_id}: {tl.tekst}", None, maand=maand)
    stappen["3_duiden_s"] = round(time.monotonic() - t, 1)

    # 4 · Railway: opslaan (Kwik of bestand)
    t = time.monotonic()
    locatie = (
        opslag.bewaar(roadmap, kwartaal, duiding=duiding if resultaat is not None else None,
                      bronopmerkingen=opmerkingen, doelen=nieuwe_doelen)
        if bewaar
        else None
    )
    stappen["4_opslaan_s"] = round(time.monotonic() - t, 1)

    handwerk = bool(opmerkingen or zonder_doel or duiding["vragen_voor_jaap"])
    return {
        "status": "handwerk_nodig" if handwerk else "ok",
        "maand": maand,
        "kwartaal": kwartaal,
        "maanden_in_kwartaal": maanden_van_kwartaal(kwartaal),
        "aantal_waarden": len(cijfers.waarden),
        "bronopmerkingen": opmerkingen,
        "kpis_zonder_doel": zonder_doel,
        "nieuwe_kpi_definities": nieuwe_kpis,
        "nieuwe_doelen": nieuwe_doelen,
        **duiding,
        "wijzigingen": roadmap.wijzigingen,
        "roadmap_markdown": roadmap.als_markdown(kwartaal),
        "roadmap_locatie": locatie,
        "ai_gebruikt": resultaat is not None,
        "tokens": tokens,
        # "Doorlooptijd van de lijn gemeten vóór en na":
        "gestart": gestart.isoformat(timespec="seconds"),
        "klaar": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "doorlooptijd_s": round(time.monotonic() - t0, 1),
        "doorlooptijd_per_handeling_s": stappen,
    }
