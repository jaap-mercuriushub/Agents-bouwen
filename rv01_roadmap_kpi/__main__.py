"""Start de RV-01-roadmapagent. Railway draait dit als cronjob; handmatig kan ook:

    python -m rv01_roadmap_kpi                      # vorige maand, met Claude, opslaan
    python -m rv01_roadmap_kpi --maand 2026-11 --droog
    python -m rv01_roadmap_kpi --zonder-ai          # alleen ophalen + rekenen

Omgevingsvariabelen: ANTHROPIC_API_KEY, ROADMAP_PAD, OPSLAG (kwik|bestand), KWIK_ROADMAP_TOKEN,
WEBSHOPS_PAD, RUNLOG_PAD, MAAND (eenmalig een andere maand dan de vorige draaien). Exitcode 0 = ok of handwerk_nodig, 1 = fout.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import traceback
from pathlib import Path

from .agent import voer_uit, vorige_maand
from .opslag import BestandOpslag, kies_opslag

HIER = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="rv01_roadmap_kpi", description="RV-01 stap 4: roadmap met KPI's per kwartaal.")
    p.add_argument("--maand", help="JJJJ-MM. Standaard: vorige maand.")
    p.add_argument("--droog", action="store_true", help="Niets opslaan, alleen het resultaat tonen.")
    p.add_argument("--zonder-ai", action="store_true", help="Handeling 3 (Claude) overslaan.")
    args = p.parse_args(argv)

    maand = args.maand or os.environ.get("MAAND") or vorige_maand()
    runlog = Path(os.environ.get("RUNLOG_PAD", "data/runs.jsonl"))
    webshops_pad = Path(os.environ.get("WEBSHOPS_PAD", HIER / "config" / "webshops.json"))

    try:
        webshops = json.loads(webshops_pad.read_text("utf-8"))["webshops"]
        opslag = kies_opslag()
        # Eerste run op een leeg Railway-volume: begin met de voorbeeldroadmap (doelen leeg/placeholder).
        if isinstance(opslag, BestandOpslag) and not opslag.pad.exists():
            opslag.pad.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(HIER / "data" / "roadmap.voorbeeld.json", opslag.pad)

        from .bronnen import haal_alles, haal_basis_op, haal_mailbasis_op

        duider = None
        if not args.zonder_ai:
            from .duiding import duid as duider

        resultaat = voer_uit(opslag, webshops, maand, haal=haal_alles, duider=duider, bewaar=not args.droog,
                             basishalers={"omzet": haal_basis_op, "mailomzet": haal_mailbasis_op})
    except Exception as e:  # noqa: BLE001 - de cronjob moet altijd een leesbaar resultaat achterlaten
        resultaat = {"status": "fout", "maand": maand, "fout": f"{type(e).__name__}: {e}",
                     "trace": traceback.format_exc(limit=5)}

    if not args.droog:
        runlog.parent.mkdir(parents=True, exist_ok=True)
        velden = ("status", "maand", "kwartaal", "gestart", "klaar", "doorlooptijd_s",
                  "doorlooptijd_per_handeling_s", "aantal_waarden", "ai_gebruikt", "tokens", "fout")
        regel = {k: resultaat.get(k) for k in velden}
        regel["aantal_handwerk"] = sum(
            len(resultaat.get(k) or []) for k in ("bronopmerkingen", "kpis_zonder_doel", "vragen_voor_jaap")
        )
        with runlog.open("a", encoding="utf-8") as f:
            f.write(json.dumps(regel, ensure_ascii=False) + "\n")

    json.dump(resultaat, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 1 if resultaat["status"] == "fout" else 0


if __name__ == "__main__":
    sys.exit(main())
