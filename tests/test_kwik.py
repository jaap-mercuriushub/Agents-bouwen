"""KwikOpslag tegen een nagebootste edge function kwik-roadmap (zelfde contract als supabase/functions/kwik-roadmap)."""
import json

import pytest

from rv01_roadmap_kpi.agent import voer_uit
from rv01_roadmap_kpi.bronnen import Maandcijfers
from rv01_roadmap_kpi.duiding import Duiding, Toelichting
from rv01_roadmap_kpi.opslag import KwikOpslag
from rv01_roadmap_kpi.roadmap import RoadmapFout

TOKEN = "a" * 64
SHOPS = [{"id": "evolar", "naam": "Evolar", "adpage_container_id": 1, "actief": True}]


class NepKwik:
    def __init__(self):
        self.kpis: dict[tuple[str, str], dict] = {}
        self.kwartalen: dict[str, dict] = {}
        self.posts: list[dict] = []

    def __call__(self, methode, url, headers, body):
        if headers.get("x-kwik-token") != TOKEN:
            return 401, b'{"error":"Ongeldig token"}'
        if methode == "GET":
            return 200, json.dumps({"kpis": list(self.kpis.values()), "kwartalen": list(self.kwartalen.values())}).encode()
        b = json.loads(body)
        self.posts.append(b)
        for k in b["kpis"]:
            oud = self.kpis.get((b["kwartaal"], k["kpi_id"]), {})
            # Upsert zonder doel: het doel uit Kwik blijft staan
            self.kpis[(b["kwartaal"], k["kpi_id"])] = {**k, "kwartaal": b["kwartaal"], "doel": oud.get("doel")}
        for kpi_id, doel in (b.get("doelen") or {}).items():
            rij = self.kpis.get((b["kwartaal"], kpi_id))
            if rij is not None and rij.get("doel") is None:
                rij["doel"] = doel
        kw = self.kwartalen.setdefault(b["kwartaal"], {"kwartaal": b["kwartaal"], "samenvatting": "", "vragen": [], "notities": [], "bronopmerkingen": []})
        for veld in ("laatste_maand", "samenvatting", "vragen", "bronopmerkingen", "notities"):
            if veld in b:
                kw[veld] = b[veld]
        return 200, json.dumps({"ok": True, "kwartaal": b["kwartaal"], "kpis": len(b["kpis"])}).encode()


def haal(waarden):
    return lambda shops, maand: Maandcijfers(maand=maand, waarden=waarden, opmerkingen=["Search Console niet gekoppeld"])


def duider(kwartaal, maand, overzicht, opmerkingen):
    return Duiding(samenvatting="Omzet loopt voor.", toelichtingen=[Toelichting(kpi_id="evolar.omzet", tekst="Sterke maand.")],
                   vragen_voor_jaap=["Doel voor sessies?"]), {"input": 1, "output": 1}


def test_zonder_token_meteen_fout():
    with pytest.raises(RoadmapFout, match="KWIK_ROADMAP_TOKEN"):
        KwikOpslag(token="")


def test_eerste_run_maakt_kpis_en_duiding_in_kwik():
    kwik = NepKwik()
    opslag = KwikOpslag(token=TOKEN, http=kwik)
    r = voer_uit(opslag, SHOPS, "2026-10", haal({"evolar.omzet": 30000.0, "evolar.sessies": 50000}), duider)
    assert r["roadmap_locatie"].startswith("kwik:2026-Q4")
    post = kwik.posts[-1]
    assert post["kwartaal"] == "2026-Q4" and post["laatste_maand"] == "2026-10"
    assert len(post["kpis"]) == 9 and all(k["webshop"] == "Evolar" for k in post["kpis"])
    assert "doel" not in post["kpis"][0]
    omzet = next(k for k in post["kpis"] if k["kpi_id"] == "evolar.omzet")
    assert omzet["maanden"] == {"2026-10": 30000.0} and omzet["status"] == "geen_doel"
    assert post["samenvatting"] == "Omzet loopt voor." and post["vragen"] == ["Doel voor sessies?"]
    assert post["notities"] == [{"kpi_id": "evolar.omzet", "maand": "2026-10", "tekst": "Sterke maand."}]
    assert post["bronopmerkingen"] == ["Search Console niet gekoppeld"]


def test_doel_uit_kwik_telt_mee_en_blijft_staan():
    kwik = NepKwik()
    opslag = KwikOpslag(token=TOKEN, http=kwik)
    voer_uit(opslag, SHOPS, "2026-10", haal({"evolar.omzet": 30000.0}), duider)
    kwik.kpis[("2026-Q4", "evolar.omzet")]["doel"] = 90000  # team vult het doel in Kwik in
    r = voer_uit(opslag, SHOPS, "2026-11", haal({"evolar.omzet": 27000.0}), None)
    omzet = next(k for k in kwik.posts[-1]["kpis"] if k["kpi_id"] == "evolar.omzet")
    assert omzet["maanden"] == {"2026-10": 30000.0, "2026-11": 27000.0}
    assert omzet["realisatie_pct"] == 95.0 and omzet["status"] == "aandacht"  # 57.000 t.o.v. 2/3 van 90.000
    assert kwik.kpis[("2026-Q4", "evolar.omzet")]["doel"] == 90000
    assert "evolar.omzet" not in r["kpis_zonder_doel"]
    # Run zonder Claude: de duiding in Kwik blijft staan, de notities van oktober ook
    assert "samenvatting" not in kwik.posts[-1]
    assert kwik.kwartalen["2026-Q4"]["samenvatting"] == "Omzet loopt voor."
    assert kwik.posts[-1]["notities"][0]["maand"] == "2026-10"


def test_herhaalde_run_vervangt_notities():
    kwik = NepKwik()
    opslag = KwikOpslag(token=TOKEN, http=kwik)
    voer_uit(opslag, SHOPS, "2026-10", haal({"evolar.omzet": 30000.0}), duider)
    voer_uit(opslag, SHOPS, "2026-10", haal({"evolar.omzet": 31000.0}), duider)
    assert len(kwik.posts[-1]["notities"]) == 1


def test_fout_van_kwik_wordt_roadmapfout():
    opslag = KwikOpslag(token=TOKEN, http=lambda *a: (500, b'{"error":"kapot"}'))
    with pytest.raises(RoadmapFout, match="500.*kapot"):
        opslag.laad()


def test_adpage_toegangstoken_via_kwik():
    gevraagd = []

    def http(methode, url, headers, body):
        gevraagd.append((methode, url, headers.get("x-kwik-token")))
        return 200, b'{"access_token": "abc", "verloopt_op": 1}'

    assert KwikOpslag(url="https://kwik.test/kwik-roadmap", token=TOKEN, http=http).adpage_toegangstoken() == "abc"
    assert gevraagd == [("GET", "https://kwik.test/kwik-roadmap/adpage/token", TOKEN)]


def test_adpage_niet_gekoppeld_geeft_duidelijke_fout():
    http = lambda *a: (409, '{"error": "AdPage is nog niet gekoppeld. Klik in Kwik → Roadmap op \'Koppel AdPage\'."}'.encode())
    with pytest.raises(RoadmapFout, match="Koppel AdPage"):
        KwikOpslag(token=TOKEN, http=http).adpage_toegangstoken()


def test_claude_faalt_cijfers_toch_in_kwik():
    kwik = NepKwik()

    def kapotte_duider(*a):
        raise RuntimeError("401 Invalid bearer token")

    r = voer_uit(KwikOpslag(token=TOKEN, http=kwik), SHOPS, "2026-10", haal({"evolar.omzet": 30000.0}), kapotte_duider)
    assert r["status"] == "handwerk_nodig" and not r["ai_gebruikt"]
    post = kwik.posts[-1]
    assert next(k for k in post["kpis"] if k["kpi_id"] == "evolar.omzet")["maanden"] == {"2026-10": 30000.0}
    assert "samenvatting" not in post
    assert any("Claude mislukt" in o for o in post["bronopmerkingen"])


def test_leeg_omzetdoel_wordt_vorig_jaar_plus_30_procent():
    kwik = NepKwik()
    gevraagd = []

    def basis(shops, kwartaal):
        gevraagd.append((tuple(s["id"] for s in shops), kwartaal))
        return {"evolar": 100000.0}, []

    r = voer_uit(KwikOpslag(token=TOKEN, http=kwik), SHOPS, "2027-01", haal({"evolar.omzet": 40000.0}), None, basishalers={"omzet": basis})
    assert gevraagd == [(("evolar",), "2026-Q1")]
    assert r["nieuwe_doelen"] == {"evolar.omzet": 130000.0}
    assert kwik.posts[-1]["doelen"] == {"evolar.omzet": 130000.0}
    assert kwik.kpis[("2027-Q1", "evolar.omzet")]["doel"] == 130000.0
    assert "evolar.omzet" not in r["kpis_zonder_doel"]
    assert any("+ 30%" in o for o in r["bronopmerkingen"])

    # Volgende maand staat het doel er al: geen nieuwe basis ophalen
    voer_uit(KwikOpslag(token=TOKEN, http=kwik), SHOPS, "2027-02", haal({"evolar.omzet": 41000.0}), None, basishalers={"omzet": basis})
    assert len(gevraagd) == 1


def test_doel_van_team_blijft_en_geen_basis_zonder_volledige_historie():
    kwik = NepKwik()
    voer_uit(KwikOpslag(token=TOKEN, http=kwik), SHOPS, "2027-01", haal({"evolar.omzet": 40000.0}), None,
             basishalers={"omzet": lambda s, k: ({}, ["Evolar: AdPage heeft voor 2026-Q1 maar op 0 van 90 dagen omzet"])})
    assert kwik.kpis[("2027-Q1", "evolar.omzet")]["doel"] is None
    kwik.kpis[("2027-Q1", "evolar.omzet")]["doel"] = 99999.0
    r = voer_uit(KwikOpslag(token=TOKEN, http=kwik), SHOPS, "2027-02", haal({"evolar.omzet": 41000.0}), None,
                 basishalers={"omzet": lambda s, k: pytest.fail("niet nodig: het team heeft een doel gezet")})
    assert kwik.kpis[("2027-Q1", "evolar.omzet")]["doel"] == 99999.0
    assert r["nieuwe_doelen"] == {}
