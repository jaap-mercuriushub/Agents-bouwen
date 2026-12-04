import json
import shutil
from pathlib import Path

import pytest

from rv01_roadmap_kpi.__main__ import main
from rv01_roadmap_kpi.agent import Afronding, maak_tools, voer_uit
from rv01_roadmap_kpi.roadmap import (
    Roadmap,
    RoadmapFout,
    kwartaal_van_maand,
    maanden_van_kwartaal,
    valideer_maandrapport,
)

DATA = Path(__file__).resolve().parent.parent / "data"


@pytest.fixture
def roadmap():
    return Roadmap.laad(DATA / "roadmap.voorbeeld.json")


@pytest.fixture
def rapport():
    return json.loads((DATA / "maandrapport.voorbeeld.json").read_text("utf-8"))


def test_kwartalen():
    assert kwartaal_van_maand("2026-11") == "2026-Q4"
    assert kwartaal_van_maand("2026-01") == "2026-Q1"
    assert maanden_van_kwartaal("2026-Q2") == ["2026-04", "2026-05", "2026-06"]
    with pytest.raises(RoadmapFout):
        kwartaal_van_maand("2026-13")


def test_som_wordt_pro_rata_vergeleken(roadmap):
    r = roadmap.zet_maandwaarde("omzet", "2026-11", 512400, bron="test")
    assert r["kwartaalstand"] == 418000 + 512400
    # doel 1.350.000 over 3 maanden -> pro rata 900.000 na 2 maanden
    assert r["realisatie_pct"] == round(930400 / 900000 * 100, 1)
    assert r["status"] == "op_koers"


def test_gemiddelde_en_laatste(roadmap):
    r = roadmap.zet_maandwaarde("conversieratio", "2026-11", 2.55, bron="test")
    assert r["kwartaalstand"] == pytest.approx((2.31 + 2.55) / 2)
    r = roadmap.zet_maandwaarde("herhaalaankoop_pct", "2026-11", 31.2, bron="test")
    assert r["kwartaalstand"] == 31.2


def test_lager_is_beter(roadmap):
    r = roadmap.zet_maandwaarde("cpa", "2026-11", 20.0, bron="test")
    # gemiddelde 16,6 tegen doel 14 -> 14/16,6 = 84% -> achter
    assert r["status"] == "achter"


def test_bestaande_waarde_niet_stil_overschrijven(roadmap):
    with pytest.raises(RoadmapFout, match="al waarde"):
        roadmap.zet_maandwaarde("omzet", "2026-10", 1.0, bron="test")
    # dezelfde waarde opnieuw zetten mag (idempotent bij herhaalde run)
    roadmap.zet_maandwaarde("omzet", "2026-10", 418000, bron="test")


def test_onbekende_kpi(roadmap):
    with pytest.raises(RoadmapFout, match="Onbekende KPI"):
        roadmap.zet_maandwaarde("bestaat_niet", "2026-11", 1, bron="test")


def test_maandrapport_validatie(rapport):
    assert valideer_maandrapport(rapport) == "2026-11"
    with pytest.raises(RoadmapFout):
        valideer_maandrapport({"maand": "nov", "funnelfases": {}})


def test_tools_geven_fouten_terug_in_plaats_van_crashen(roadmap, rapport):
    afronding = Afronding()
    tools = {t.name: t for t in maak_tools(roadmap, rapport, afronding)}
    uit = json.loads(tools["zet_kpi_in_roadmap"].call(
        {"kpi_id": "omzet", "maand": "2026-10", "waarde": 1, "bron_kpi": "x"}))
    assert "fout" in uit  # andere maand dan het rapport
    uit = json.loads(tools["zet_kpi_in_roadmap"].call(
        {"kpi_id": "roas", "maand": "2026-11", "waarde": 5.1, "bron_kpi": "conversie/ROAS Google"}))
    assert uit["kwartaalstand"] == pytest.approx(5.75)
    tools["rond_af"].call({"samenvatting": "s", "afwijkingen": [], "niet_gemapt": [], "vragen_voor_jaap": ["v"]})
    assert afronding.aangeroepen and afronding.vragen_voor_jaap == ["v"]


def test_run_zonder_ai(roadmap, rapport):
    res = voer_uit(roadmap, rapport, gebruik_ai=False)
    assert res["kwartaal"] == "2026-Q4"
    assert res["status"] == "handwerk_nodig"
    assert any("Nieuwsbriefinschrijvingen" in n for n in res["niet_gemapt"])
    assert "Roadmap 2026-Q4" in res["roadmap_markdown"]
    assert res["doorlooptijd_s"] >= 0


def test_cli_schrijft_roadmap_en_runlog(tmp_path, capsys):
    rm = tmp_path / "roadmap.json"
    shutil.copy(DATA / "roadmap.voorbeeld.json", rm)
    code = main([
        "--roadmap", str(rm),
        "--rapport", str(DATA / "maandrapport.voorbeeld.json"),
        "--zonder-ai",
        "--runlog", str(tmp_path / "runs.jsonl"),
    ])
    assert code == 0
    uit = json.loads(capsys.readouterr().out)
    assert uit["status"] == "handwerk_nodig"
    opgeslagen = json.loads(rm.read_text("utf-8"))
    assert opgeslagen["kwartalen"]["2026-Q4"]["kpis"]["omzet"]["maanden"]["2026-11"] == 512400
    assert len((tmp_path / "runs.jsonl").read_text().splitlines()) == 1


def test_markdown_toont_ook_ongewijzigde_kpis(roadmap):
    md = roadmap.als_markdown("2026-Q4")
    assert "| awareness | Sessies | 450.000 | 152.300 |" in md
    assert "1.350.000 EUR" in md
