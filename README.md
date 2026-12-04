# Agents bouwen

## RV-01 · Revenue Performance · stap 4: Roadmap met KPI's per kwartaal (Jaap)

**RICE:** R 4 · I 3 · C 80% · E 2 = 4,8 → prio 40 (middel)
**Handeling die we automatiseren:** zet KPI's in de roadmap.

```
Cijfers Ecubate en bureaus → B2B-KPI's en terugverdientijd → Maandrapport per funnelfase → [Roadmap met KPI's per kwartaal]
          (Guus)                        (Stefan)                        (Steyn)                    ← deze agent
```

### Wat de agent doet

1. n8n stuurt het **maandrapport per funnelfase** (output van stap 3) naar de agent.
2. Claude leest het rapport en de roadmap en **koppelt elke KPI uit het rapport aan een roadmap-KPI**
   (ook als de naam anders is, bijv. `Revenue` → `omzet`, `ATC ratio` → `add_to_cart_ratio`).
3. Per koppeling zet de agent de maandwaarde in de roadmap. **De code rekent**: kwartaalstand,
   realisatie t.o.v. (pro-rata) doel en status 🟢 op koers / 🟠 aandacht / 🔴 achter. Het model rekent niet zelf.
4. Bij KPI's die 'achter' of 'aandacht' scoren schrijft de agent een korte notitie in het kwartaal.
5. De agent rondt af met een samenvatting, afwijkingen, niet-gekoppelde KPI's en vragen voor Jaap.
6. n8n post de samenvatting + roadmaptabel in het Teams-kanaal en mailt Jaap **alleen als er handwerk is** (de rode stap).

### Wat de agent níet doet

- Geen doelen, KPI-definities of initiatieven wijzigen: dat besluit Jaap.
- Geen bestaande maandwaarde overschrijven: een conflict wordt een afwijking voor Jaap.
- Niets schrijven in Magento, Elovate, Ahrefs, Google Ads of GA4. De enige schrijfactie is `data/roadmap.json`.

### Bestanden

| Pad | Wat |
|---|---|
| `rv01_roadmap_kpi/roadmap.py` | Roadmapmodel en alle berekeningen (deterministisch, getest) |
| `rv01_roadmap_kpi/agent.py` | De agent: tools + Claude-lus (Claude Opus 5.5, adaptive thinking) |
| `rv01_roadmap_kpi/prompts.py` | Instructies voor de agent |
| `rv01_roadmap_kpi/__main__.py` | CLI die n8n aanroept; schrijft JSON naar stdout en een regel in `data/runs.jsonl` |
| `n8n/rv01-roadmap-kpi.json` | n8n-workflow om te importeren (webhook → agent → Teams / mail) |
| `data/roadmap.voorbeeld.json` | Voorbeeldroadmap met KPI-definities per funnelfase (doelen zijn placeholders) |
| `data/maandrapport.voorbeeld.json` | Voorbeeld van het verwachte maandrapport uit stap 3 |

### Formaat maandrapport (afspraak met stap 3, Steyn)

```json
{
  "maand": "2026-11",
  "funnelfases": {
    "awareness":    {"kpis": {"Sessions": 171200}},
    "consideratie": {"kpis": {"ATC ratio": 8.9}},
    "conversie":    {"kpis": {"Revenue": 512400, "Conversion rate": 2.55}},
    "retentie":     {"kpis": {"Repeat purchase rate": 31.2}}
  }
}
```

KPI-namen mogen vrij zijn; de agent koppelt ze. Zet vaste namen in `aliassen` van de KPI-definitie
om de koppeling zekerder te maken.

### KPI-definities in de roadmap

Elke KPI heeft een `aggregatie` die bepaalt hoe de kwartaalstand uit de maanden volgt:

- `som` (omzet, sessies): opgeteld; vergeleken met het doel naar rato van het aantal binnengekomen maanden.
- `gemiddelde` (conversieratio, ROAS, CPA): gemiddelde van de maanden.
- `laatste` (herhaalaankoop-%): de meest recente maand.

`richting` is `hoger_is_beter` of `lager_is_beter` (bijv. CPA). Drempels voor de status staan in
`Drempels` in `roadmap.py` (≥100% op koers, ≥90% aandacht).

### Installatie op de AI-server

```bash
cd /opt/agents-bouwen && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

```bash
cp data/roadmap.voorbeeld.json data/roadmap.json   # daarna de echte doelen invullen
```

Zet de API-sleutel voor de n8n-gebruiker (bijv. in de systemd-unit of `.env` van n8n):

```bash
export ANTHROPIC_API_KEY=...
```

Testen zonder Claude (alleen koppeling op aliassen) en zonder iets op te slaan:

```bash
.venv/bin/python -m rv01_roadmap_kpi --roadmap data/roadmap.json --rapport data/maandrapport.voorbeeld.json --zonder-ai --droog
```

Echte run, nog zonder opslaan:

```bash
.venv/bin/python -m rv01_roadmap_kpi --roadmap data/roadmap.json --rapport data/maandrapport.voorbeeld.json --droog
```

Tests:

```bash
.venv/bin/python -m pytest -q
```

### n8n

1. Importeer `n8n/rv01-roadmap-kpi.json`.
2. Koppel de M365-credentials aan de Teams- en Outlook-node, kies team + kanaal en vul het mailadres van Jaap in.
3. Laat de workflow van stap 3 (maandrapport) na afloop een POST doen naar de webhook `rv01-roadmap-kpi`
   met het maandrapport als body.
4. De Execute Command-node staat in nieuwere n8n-versies standaard uit; zet hem aan
   (haal `n8n-nodes-base.executeCommand` uit `NODES_EXCLUDE`) of vervang hem door een HTTP-aanroep naar een
   kleine service die `python -m rv01_roadmap_kpi` draait.

### "Klaar als" – zo meten we het

- **Groene handelingen lopen volgens eigen criteria:** status `ok` in de output en in `data/runs.jsonl`.
- **Handwerk alleen bij de rode stappen:** n8n mailt Jaap alleen bij `handwerk_nodig` of `fout`;
  `aantal_handwerk` in de runlog laat zien hoe vaak dat gebeurt.
- **Doorlooptijd vóór en na:** elke run logt `gestart`, `klaar` en `doorlooptijd_s` in `data/runs.jsonl`.
  Noteer de handmatige doorlooptijd van deze stap één keer als nulmeting om mee te vergelijken.

### Ontwerpkeuzes

- **Zelf gehost via de Claude API** (tool-runner in de Python-SDK), omdat de rest van RV-01 al via n8n op
  de AI-server draait. Alternatief is Claude Managed Agents (Anthropic host de lus en de sandbox; beta,
  sessietijd wordt bovenop tokens gefactureerd); voor deze korte maandelijkse taak is dat niet nodig.
- **Fallback bij weigering:** de aanroep gebruikt `fallbacks: "default"`; weigert het veiligheidsfilter
  onterecht, dan maakt de API de taak af op een ander model.
- **Opslag:** de roadmap is een JSON-bestand (atomair weggeschreven). Moet hij later in Supabase of
  SharePoint, dan hoeft alleen `Roadmap.laad`/`bewaar` te veranderen.
