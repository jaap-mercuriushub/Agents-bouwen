"""Handeling 1 · Haal de maandcijfers per funnelfase op  →  RAILWAY (vaste code, geen AI).

Leest via de AdPage MCP-server (alleen lezen) per webshop:
  - funnel (unieke sessies per stap)      → awareness + consideratie + conversieratio
  - omzet en transacties (EUR, ECB-koers) → conversie
  - Search Console klikken (optioneel)    → organisch bereik

Google Ads zit er bewust niet in: dat beheert een externe partij, het team stuurt er niet op.

Wat niet op te halen is, wordt een bronopmerking; er wordt nooit een waarde verzonnen.
"""

from __future__ import annotations

import asyncio
import calendar
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Protocol

from .roadmap import maanden_van_kwartaal

# Omzetdoel per kwartaal = omzet van hetzelfde kwartaal vorig jaar + 30% (besluit Jaap, dec 2026).
DOELGROEI = 1.30
# Alleen als AdPage vorig jaar op (bijna) elke dag van het kwartaal omzet mat; anders is de basis te laag.
MIN_DEKKING = 0.9

# Welke KPI's deze bron levert, per funnelfase. Deze sleutels zijn het tweede deel van de
# roadmap-KPI-id: "<webshop>.<kpi>", bijv. "evolar.omzet".
KPI_SJABLONEN: list[dict[str, Any]] = [
    {"kpi": "sessies", "naam": "Sessies", "funnelfase": "awareness", "eenheid": "", "aggregatie": "som", "richting": "hoger_is_beter"},
    {"kpi": "organische_klikken", "naam": "Organische klikken (Search Console)", "funnelfase": "awareness", "eenheid": "", "aggregatie": "som", "richting": "hoger_is_beter"},
    {"kpi": "productweergave_ratio", "naam": "Sessies met productweergave", "funnelfase": "consideratie", "eenheid": "%", "aggregatie": "gemiddelde", "richting": "hoger_is_beter"},
    {"kpi": "add_to_cart_ratio", "naam": "Sessies met add-to-cart", "funnelfase": "consideratie", "eenheid": "%", "aggregatie": "gemiddelde", "richting": "hoger_is_beter"},
    {"kpi": "conversieratio", "naam": "Conversieratio", "funnelfase": "conversie", "eenheid": "%", "aggregatie": "gemiddelde", "richting": "hoger_is_beter"},
    {"kpi": "transacties", "naam": "Transacties", "funnelfase": "conversie", "eenheid": "", "aggregatie": "som", "richting": "hoger_is_beter"},
    {"kpi": "omzet", "naam": "Omzet", "funnelfase": "conversie", "eenheid": "EUR", "aggregatie": "som", "richting": "hoger_is_beter"},
    {"kpi": "mailomzet", "naam": "Mailomzet (Mailcampaigns)", "funnelfase": "retentie", "eenheid": "EUR", "aggregatie": "som", "richting": "hoger_is_beter"},
    {"kpi": "gem_orderwaarde", "naam": "Gemiddelde orderwaarde", "funnelfase": "conversie", "eenheid": "EUR", "aggregatie": "gemiddelde", "richting": "hoger_is_beter"},
]


def maandperiode(maand: str) -> tuple[str, str]:
    jaar, mnd = (int(x) for x in maand.split("-"))
    return f"{maand}-01", f"{maand}-{calendar.monthrange(jaar, mnd)[1]:02d}"


@dataclass
class Maandcijfers:
    maand: str
    waarden: dict[str, float] = field(default_factory=dict)      # "<shop>.<kpi>" -> waarde
    opmerkingen: list[str] = field(default_factory=list)         # wat ontbrak of afweek, per bron


class ToolAanroeper(Protocol):
    async def __call__(self, naam: str, argumenten: dict[str, Any]) -> dict[str, Any]: ...


def _r(x: float, n: int = 2) -> float:
    return round(x, n)


async def haal_shop_op(roep: ToolAanroeper, shop: dict[str, Any], maand: str, uit: Maandcijfers) -> None:
    sid, cid = shop["id"], shop["container_id"]
    start, eind = maandperiode(maand)
    bereik = {"container_id": cid, "start_date": start, "end_date": eind}

    # Funnel: unieke sessies per stap.
    try:
        f = await roep("get_funnel", dict(bereik))
        stappen = {s["label"]: s["value"] for s in f.get("steps", [])}
        pv = stappen.get("Page View")
        if pv:
            uit.waarden[f"{sid}.sessies"] = pv
            for label, kpi in (("View Item", "productweergave_ratio"), ("Add to Cart", "add_to_cart_ratio"), ("Purchase", "conversieratio")):
                if stappen.get(label) is not None:
                    uit.waarden[f"{sid}.{kpi}"] = _r(stappen[label] / pv * 100)
        else:
            uit.opmerkingen.append(f"{shop['naam']}: funnel gaf geen sessies voor {maand}.")
    except Exception as e:  # noqa: BLE001 - elke bronfout wordt een opmerking, de run gaat door
        uit.opmerkingen.append(f"{shop['naam']}: funnel niet opgehaald ({e}).")

    # Omzet en transacties.
    try:
        r = await roep("get_revenue", dict(bereik))
        rijen = r.get("rows", [])
        if rijen:
            omzet = sum(x.get("revenue", 0) for x in rijen)
            trans = sum(x.get("transactions", 0) for x in rijen)
            uit.waarden[f"{sid}.omzet"] = _r(omzet)
            uit.waarden[f"{sid}.transacties"] = trans
            if trans:
                uit.waarden[f"{sid}.gem_orderwaarde"] = _r(omzet / trans)
        else:
            uit.opmerkingen.append(f"{shop['naam']}: geen omzetregels voor {maand}.")
        for w in (r.get("fx") or {}).get("warnings", []) or []:
            uit.opmerkingen.append(f"{shop['naam']} omzet: {w}")
    except Exception as e:  # noqa: BLE001
        uit.opmerkingen.append(f"{shop['naam']}: omzet niet opgehaald ({e}).")

    # Search Console (optioneel: niet elke container heeft het gekoppeld).
    try:
        s = await roep("query_search_console", {**bereik, "dimensions": ["date"], "row_limit": 1000})
        if s.get("type") == "connect-integration":
            uit.opmerkingen.append(f"{shop['naam']}: Search Console niet gekoppeld in AdPage, organische klikken ontbreken.")
        else:
            rijen = s.get("rows") or s.get("data") or []
            if rijen:
                uit.waarden[f"{sid}.organische_klikken"] = sum(x.get("clicks", 0) for x in rijen)
            else:
                uit.opmerkingen.append(f"{shop['naam']}: Search Console gaf geen klikken voor {maand}.")
    except Exception as e:  # noqa: BLE001
        uit.opmerkingen.append(f"{shop['naam']}: Search Console niet opgehaald ({e}).")


async def haal_maand_op(roep: ToolAanroeper, webshops: list[dict[str, Any]], maand: str) -> Maandcijfers:
    uit = Maandcijfers(maand=maand)
    for shop in webshops:
        if shop.get("actief", True):
            await haal_shop_op(roep, shop, maand, uit)
    return uit


async def haal_omzet_kwartaal(roep: ToolAanroeper, shop: dict[str, Any], kwartaal: str) -> tuple[float | None, list[str]]:
    """Omzet (EUR) van één webshop over een heel kwartaal, met dezelfde bron als de maandcijfers.

    Geeft None als AdPage niet op genoeg dagen omzet heeft (tracking nog niet gestart): dan is er
    geen eerlijke basis voor een doel en zet de agent er geen.
    """
    opmerkingen: list[str] = []
    totaal, dagen, aantal_dagen = 0.0, set(), 0
    for maand in maanden_van_kwartaal(kwartaal):
        start, eind = maandperiode(maand)
        aantal_dagen += int(eind[-2:])
        r = await roep("get_revenue", {"container_id": shop["container_id"], "start_date": start, "end_date": eind})
        for x in r.get("rows") or []:
            if x.get("revenue"):
                totaal += x["revenue"]
                dagen.add(x.get("date"))
        waarschuwingen = list((r.get("fx") or {}).get("warnings") or [])
        if not waarschuwingen and "⚠" in str(r.get("subtitle", "")):
            waarschuwingen = [str(r["subtitle"])]
        opmerkingen += [f"{shop['naam']} omzet {maand}: {w}" for w in waarschuwingen]
    if len(dagen) < MIN_DEKKING * aantal_dagen:
        opmerkingen.append(
            f"{shop['naam']}: AdPage heeft voor {kwartaal} maar op {len(dagen)} van {aantal_dagen} dagen omzet, "
            "dus geen automatisch omzetdoel. Vul het doel in Kwik in."
        )
        return None, opmerkingen
    return _r(totaal), opmerkingen


async def haal_omzet_basis(roep: ToolAanroeper, webshops: list[dict[str, Any]], kwartaal: str) -> tuple[dict[str, float], list[str]]:
    basis: dict[str, float] = {}
    opmerkingen: list[str] = []
    for shop in webshops:
        try:
            waarde, opm = await haal_omzet_kwartaal(roep, shop, kwartaal)
        except Exception as e:  # noqa: BLE001 - zonder basis gewoon geen automatisch doel
            waarde, opm = None, [f"{shop['naam']}: omzet {kwartaal} niet opgehaald ({e}), geen automatisch omzetdoel."]
        opmerkingen += opm
        if waarde:
            basis[shop["id"]] = waarde
    return basis, opmerkingen


# --------------------------------------------------------------------------- AdPage MCP
def _lees_resultaat(resultaat: Any) -> dict[str, Any]:
    if getattr(resultaat, "is_error", False):
        tekst = " ".join(getattr(c, "text", "") for c in resultaat.content)
        raise RuntimeError(tekst or "AdPage gaf een fout terug")
    # AdPage geeft JSON als tekst terug; sommige servers (ook) als structured content.
    kandidaten: list[Any] = ["".join(getattr(c, "text", "") for c in resultaat.content)]
    sc = getattr(resultaat, "structured_content", None)
    if sc is not None:
        kandidaten.append(sc.get("result", sc) if isinstance(sc, dict) and len(sc) == 1 else sc)
    for k in kandidaten:
        if isinstance(k, str):
            try:
                k = json.loads(k)
            except json.JSONDecodeError:
                # Soms zet AdPage de query ervoor ("Query Results … Results: 1" en dan de JSON)
                staart = k[k.rfind("\n{") + 1:] if "\n{" in k else ""
                try:
                    k = json.loads(staart) if staart else None
                except json.JSONDecodeError:
                    continue
                if k is None:
                    continue
        if isinstance(k, dict):
            return k
        if isinstance(k, list):
            return {"data": k}
    raise RuntimeError(f"Onleesbaar antwoord van AdPage: {kandidaten[0][:200]!r}")


ADPAGE_MCP_URL = "https://mcp.adpage.io/mcp"


async def _via_adpage(toegangstoken: str, werk: Callable[[ToolAanroeper], Awaitable[Any]], url: str | None = None) -> Any:
    """Verbind met de AdPage MCP-server met een OAuth-toegangstoken (via Kwik) en voer het werk uit."""
    return await _via_mcp(url or os.environ.get("ADPAGE_MCP_URL") or ADPAGE_MCP_URL, toegangstoken, werk)


async def _via_mcp(url: str, toegangstoken: str, werk: Callable[[ToolAanroeper], Awaitable[Any]]) -> Any:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client

    # <, >, spaties en aanhalingstekens horen nooit in de URL (komen mee bij het plakken in Railway)
    url = "".join(c for c in url if c not in "<> '\"\n\r\t")
    url = url.split("?")[0]  # een oud ?token=… doet niets meer: AdPage werkt alleen met OAuth
    async with create_mcp_http_client(headers={"Authorization": f"Bearer {toegangstoken}"}) as http:
        async with streamable_http_client(url, http_client=http) as (lees, schrijf):
            async with ClientSession(lees, schrijf) as sessie:
                await sessie.initialize()

                async def roep(naam: str, argumenten: dict[str, Any]) -> dict[str, Any]:
                    return _lees_resultaat(await sessie.call_tool(naam, argumenten, read_timeout_seconds=120))

                return await werk(roep)


async def haal_maand_op_via_adpage(
    webshops: list[dict[str, Any]], maand: str, toegangstoken: str, url: str | None = None
) -> Maandcijfers:
    return await _via_adpage(toegangstoken, lambda roep: haal_maand_op(roep, webshops, maand), url)


def _kern(e: BaseException) -> BaseException:
    while isinstance(e, BaseExceptionGroup) and len(e.exceptions) == 1:
        e = e.exceptions[0]
    return e


def _draai(werk: Callable[[ToolAanroeper], Awaitable[Any]]) -> Any:
    from .opslag import KwikOpslag

    # AdPage kent alleen inloggen via de browser. Een beheerder koppelt AdPage één keer in Kwik
    # (Roadmap → Koppel AdPage); Kwik bewaart de toegang en geeft hier een vers toegangstoken.
    toegangstoken = KwikOpslag().adpage_toegangstoken()
    try:
        return asyncio.run(_via_adpage(toegangstoken, werk))
    except BaseExceptionGroup as groep:
        kern = _kern(groep)
        if "auth" in str(kern).lower():
            raise RuntimeError(
                f"AdPage weigert de verbinding ({kern}). Koppel AdPage opnieuw in Kwik: Roadmap → Koppel AdPage."
            ) from groep
        raise RuntimeError(f"AdPage niet bereikbaar: {kern}") from groep


def haal_op(webshops: list[dict[str, Any]], maand: str) -> Maandcijfers:
    return _draai(lambda roep: haal_maand_op(roep, webshops, maand))


def haal_basis_op(webshops: list[dict[str, Any]], kwartaal: str) -> tuple[dict[str, float], list[str]]:
    """Omzet per webshop over een heel kwartaal (voor het automatische omzetdoel)."""
    return _draai(lambda roep: haal_omzet_basis(roep, webshops, kwartaal))


# --------------------------------------------------------------------------- Mailcampaigns
def mail_headers(webshops: list[dict[str, Any]], env: dict[str, str] | None = None) -> list[dict[str, str]]:
    """Inlogheaders per Mailcampaigns-account uit de omgeving (Railway-variabelen).

    MAILCAMPAIGNS_<ID> = een beperkte MCP-sleutel (mc2.…, verloopt na 90 dagen) of de Bearer-waarde mc1.…, of
    MAILCAMPAIGNS_<ID>_KEY + MAILCAMPAIGNS_<ID>_TOKEN = de API key en API token van het account.
    """
    env = os.environ if env is None else env
    uit: list[dict[str, str]] = []
    for shop in webshops:
        if not shop.get("actief", True) or not shop.get("mailcampaigns"):
            continue
        naam = "MAILCAMPAIGNS_" + re.sub(r"[^A-Z0-9]", "_", shop["id"].upper())
        bearer = (env.get(naam) or "").strip()
        sleutel, token = (env.get(naam + "_KEY") or "").strip(), (env.get(naam + "_TOKEN") or "").strip()
        if bearer:
            uit.append({"Authorization": "Bearer " + bearer.removeprefix("Bearer ").strip()})
        elif sleutel and token:
            uit.append({"x-api-key": sleutel, "x-api-token": token})
    return uit


def _mailsessies(webshops: list[dict[str, Any]], werk: Callable[[list[ToolAanroeper]], Awaitable[Any]]) -> Any:
    """Open een MCP-sessie per Mailcampaigns-account en voer het werk uit.

    Sleutels uit Railway (mail_headers) en, als die er zijn, koppelingen die in Kwik zijn gemaakt.
    Een account dat dubbel binnenkomt telt maar één keer (zie mail._per_shop).
    """
    from contextlib import AsyncExitStack

    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client

    from .mail import MC_MCP_URL

    class Sessie(ClientSession):
        # Het outputSchema van Mailcampaigns is zelf ongeldig (lege prefixItems), waardoor de
        # standaardcontrole van de MCP-bibliotheek elke aanroep afkeurt. We lezen de velden zelf
        # (mail.mailomzet) en controleren daar wat we gebruiken.
        async def validate_tool_result(self, name: str, result: Any) -> None:
            return None

    headers = mail_headers(webshops)
    fouten: list[str] = []
    if os.environ.get("OPSLAG") == "kwik":
        try:
            from .opslag import KwikOpslag

            koppelingen = KwikOpslag().mailcampaigns_tokens()
            headers += [{"Authorization": f"Bearer {k['access_token']}"} for k in koppelingen if k.get("access_token")]
            fouten += [f"Mailcampaigns-koppeling {k.get('id')}: {k['fout']}." for k in koppelingen if k.get("fout")]
        except Exception:  # noqa: BLE001 - de koppeling via Kwik is optioneel
            pass

    async def run() -> Any:
        async with AsyncExitStack() as stapel:
            sessies: list[ToolAanroeper] = []
            for h in headers:
                http = await stapel.enter_async_context(create_mcp_http_client(headers=h))
                lees, schrijf = await stapel.enter_async_context(streamable_http_client(MC_MCP_URL, http_client=http))
                sessie = await stapel.enter_async_context(Sessie(lees, schrijf))
                await sessie.initialize()

                async def roep(naam: str, argumenten: dict[str, Any], _s=sessie) -> dict[str, Any]:
                    return _lees_resultaat(await _s.call_tool(naam, argumenten, read_timeout_seconds=120))

                sessies.append(roep)
            return await werk(sessies)

    try:
        return asyncio.run(run()), fouten
    except BaseExceptionGroup as groep:
        raise RuntimeError(f"Mailcampaigns niet bereikbaar: {_kern(groep)}") from groep


def haal_mail_op(webshops: list[dict[str, Any]], maand: str) -> Maandcijfers:
    from .mail import haal_mailmaand

    uit = Maandcijfers(maand=maand)
    _, fouten = _mailsessies(webshops, lambda sessies: haal_mailmaand(sessies, webshops, maand, uit))
    uit.opmerkingen += fouten
    return uit


def haal_mailbasis_op(webshops: list[dict[str, Any]], kwartaal: str) -> tuple[dict[str, float], list[str]]:
    from .mail import haal_mailbasis

    (basis, opmerkingen), fouten = _mailsessies(webshops, lambda sessies: haal_mailbasis(sessies, webshops, kwartaal))
    return basis, opmerkingen + fouten


def haal_alles(webshops: list[dict[str, Any]], maand: str) -> Maandcijfers:
    """AdPage (funnel, omzet, Search Console) plus Mailcampaigns (mailomzet)."""
    uit = haal_op(webshops, maand)
    try:
        mail = haal_mail_op(webshops, maand)
        uit.waarden.update(mail.waarden)
        uit.opmerkingen += mail.opmerkingen
    except Exception as e:  # noqa: BLE001 - zonder mailomzet gaan de andere cijfers gewoon door
        uit.opmerkingen.append(f"Mailomzet niet opgehaald: {type(e).__name__}: {e}"[:500])
    return uit
