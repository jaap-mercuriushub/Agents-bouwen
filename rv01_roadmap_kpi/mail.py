"""Mailomzet uit Mailcampaigns  →  RAILWAY (vaste code, geen AI).

Mailcampaigns telt per winkel de omzet van bestellingen die aan een mailing worden toegeschreven
(laatste open binnen het attributievenster, incl. btw). Eén Mailcampaigns-account hoort bij één
webshop (config/webshops.json → "mailcampaigns": {"account_id": …}). Per account staat de API-sleutel
in Railway (zie bronnen.mail_headers). Het rapport splitst de omzet zelf al per winkel (store_id).

Bij drukte (bijv. rond Black Friday) geeft Mailcampaigns voor een winkel soms geen bedrag terug in
plaats van een te laag bedrag. Dan vragen we die periode in kleinere stukken op, tot op de dag. Wat
dan nog ontbreekt wordt een bronopmerking; er wordt nooit een bedrag verzonnen.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .bronnen import Maandcijfers, ToolAanroeper, maandperiode
from .roadmap import maanden_van_kwartaal

MC_MCP_URL = "https://api.mailcampaigns.nl/api/v2.0/mcp"
RAPPORT = "mailcampaigns_get_commerce_report"
# Meer dan dit deel van de dagen zonder bedrag: geen automatisch doel (de basis zou te laag zijn).
MAX_GATEN = 0.10

Gat = tuple[int, str]  # (store_id, dag)


async def mailomzet(roep: ToolAanroeper, van: date, tot: date) -> tuple[int | None, dict[int, float], list[Gat]]:
    """Mailomzet per winkel (store_id) over van..tot (inclusief), met de dagen die ontbraken."""
    r = await roep(RAPPORT, {"from": van.isoformat(), "to": tot.isoformat()})
    r = r.get("result", r)
    account = r.get("account_id")
    bedragen: dict[int, float] = {}
    open_: list[int] = []
    for w in (r.get("commerce") or {}).get("revenue_by_webshop") or []:
        sid = w.get("store_id")
        if w.get("available") and w.get("revenue_decimal") is not None:
            bedragen[sid] = float(w["revenue_decimal"])
        else:
            open_.append(sid)
    gaten: list[Gat] = []
    if open_ and van == tot:
        gaten = [(sid, van.isoformat()) for sid in open_]
    elif open_:
        midden = van + (tot - van) // 2
        for a, b in ((van, midden), (midden + timedelta(days=1), tot)):
            _, deel, g = await mailomzet(roep, a, b)
            for sid in open_:
                if sid in deel:
                    bedragen[sid] = bedragen.get(sid, 0.0) + deel[sid]
            gaten += [x for x in g if x[0] in open_]
    return account, bedragen, gaten


def _heeft_sleutel(shop: dict[str, Any]) -> bool:
    from .bronnen import mail_headers

    return bool(mail_headers([shop]))


def _shop_van(webshops: list[dict[str, Any]], account: int | None) -> dict[str, Any] | None:
    return next((s for s in webshops if (s.get("mailcampaigns") or {}).get("account_id") == account), None)


async def _per_shop(
    sessies: list[ToolAanroeper], webshops: list[dict[str, Any]], maand: str
) -> tuple[dict[str, float], dict[str, list[Gat]], list[str]]:
    van, tot = (date.fromisoformat(d) for d in maandperiode(maand))
    waarden: dict[str, float] = {}
    gaten: dict[str, list[Gat]] = {}
    opmerkingen: list[str] = []
    for roep in sessies:
        try:
            account, bedragen, open_ = await mailomzet(roep, van, tot)
        except Exception as e:  # noqa: BLE001 - één account dat faalt stopt de rest niet
            opmerkingen.append(f"Mailcampaigns: mailomzet {maand} niet opgehaald ({e}).")
            continue
        shop = _shop_van(webshops, account)
        if shop is not None and shop["id"] in waarden:
            continue  # zelfde account via twee sleutels: één keer tellen
        if shop is None:
            opmerkingen.append(
                f"Mailcampaigns-account {account} hoort bij geen webshop. "
                "Zet het account_id in config/webshops.json bij de juiste webshop."
            )
            continue
        zonder = set((shop.get("mailcampaigns") or {}).get("zonder_stores") or [])
        waarden[shop["id"]] = round(sum(v for s, v in bedragen.items() if s not in zonder), 2)
        gaten[shop["id"]] = [g for g in open_ if g[0] not in zonder]
    for shop in webshops:
        if not shop.get("actief", True) or shop["id"] in waarden:
            continue
        if shop.get("mailcampaigns") and _heeft_sleutel(shop):
            opmerkingen.append(
                f"{shop['naam']}: MAILCAMPAIGNS_{shop['id'].upper()} staat in Railway, maar de mailomzet van "
                f"account {shop['mailcampaigns'].get('account_id')} kwam niet binnen (zie de melding hierboven, "
                "of de sleutel hoort bij een ander bedrijf of is verlopen)."
            )
        elif shop.get("mailcampaigns"):
            opmerkingen.append(
                f"{shop['naam']}: geen werkende sleutel voor Mailcampaigns-account {shop['mailcampaigns'].get('account_id')}, "
                f"mailomzet ontbreekt. Zet MAILCAMPAIGNS_{shop['id'].upper()} in Railway."
            )
        else:
            opmerkingen.append(f"{shop['naam']}: geen Mailcampaigns-account bekend (config/webshops.json), mailomzet ontbreekt.")
    return waarden, gaten, opmerkingen


async def haal_mailmaand(sessies: list[ToolAanroeper], webshops: list[dict[str, Any]], maand: str, uit: Maandcijfers) -> None:
    """Zet <shop>.mailomzet in uit.waarden voor elke gekoppelde Mailcampaigns-sessie."""
    waarden, gaten, opmerkingen = await _per_shop(sessies, webshops, maand)
    for sid, v in waarden.items():
        uit.waarden[f"{sid}.mailomzet"] = v
    uit.opmerkingen += opmerkingen
    for shop in webshops:
        g = gaten.get(shop["id"])
        if g:
            dagen = sorted({d for _, d in g})
            uit.opmerkingen.append(
                f"{shop['naam']} mailomzet {maand}: Mailcampaigns gaf voor {len(g)} winkel-dag(en) geen bedrag "
                f"({', '.join(dagen[:5])}{'…' if len(dagen) > 5 else ''}); de waarde is daardoor iets te laag."
            )


async def haal_mailbasis(sessies: list[ToolAanroeper], webshops: list[dict[str, Any]], kwartaal: str) -> tuple[dict[str, float], list[str]]:
    """Mailomzet per webshop over een heel kwartaal, voor het automatische mailomzetdoel."""
    totaal: dict[str, float] = {}
    gatdagen: dict[str, set[str]] = {}
    opmerkingen: list[str] = []
    for maand in maanden_van_kwartaal(kwartaal):
        waarden, gaten, opm = await _per_shop(sessies, webshops, maand)
        opmerkingen += [o for o in opm if o not in opmerkingen]
        for sid, v in waarden.items():
            totaal[sid] = totaal.get(sid, 0.0) + v
            gatdagen.setdefault(sid, set()).update(d for _, d in gaten.get(sid, []))
    dagen_in_kwartaal = sum(int(maandperiode(m)[1][-2:]) for m in maanden_van_kwartaal(kwartaal))
    basis: dict[str, float] = {}
    for shop in webshops:
        sid = shop["id"]
        if sid not in totaal:
            continue
        n = len(gatdagen.get(sid, set()))
        if n > MAX_GATEN * dagen_in_kwartaal:
            opmerkingen.append(f"{shop['naam']}: mailomzet {kwartaal} mist {n} dagen, dus geen automatisch mailomzetdoel.")
            continue
        if n:
            opmerkingen.append(f"{shop['naam']}: mailomzet {kwartaal} mist {n} dag(en) bij een of meer winkels; het mailomzetdoel ligt daardoor iets te laag.")
        basis[sid] = round(totaal[sid], 2)
    return basis, opmerkingen
