# Agents bouwen

## RV-01 · Revenue Performance · stap 4: Roadmap met KPI's per kwartaal (Jaap)

**RICE:** R 4 · I 3 · C 80% · E 2 = 4,8 → prio 40 (middel)

Deze agent staat op zichzelf: hij wacht niet op het maandrapport van stap 3, maar haalt de
cijfers per funnelfase zelf op uit de bronnen. Geen n8n: Railway start hem elke maand als cronjob.

### Handelingen: Railway of Claude

| # | Handeling | Waar | Waarom | Code |
|---|---|---|---|---|
| 1 | Haal maandcijfers per funnelfase op per webshop | **Railway** | Vaste API-aanroepen die elke maand hetzelfde moeten gaan | `bronnen.py` |
| 2 | Bereken kwartaalstand, realisatie en status | **Railway** | Rekenwerk hoort in code, niet in een taalmodel | `roadmap.py` |
| 3 | Duid de stand: samenvatting, toelichting per KPI, vragen voor Jaap | **Claude** | Taal en oordeel | `duiding.py` |
| 4 | Zet de KPI's in de roadmap in Kwik | **Railway** | Vaste schrijfactie | `opslag.py` |

De volgorde en de meting per handeling staan in `agent.py`.

### Bronnen en KPI's (handeling 1)

Alles komt via de AdPage MCP-server (`https://mcp.adpage.io/mcp`), alleen lezen, per AdPage-container
uit `config/webshops.json` (Gloeilampgoedkoop, Evolar, Meerdanlicht, Isenvi).

**Toegang tot AdPage:** AdPage kent geen token in de URL meer, alleen inloggen via de browser (OAuth).
Een beheerder koppelt AdPage daarom één keer in Kwik: **Roadmap → Koppel AdPage**. Kwik bewaart de
toegang (refresh token in `kwik_private`, key `adpage_tokens`) en de agent vraagt bij elke run via
`kwik-roadmap/adpage/token` een vers toegangstoken op. Vervalt de koppeling, dan zegt het runlog dat
en klik je opnieuw op Koppel AdPage.

| Funnelfase | KPI | Bron in AdPage | Maand → kwartaal |
|---|---|---|---|
| awareness | Sessies | `get_funnel` (unieke sessies, page view) | som |
| awareness | Organische klikken | `query_search_console` | som |
| consideratie | Sessies met productweergave (%) | `get_funnel` view_item ÷ page view | gemiddelde |
| consideratie | Sessies met add-to-cart (%) | `get_funnel` add_to_cart ÷ page view | gemiddelde |
| conversie | Conversieratio (%) | `get_funnel` purchase ÷ page view | gemiddelde |
| conversie | Transacties, Omzet (EUR) | `get_revenue` (ECB-koers per orderdatum) | som |
| conversie | Gemiddelde orderwaarde | omzet ÷ transacties | gemiddelde |

Wat een bron niet levert, wordt een **bronopmerking**; de agent verzint nooit een waarde. Gezien in
de testrun over november 2026 (4 december 2026):

- **Search Console is bij geen van de vier containers gekoppeld in AdPage.** Organische klikken
  blijven leeg tot je hem koppelt (AdPage → Integrations).
- **Google Ads staat er bewust niet in**: dat beheert een externe partij, het team stuurt er niet op.
- **Isenvi: maar 4% van de sessies heeft een productweergave** (andere shops rond 50%). Waarschijnlijk
  meet de view_item-tracking niet goed; controleer dat voordat je er een doel op zet.
- **Retentie** (herhaalaankopen) zit er nog niet in: dat vraagt Magento-klantdata per order. Ahrefs en
  Elovate zijn voor deze KPI's niet nodig.

### Rekenen (handeling 2)

`som`-KPI's worden vergeleken met het doel naar rato van het aantal maanden dat binnen is (na 2 van 3
maanden telt 2/3 van het kwartaaldoel). Status: ≥100% 🟢 op koers, ≥90% 🟠 aandacht, anders 🔴 achter
(`Drempels` in `roadmap.py`). Een maand die opnieuw draait wordt overschreven met de nieuwe bronwaarde
en die wijziging komt in `wijzigingen`.

### Claude (handeling 3)

Eén aanroep naar Claude Opus 5.5 met de berekende kwartaalstand. Het antwoord heeft een vast
schema (samenvatting, toelichting per KPI, vragen voor Jaap). Claude rekent niets en verandert geen
doelen. Weigert het veiligheidsfilter onterecht, dan maakt de API het af op een ander model
(`fallbacks: "default"`).

### Roadmap (handeling 4): Kwik

De roadmap staat in Kwik, scherm **Roadmap** (repo KWIK, branch `claude/roadmap-kpis`; tabellen en
edge function staan sinds 4 december 2026 live):

- Per kwartaal per webshop de KPI's per funnelfase met de maandwaarden, kwartaalstand, realisatie
  en status, plus de samenvatting, de vragen voor Jaap en de bronopmerkingen van de agent.
- **Het doel vul je in Kwik in** (team en beheerders, inline in de tabel). Stand en status rekenen
  in Kwik meteen mee; de agent leest het doel bij de volgende run en schrijft het nooit over.
- **Automatisch omzetdoel:** staat er bij omzet nog geen doel, dan zet de agent het op de omzet van
  hetzelfde kwartaal vorig jaar + 30% (`DOELGROEI` in `bronnen.py`). Dat gebeurt alleen als AdPage
  vorig jaar op minstens 90% van de dagen omzet mat. AdPage meet pas sinds half mei 2026, dus dit
  werkt automatisch vanaf 2027-Q3. Daarvoor komt het doel uit Magento (Q4 2026: Q4 2025 + 30%, zie
  hieronder) of vult het team het in. De andere KPI's krijgen geen automatisch doel.
  Doelen Q4 2026 (Magento Q4 2025, niet-geannuleerde orders incl. btw, in EUR, + 30%):
  Gloeilampgoedkoop € 3.701.734, Evolar € 423.738, Meerdanlicht € 430.436, Isenvi € 169.821.
- **Mailomzet (Mailcampaigns):** omzet van bestellingen die Mailcampaigns aan een mailing toeschrijft
  (incl. btw), per webshop. Eén Mailcampaigns-account per webshop (`mailcampaigns.account_id` in
  `config/webshops.json`: Gloeilampgoedkoop 1932 zonder VeryFire-store 6078, Evolar 2666,
  Meerdanlicht 2663, Isenvi 2669). De sleutel per account staat in Railway:
  `MAILCAMPAIGNS_GLOEILAMPGOEDKOOP`, `MAILCAMPAIGNS_EVOLAR`, `MAILCAMPAIGNS_MEERDANLICHT`,
  `MAILCAMPAIGNS_ISENVI` = een beperkte alleen-lezen MCP-sleutel `mc2.…` (Manager → bedrijf kiezen → REST API v2.0 →
  MCP-verbinding → MCP-sleutels; verloopt na 90 dagen, dan vernieuwen) of de `mc1.…`-waarde uit
  "Kopieer Bearer" (verloopt niet, maar volledige API-rechten). Kan ook met `…_KEY` + `…_TOKEN`. Het rapport splitst de omzet zelf per winkel (store_id). Het doel volgt dezelfde regel: hetzelfde kwartaal vorig jaar + 30%. Geeft
  Mailcampaigns voor een drukke periode geen bedrag, dan vraagt de agent die periode in kleinere
  stukken op, tot op de dag; wat dan nog ontbreekt staat als opmerking in Kwik.
  Q4 2026 Gloeilampgoedkoop: basis Q4 2025 € 185.472 (mist BE op 18-11 en NL/DE/FR op 24-11), doel € 241.114.
- De agent leest en schrijft via de edge function `kwik-roadmap` met header `x-kwik-token`.
  Het token staat in Kwik in de tabel `kwik_private`, key `roadmap_token` (aangemaakt door migratie
  `027_roadmap.sql`). Zet het in Railway als `KWIK_ROADMAP_TOKEN`, met `OPSLAG=kwik`.
- Een run zonder Claude (`--zonder-ai`) werkt de cijfers bij en laat de vorige duiding staan.

Zonder Kwik (`OPSLAG=bestand`): `roadmap.json` en `roadmap-<kwartaal>.md` op het Railway-volume;
doelen dan per KPI in `roadmap.json` (`"doel": null` = nog geen doel).

### Op Railway zetten

1. Nieuw project → *Deploy from GitHub repo* → deze repo. `railway.json` zet de startopdracht en het
   schema: **de 4e van elke maand om 05:00 UTC** (Search Console loopt 2–3 dagen achter).
2. Voeg een **volume** toe op `/data`, zodat de roadmap en de runlog bewaard blijven.
3. Zet de variabelen uit `.env.voorbeeld` (de Anthropic API-sleutel uit de Claude Console en het
   Kwik-token uit `kwik_private`) en koppel AdPage één keer in Kwik (Roadmap → Koppel AdPage).
4. Test met een handmatige run (*Run now* bij de cron, of lokaal hieronder).

Lokaal testen:

```bash
pip install -r requirements-dev.txt
```

```bash
python -m pytest -q
```

```bash
KWIK_ROADMAP_TOKEN='…' python -m rv01_roadmap_kpi --maand 2026-11 --zonder-ai --droog
```

Daarna zonder `--zonder-ai` (met `ANTHROPIC_API_KEY`) voor de run met Claude, en zonder `--droog` om op te slaan.

### "Klaar als" – zo meten we het

- **Groene handelingen lopen volgens eigen criteria:** status `ok` in `/data/runs.jsonl`.
- **Handwerk alleen bij de rode stappen:** `handwerk_nodig` als er bronopmerkingen, KPI's zonder doel
  of vragen voor Jaap zijn; `aantal_handwerk` telt ze.
- **Doorlooptijd vóór en na:** elke run logt `doorlooptijd_s` en de tijd per handeling. Noteer één
  keer hoe lang deze stap met de hand duurt als nulmeting.
