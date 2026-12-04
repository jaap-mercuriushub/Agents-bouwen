"""CLI voor n8n (Execute Command-node) of handmatig gebruik.

    python -m rv01_roadmap_kpi --rapport maandrapport.json --roadmap data/roadmap.json
    cat maandrapport.json | python -m rv01_roadmap_kpi --roadmap data/roadmap.json

Schrijft het resultaat als JSON naar stdout. Exitcode 0 = ok of handwerk_nodig, 1 = fout.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .agent import MODEL, voer_uit
from .roadmap import Roadmap, RoadmapFout


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="rv01_roadmap_kpi", description="RV-01 stap 4: zet KPI's in roadmap.")
    p.add_argument("--rapport", help="Pad naar maandrapport (JSON). Zonder dit: lees van stdin.")
    p.add_argument("--roadmap", required=True, help="Pad naar roadmap (JSON).")
    p.add_argument("--uitvoer", help="Schrijf de bijgewerkte roadmap hierheen i.p.v. over --roadmap.")
    p.add_argument("--droog", action="store_true", help="Niets opslaan, alleen resultaat tonen.")
    p.add_argument("--zonder-ai", action="store_true", help="Alleen alias-koppeling, geen Claude-aanroep.")
    p.add_argument("--runlog", default="data/runs.jsonl", help="Logbestand voor doorlooptijdmeting.")
    p.add_argument("--model", default=MODEL)
    args = p.parse_args(argv)

    try:
        rapport = json.loads(Path(args.rapport).read_text("utf-8") if args.rapport else sys.stdin.read())
        # n8n stuurt items soms als lijst of als {"json": {...}}
        if isinstance(rapport, list) and len(rapport) == 1:
            rapport = rapport[0]
        if isinstance(rapport, dict) and "json" in rapport and "maand" not in rapport:
            rapport = rapport["json"]
        roadmap = Roadmap.laad(args.roadmap)
        resultaat = voer_uit(roadmap, rapport, gebruik_ai=not args.zonder_ai, model=args.model)
        if not args.droog:
            resultaat["roadmap_pad"] = str(roadmap.bewaar(args.uitvoer))
    except (RoadmapFout, json.JSONDecodeError, OSError) as e:
        resultaat = {"status": "fout", "fout": str(e)}

    if args.runlog and not args.droog:
        log = Path(args.runlog)
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as f:
            velden = ("status", "maand", "kwartaal", "gestart", "klaar", "doorlooptijd_s", "ai_gebruikt", "tokens", "fout")
            f.write(json.dumps({k: resultaat.get(k) for k in velden} | {
                "aantal_wijzigingen": len(resultaat.get("wijzigingen", [])),
                "aantal_handwerk": sum(len(resultaat.get(k, [])) for k in ("afwijkingen", "niet_gemapt", "vragen_voor_jaap")),
            }, ensure_ascii=False) + "\n")

    json.dump(resultaat, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 1 if resultaat["status"] == "fout" else 0


if __name__ == "__main__":
    sys.exit(main())
