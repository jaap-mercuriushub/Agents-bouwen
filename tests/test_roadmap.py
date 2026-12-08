import asyncio
import json
import shutil
from pathlib import Path

import pytest

from rv01_roadmap_kpi.agent import definities_voor, voer_uit, vorige_maand
from rv01_roadmap_kpi.bronnen import Maandcijfers, haal_maand_op, maandperiode
from rv01_roadmap_kpi.duiding import Duiding, Toelichting
from rv01_roadmap_kpi.opslag import BestandOpslag
from rv01_roadmap_kpi.roadmap import Roadmap, RoadmapFout, kwartaal_van_maand, maanden_van_kwartaal

ROOT = Path(__file__).resolve().parent.parent
WEBSHOPS = json.loads((ROOT / "config" / "webshops.json").read_text("utf-8"))["webshops"]
GLG = next(s for s in WEBSHOPS if s["id"] == "gloeilampgoedkoop")

# Antwoorden zoals AdPage ze geeft (ingekort uit een echte aanroep, november 2026).
FUNNEL = {"type": "funnel", "steps": [
    {"label": "Page View", "value": 711331}, {"label": "View Item", "value": 364703},
    {"label": "Add to Cart", "value": 52637}, {"label": "Begin Checkout", "value": 45951},
    {"label": "Purchase", "value": 17612}]}
OMZET = {"type": "line", "rows": [
    {"date": "2026-11-01", "revenue": 19878.42, "transactions": 641},
    {"date": "2026-11-02", "revenue": 38943.94, "transactions": 1088}]}
GSC_NIET_GEKOPPELD = {"type": "connect-integration", "title": "Google Search Console niet gekoppeld"}


def nep_adpage(antwoorden):
    aanroepen = []

    async def roep(naam, argumenten):
        aanroepen.append((naam, argumenten))
        a = antwoorden[naam]
        if isinstance(a, Exception):
            raise a
        return a

    roep.aanroepen = aanroepen
    return roep


@pytest.fixture
def opslag(tmp_path):
    pad = tmp_path / "roadmap.json"
    shutil.copy(ROOT / "data" / "roadmap.voorbeeld.json", pad)
    return BestandOpslag(pad)


def test_perioden():
    assert kwartaal_van_maand("2026-11") == "2026-Q4"
    assert maanden_van_kwartaal("2026-Q2") == ["2026-04", "2026-05", "2026-06"]
    assert maandperiode("2026-02") == ("2026-02-01", "2026-02-28")
    assert vorige_maand(__import__("datetime").date(2027, 1, 4)) == "2026-12"
    with pytest.raises(RoadmapFout):
        kwartaal_van_maand("2026-13")


def test_ophalen_uit_adpage_antwoorden():
    roep = nep_adpage({"get_funnel": FUNNEL, "get_revenue": OMZET,
                       "query_search_console": GSC_NIET_GEKOPPELD})
    uit = asyncio.run(haal_maand_op(roep, [GLG], "2026-11"))
    w = uit.waarden
    assert w["gloeilampgoedkoop.sessies"] == 711331
    assert w["gloeilampgoedkoop.conversieratio"] == round(17612 / 711331 * 100, 2)
    assert w["gloeilampgoedkoop.omzet"] == round(19878.42 + 38943.94, 2)
    assert w["gloeilampgoedkoop.transacties"] == 641 + 1088
    assert not any(k.endswith((".ads_kosten", ".roas")) for k in w)  # Google Ads doet een externe partij
    assert "gloeilampgoedkoop.organische_klikken" not in w
    assert any("Search Console niet gekoppeld" in o for o in uit.opmerkingen)
    # alleen lezen, met de juiste maandgrenzen
    assert {n for n, _ in roep.aanroepen} == {"get_funnel", "get_revenue", "query_search_console"}
    assert roep.aanroepen[0][1]["end_date"] == "2026-11-30"


def test_bronfout_stopt_de_run_niet():
    roep = nep_adpage({"get_funnel": RuntimeError("timeout"), "get_revenue": OMZET,
                       "query_search_console": {"rows": []}})
    uit = asyncio.run(haal_maand_op(roep, [GLG], "2026-11"))
    assert "gloeilampgoedkoop.omzet" in uit.waarden
    assert any("funnel niet opgehaald" in o for o in uit.opmerkingen)


def test_rekenen_som_pro_rata_en_lager_is_beter():
    rm = Roadmap.laad(ROOT / "data" / "roadmap.voorbeeld.json")
    rm.kwartaal("2026-Q4")["kpis"]["evolar.omzet"]["doel"] = 300000
    r = rm.zet_maandwaarde("evolar.omzet", "2026-10", 95000, bron="t")
    assert r["realisatie_pct"] == 95.0 and r["status"] == "aandacht"  # 95.000 van pro rata 100.000
    rm.zorg_voor_definitie({"id": "evolar.retouren", "naam": "Retouren", "funnelfase": "conversie",
                            "aggregatie": "som", "richting": "lager_is_beter"})
    rm.kwartaal("2026-Q4")["kpis"]["evolar.retouren"] = {"doel": 10000, "maanden": {}}
    r = rm.zet_maandwaarde("evolar.retouren", "2026-10", 4000, bron="t")
    assert r["status"] == "achter"  # 4.000 tegen pro rata 3.333: te hoog bij lager_is_beter


def test_bestaande_waarde_alleen_met_overschrijf(opslag):
    rm = opslag.laad()
    rm.zet_maandwaarde("evolar.omzet", "2026-11", 1, bron="t")
    with pytest.raises(RoadmapFout):
        rm.zet_maandwaarde("evolar.omzet", "2026-11", 2, bron="t")
    assert rm.zet_maandwaarde("evolar.omzet", "2026-11", 2, bron="t", overschrijf=True)["kwartaalstand"] == 2


def _haal(webshops, maand):
    return Maandcijfers(maand=maand, waarden={"evolar.omzet": 120000.0, "evolar.conversieratio": 5.2},
                        opmerkingen=["Evolar: Search Console niet gekoppeld in AdPage, organische klikken ontbreken."])


def test_volledige_run_zonder_ai(opslag):
    res = voer_uit(opslag, WEBSHOPS, "2026-11", haal=_haal, duider=None)
    assert res["status"] == "handwerk_nodig"  # geen doelen + bronopmerking
    assert res["aantal_waarden"] == 2
    assert "evolar.omzet" in res["kpis_zonder_doel"]
    opgeslagen = json.loads(opslag.pad.read_text("utf-8"))
    assert opgeslagen["kwartalen"]["2026-Q4"]["kpis"]["evolar.omzet"]["maanden"]["2026-11"] == 120000.0
    assert (opslag.pad.parent / "roadmap-2026-Q4.md").exists()
    assert set(res["doorlooptijd_per_handeling_s"]) == {"0_doelen_s", "1_ophalen_s", "2_rekenen_s", "3_duiden_s", "4_opslaan_s"}


def test_run_met_duiding_vervangt_eigen_notities_bij_herhaling(opslag):
    aanroepen = []

    def duider(kwartaal, maand, overzicht, opmerkingen):
        aanroepen.append(overzicht)
        return Duiding(samenvatting="Q4 loopt.", toelichtingen=[Toelichting(kpi_id="evolar.conversieratio", tekst="Conversie 5,2% in 2026-11.")],
                       vragen_voor_jaap=["Doelen invullen?"]), {"input_tokens": 1, "output_tokens": 1}

    voer_uit(opslag, WEBSHOPS, "2026-11", haal=_haal, duider=duider)
    res = voer_uit(opslag, WEBSHOPS, "2026-11", haal=_haal, duider=duider)
    notities = json.loads(opslag.pad.read_text("utf-8"))["kwartalen"]["2026-Q4"]["notities"]
    assert len(notities) == 1 and notities[0]["kpi_id"] == "evolar.conversieratio"
    assert res["vragen_voor_jaap"] == ["Doelen invullen?"]
    assert aanroepen[0]["kwartalen"]["2026-Q4"]["kpis"]["evolar.omzet"]["kwartaalstand"] == 120000.0


def test_nieuwe_webshop_krijgt_automatisch_definities(opslag):
    shops = WEBSHOPS + [{"id": "nieuw", "naam": "Nieuw", "container_id": "x", "actief": True}]
    res = voer_uit(opslag, shops, "2026-11", haal=_haal, duider=None, bewaar=False)
    assert "nieuw.omzet" in res["nieuwe_kpi_definities"]
    assert len(definities_voor(shops)) == 45


def test_omzet_kwartaal_alleen_bij_volledige_historie():
    from rv01_roadmap_kpi.bronnen import haal_omzet_basis

    def dagen(maand, n, bedrag=100.0):
        return {"rows": [{"date": f"{maand}-{d:02d}", "revenue": bedrag} for d in range(1, n + 1)]}

    async def volledig(naam, arg):
        m = arg["start_date"][:7]
        return dagen(m, int(arg["end_date"][-2:]))

    async def half(naam, arg):
        m = arg["start_date"][:7]
        return dagen(m, 10) if m != "2026-04" else {"rows": []}

    basis, opm = asyncio.run(haal_omzet_basis(volledig, [GLG], "2025-Q4"))
    assert basis == {GLG["id"]: 9200.0} and opm == []
    basis, opm = asyncio.run(haal_omzet_basis(half, [GLG], "2026-Q2"))
    assert basis == {} and "geen automatisch omzetdoel" in opm[0]


def test_google_ads_kpis_verdwijnen_uit_lopend_kwartaal(opslag):
    rm = opslag.laad()
    rm.zorg_voor_definitie({"id": "evolar.roas", "naam": "ROAS", "funnelfase": "conversie",
                            "aggregatie": "gemiddelde", "richting": "hoger_is_beter"})
    rm.kwartaal("2026-Q4", maak_aan=True)["kpis"]["evolar.roas"] = {"doel": None, "maanden": {"2026-10": 5.0}}
    rm.bewaar()
    res = voer_uit(opslag, WEBSHOPS, "2026-11", haal=_haal, duider=None)
    assert "evolar.roas" not in opslag.laad().kwartaal("2026-Q4")["kpis"]


def test_mailomzet_splitst_drukke_periodes_en_meldt_wat_ontbreekt():
    from datetime import date

    from rv01_roadmap_kpi.bronnen import Maandcijfers
    from rv01_roadmap_kpi.mail import haal_mailbasis, haal_mailmaand

    # Winkel 1 geeft over meer dan 2 dagen geen bedrag (te druk); 2025-11-24 lukt nooit. Winkel 9 hoort er niet bij.
    async def roep(naam, arg):
        assert naam == "mailcampaigns_get_commerce_report"
        van, tot = date.fromisoformat(arg["from"]), date.fromisoformat(arg["to"])
        dagen = (tot - van).days + 1
        w1 = ({"store_id": 1, "available": True, "revenue_decimal": f"{10 * dagen:.2f}"}
              if dagen <= 2 and not (van <= date(2025, 11, 24) <= tot)
              else {"store_id": 1, "available": False, "revenue_decimal": None})
        return {"result": {"account_id": 1932, "commerce": {"revenue_by_webshop": [
            w1, {"store_id": 2, "available": True, "revenue_decimal": f"{dagen:.2f}"},
            {"store_id": 9, "available": True, "revenue_decimal": "999.00"}]}}}

    shops = [{"id": "glg", "naam": "GLG", "mailcampaigns": {"account_id": 1932, "zonder_stores": [9]}},
             {"id": "ev", "naam": "Evolar"}]
    uit = Maandcijfers(maand="2025-11")
    asyncio.run(haal_mailmaand([roep], shops, "2025-11", uit))
    assert uit.waarden == {"glg.mailomzet": 29 * 10 + 30}  # 29 dagen winkel 1 + 30 dagen winkel 2
    assert any("2025-11-24" in o and "iets te laag" in o for o in uit.opmerkingen)
    assert any(o.startswith("Evolar: geen Mailcampaigns-account") for o in uit.opmerkingen)

    basis, opm = asyncio.run(haal_mailbasis([roep], shops, "2025-Q4"))
    assert basis == {"glg": (91 * 10) + 92} and any("mist 1 dag" in o for o in opm)
