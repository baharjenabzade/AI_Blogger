# AI Blogger

An AI agent that researches, plans and writes publish-ready, SEO-friendly blog posts —
for **any company**. Each company is a folder of configuration; the code is shared.
First company: Ansari Immigration (Vancouver, BC). Spec: `AI Agent (1).docx`.

## How it works

```
research  ->  shortlist  ->  demand  ->  topic  ->  write  ->  export
(sources +    (3-5 topic     (GSC, Ads,   (score +    (outline,     (.docx + history;
 web search)   candidates)    Trends for   pick one)   sections,     blocked if checks
                              candidates)              FAQ, SEO)     fail, unless --force)
```

Each stage saves JSON to `data/<company>/runs/<timestamp>/`. You can stop after any stage
(e.g. review the topic before writing) and resume later.

## Project layout

```
config/settings.yaml          Global settings: LLM model per role, search, paths
companies/<slug>/
  profile.yaml                Who the company is: audience, tone, goals, CTA, rules, weights
  sources.yaml                Priority sources, search seeds, knowledge documents
  knowledge/                  The company's own documents for the knowledge base
packs/<industry>/             Industry packs: writing rules + prompts. `generic` is the base.
templates/company/            Template used by `aiblogger init-company`
src/aiblogger/
  config.py  workspace.py     Load and validate configuration
  onboarding/                 Draft a new company from its documents + goals
  llm.py                      Provider-agnostic LLM access (LiteLLM) with fallbacks
  models.py                   Data passed between stages
  pipeline.py  cli.py         Orchestration and command line
  knowledge/                  RAG: ingest + hybrid retrieval
  research/                   Priority-source watcher, web search, research brief
  demand/                     Search Console, Google Ads, Trends, demand summary
  topics/                     Topic selection + deterministic scoring
  memory/                     Blog history (SQLite)
  writing/                    Writer, validators, JSON-LD schema
  visuals/                    Charts and license-safe images
  export/                     Word (.docx) export
data/   output/               Runtime data and generated files (not committed)
```

## Setup (Windows, PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[all]"
copy .env.example .env      # then add at least one free LLM key
aiblogger check ansari-immigration
```

## Choosing models (free now, stronger later)

Code asks for a **role**, not a model. Edit `config/settings.yaml`:

```yaml
llm:
  roles:
    writer:   "gemini/gemini-2.5-flash"         # free tier
    reasoner: "gemini/gemini-2.5-flash"
    fast:     "groq/llama-3.3-70b-versatile"    # free tier
```

To upgrade later, change the string (e.g. `anthropic/claude-opus-5-5`) and add the key to `.env`.
A single company can override models in its `profile.yaml` under `llm:`.

> Free tiers have daily limits, and Google's free Gemini tier may use prompts for training.
> Don't put confidential documents in the knowledge base while using it.

## Adding a company

From documents and goals (the AI drafts the profile; suggested source URLs are checked):

```powershell
aiblogger onboard acme-dental --name "Acme Dental" --goals "Grow bookings for family dental care in Toronto" --doc about.pdf --doc services.docx --website https://acme.example
```

Or from a blank template:

```powershell
aiblogger init-company acme-dental --name "Acme Dental" --pack generic
```

Edit `companies/acme-dental/profile.yaml` and `sources.yaml`, then `aiblogger check acme-dental`.
To share rules across one industry, add a pack under `packs/` with `extends: generic`.

## Common commands

```powershell
aiblogger companies
aiblogger ingest ansari-immigration
aiblogger run ansari-immigration --stop-after topic
aiblogger run ansari-immigration --resume data\ansari-immigration\runs\<timestamp>
aiblogger run ansari-immigration --resume data\ansari-immigration\runs\<timestamp> --force   # export despite failed checks
aiblogger history list ansari-immigration
aiblogger history export ansari-immigration history.csv
aiblogger history import ansari-immigration history.csv
```

## Connecting Google Search Console (read-only)

1. In Google Cloud Console, create a project, enable the **Search Console API**, and create an
   **OAuth client ID** of type **Desktop app**. Download its JSON file.
2. Set `integrations.search_console.enabled: true` and `property` (e.g. `sc-domain:example.com`)
   in the company's `profile.yaml`.
3. Run the command below. Your browser opens; sign in with an account that can see the property.

```powershell
aiblogger connect ansari-immigration gsc --client-secret C:\path\to\client_secret.json
```

The token is stored in Windows Credential Manager, not in the project. To revoke:

```powershell
aiblogger disconnect ansari-immigration gsc
```

## Knowledge base

```powershell
aiblogger ingest ansari-immigration
aiblogger kb ansari-immigration "work permit Canadian interests"
```

IRPA/IRPR are downloaded as XML from Justice Laws and split by section; each passage keeps
its section number, direct URL and "current to" date for citations. To use your own copy,
set `path:` on the document in `sources.yaml` (an XML file from Justice Laws) and re-ingest.
Other documents (PDF, DOCX, TXT, MD, HTML) go in `companies/<slug>/knowledge/`.

## Where things are stored

| What | Where |
|---|---|
| Blog history (memory) | `data/<slug>/history.db` — edit via `history export/import` CSV |
| Knowledge base vectors | `data/<slug>/vectors/` |
| Run outputs | `data/<slug>/runs/<timestamp>/` |
| Word documents | `output/<slug>/` |
| Google OAuth tokens | OS keyring (`aiblogger:<slug>:gsc`), never in files. Revoke at https://myaccount.google.com/permissions |

## Status

| Stage | Status |
|---|---|
| Config, company profiles, packs, LLM routing, history, scoring, validators, JSON-LD, onboarding, pipeline | Done |
| Knowledge base: Justice Laws section parser, generic documents, hybrid search | Done (Phase 1) |
| Priority-source watcher (RSS / sitemap / page), research brief | Done (Phase 1) |
| Search Console (read-only OAuth, token in OS keyring) | Done (Phase 1) |
| Topic shortlist + scoring, writer, charts, Wikimedia images, Word export | Done (Phase 1) |
| Broad web search, Google Trends | Phase 2 |
| Google Ads, Streamlit UI | Phase 3 |

Known source issues (Ansari): IRCC notices page times out, New Brunswick returns 403,
PEI loads its list with JavaScript. They show up as notes in the research brief.

## Tests

```powershell
pytest
```
