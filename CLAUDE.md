# CLAUDE.md — Predictive ERP Demo

## What this project is

This is a public, open-source reference project demonstrating Aito.ai's
predictive database applied to ERP workflows. It shows how transaction
history alone — no model training, no configuration — can automate the
decisions ERP users make manually every day: account codes, approvers,
reorder points, price validation, anomaly detection.

It serves three purposes simultaneously:

1. **Sales demo** — self-explanatory with no narrator; the Aito side panel
   does the explaining. Target audience: ERP-SaaS CTOs evaluating
   predictive automation in industrial / retail / professional-services
   verticals.
2. **Product vision** — shows what an ERP becomes when predictions are
   native, not bolted on
3. **Reference implementation** — production-quality code that developers
   evaluate when considering Aito integration

The code IS the sales collateral. Every file, interaction, and explanation
contributes to or detracts from that impression.

---

## Prime directives

These never relax.

1. **Diagnose before you fix.** If you don't understand why something is
   broken, stop and say so. Don't stack workarounds.

2. **Never silently filter, coerce, or discard unexpected data.** Assert
   and fail loudly. Silent handling hides bugs and teaches wrong patterns
   to developers reading this code.

3. **Aito queries are not in your training data.** Never invent query
   shapes, endpoints, or field semantics. Consult `docs/aito-cheatsheet.md`,
   the existing service modules under `src/`, and the Aito API
   documentation for query patterns. When unsure: write the query,
   verify the response structure, and confirm it matches expectations
   before building on it.

4. **Write for the reader, not the machine.** Every file will be read by a
   developer evaluating whether to adopt Aito. Name things clearly. Keep
   files focused. Let structure tell the story.

5. **Preserve the design system.** The palette, typography, and component
   styles documented in this CLAUDE.md (under "Design system") are final.
   Do not deviate.

---

## Project structure

```
├── CLAUDE.md                          # You are here
├── README.md                          # Public-facing demo description
├── pyproject.toml                     # Python dependencies
├── .env.example                       # Aito credentials template
├── do                                 # Task runner
├── shell.nix                          # Nix dev environment
│
├── src/                               # Python FastAPI backend
│   ├── app.py                         # FastAPI main, all endpoints
│   ├── config.py                      # Env loading
│   ├── aito_client.py                 # Thin Aito REST wrapper
│   ├── cache.py                       # Two-layer cache (memory + Aito)
│   ├── rate_limit.py                  # IP-based rate limiting
│   ├── data_loader.py                 # Schema + fixture upload
│   ├── po_service.py                  # PO Queue (_predict)
│   ├── smartentry_service.py          # Smart Entry (multi-field _predict)
│   ├── approval_service.py            # Approval Routing (_predict)
│   ├── anomaly_service.py             # Anomaly Detection (_evaluate)
│   ├── supplier_service.py            # Supplier Intel (_relate)
│   ├── rulemining_service.py          # Rule Mining (_relate)
│   ├── catalog_service.py             # Catalog Intelligence (_predict)
│   ├── matching_service.py            # Invoice Matching (_predict on a link)
│   ├── match_eval.py                  # `./do match-eval` — held-out accuracy
│   ├── pricing_service.py             # Price Intelligence (_estimate)
│   ├── demand_service.py              # Demand Forecast (_estimate)
│   ├── inventory_service.py           # Inventory Intelligence (stock + _estimate)
│   ├── demand_eval.py                 # `./do demand-eval` — held-out accuracy
│   ├── price_eval.py                  # `./do price-eval` — held-out accuracy
│   ├── forecast_service.py            # Revenue Outlook (_predict on_time)
│   ├── planner_service.py             # Engagement Planner (staffing + quote risk)
│   └── overview_service.py            # Automation Overview
│
├── frontend/                          # Next.js 16 (App Router)
│   ├── app/
│   │   ├── layout.tsx                 # Root layout + Google Fonts
│   │   ├── globals.css                # Full design system
│   │   ├── po-queue/page.tsx
│   │   ├── smart-entry/page.tsx
│   │   ├── approval/page.tsx
│   │   ├── anomalies/page.tsx
│   │   ├── supplier/page.tsx
│   │   ├── rules/page.tsx
│   │   ├── catalog/page.tsx
│   │   ├── matching/page.tsx
│   │   ├── pricing/page.tsx
│   │   ├── demand/page.tsx
│   │   ├── inventory/page.tsx
│   │   └── overview/page.tsx
│   ├── components/
│   │   ├── shell/                     # Nav, TopBar, AitoPanel, ErrorState
│   │   └── prediction/               # PredictionBadge, ConfidenceBar,
│   │                                  # WhyTooltip, PredictedField
│   └── lib/
│       ├── api.ts                     # apiFetch, fmtAmount, confClass
│       └── types.ts                   # TypeScript interfaces
│
├── data/                              # JSON fixtures (gitignored;
│                                      #   `./do generate-personas`)
│   ├── purchases.json                 # ~200 PO records
│   ├── products.json                  # ~50 product catalog
│   ├── orders.json                    # ~300 historical orders
│   └── price_history.json             # ~200 pricing records
│
├── tests/                             # pytest
└── docs/
    ├── adr/                           # Architecture Decision Records
    └── aito-cheatsheet.md             # Verified query patterns
```

---

## Architecture

- **Backend**: Python FastAPI on port 8401 (internal)
- **Frontend**: Next.js (App Router), dev on port 8400 with API proxy
- **Aito**: Thin HTTP client (`src/aito_client.py`) wrapping REST endpoints
- **Services**: One Python module per view, each calling Aito directly
- **Cache**: Two-layer (in-memory + Aito table) with startup warming
- **Data**: JSON fixtures uploaded to Aito via `./do load-data`
- **Demo profiles**: A TopBar switcher selects between three tenant
  personas (Metsä Machinery / Aurora Retail / Vire Consulting).
  Frontend config lives in `frontend/lib/tenants.ts`; persisted in
  `localStorage` under `demoTenant`. Each profile filters the side
  nav so only the views relevant to that audience appear.

- **Multi-tenant Aito routing**: When `AITO_METSA_*` /
  `AITO_AURORA_*` / `AITO_STUDIO_*` are set in `.env`, the backend
  builds one `AitoClient` per persona. `apiFetch` stamps every
  request with `X-Tenant: <id>` (read from `localStorage`); the
  backend resolves the right client per request and scopes cache
  keys per tenant via `cache.tenant_key()`. When per-tenant pairs
  are not set, all three personas fall through to the default
  `AITO_API_URL` / `AITO_API_KEY` — single-DB demos still work
  unchanged. Runtime endpoint: `GET /api/tenants` reports what the
  backend resolved (handy for ops sanity).

- **Per-tenant fixture universes**: `data/generate_personas.py`
  produces three industry-distinct datasets — different supplier
  rosters (Metsä: Wärtsilä/ABB/Caverion; Aurora: Valio/Marimekko;
  Studio: Adobe/AWS), different cost-centre vocabularies, different
  category mixes, and different scales (Aurora: 3.2k purchases +
  1.8k SKUs + 9.5k orders for a retail vibe; Studio: 970 purchases
  + 235 client-engagement projects for a services vibe). Each tenant
  also gets its own `projects` + `assignments` tables with persona-
  appropriate project types (Metsä: maintenance/construction;
  Aurora: store-fitout/ecom-launch; Vire: implementation/strategy/
  discovery/design/retainer).
  `data_loader.py` reads `data/<tenant>/<table>.json` first and
  falls back to the flat `data/<table>.json` so partially-migrated
  setups still work. Run `./do generate-personas` then
  `./do load-data --tenant=all`.

- **Aito API v1 / v2**: `AITO_V2_ENV` is the cutover switch — it names
  the v2 environment and derives each tenant's v2 URL from its own v1
  pair, so going live is one line, rollback is deleting it, and the end
  state (after promoting the branch into master) is `AITO_V2_ENV=master`,
  where `master` is a sentinel meaning "v2, no `/env/` segment". Explicit
  `AITO_<T>_V2_API_URL` pairs still win where set.
  `AITO_API_VERSION` picks the REST surface directly.
  v1 (rep1 tables) is the production default and serves the live demo
  from each tenant DB's `master` env. v2 (rep2 collections) runs
  against a separate `v2` env per tenant, loaded by `./do
  load-data-v2`. `AitoClient` normalises the handful of shapes that
  differ so the service modules speak one dialect — v2's — and the v1
  branches are deletable in one pass when v1 goes away. Every view
  passes on both (`./do v2-check`). The full break list, the
  behavioural deltas, and what's still open live in
  `docs/v2-migration.md`. Read that before touching a query shape.

### Data flow

```
Browser → Next.js page → fetch("/api/...") → FastAPI → AitoClient → Aito REST API
                                                 ↕
                                              cache (memory + Aito table)
```

---

## The `./do` script

```bash
./do dev              # Start both: Next.js on :8400, FastAPI on :8401
./do backend-dev      # Just FastAPI on :8401
./do frontend-dev     # Just Next.js on :8400 (proxy to :8401)
./do frontend-build   # Build static export
./do load-data        # Upload fixtures to Aito
./do reset-data       # Drop and reload all Aito tables
./do clear-cache      # Clear prediction cache
./do match-eval       # Score invoice-line matching on the held-out split
./do booktest-matching # Matching fixture-signal + live Aito backtest
./do test             # Run pytest
./do setup            # Sync Python + npm dependencies
./do check            # Pre-merge gate (test + fmt)

./do env-init-v2      # Branch a `v2` env from master on each tenant DB
./do load-data-v2     # Load fixtures into the v2 envs as collections
./do v2-check         # Run every view's query shape against v2
./do dev-v2           # Run the demo against /api/v2
```

---

## The 17 views

### Procurement
1. **PO Queue** — pending POs with predicted cost center, account, approver
2. **Smart Entry** — supplier dropdown triggers 5-field prediction
3. **Approval Routing** — escalation queue with predicted approval level

### Intelligence
4. **Anomaly Detection** — transactions scored by anomaly (_evaluate)
5. **Supplier Intel** — spend + delivery risk (_relate)
6. **Rule Mining** — patterns discovered from data (_relate)

### Product
7. **Catalog Intelligence** — missing product attributes predicted
8. **Price Intelligence** — real quotes scored by `_estimate` over only
   earlier prices, next to the product's own median. Measured at parity.
9. **Demand Forecast** — `_estimate units_sold` on six held-out months,
   next to same-month-last-year and the trailing reorder rule.
10. **Inventory Intelligence** — will stock plus deliveries cover demand
    over the lead time; each warning checked against the held-out month.
    Stock is a synthetic table, labelled so. See "Demand, price and stock"
    below.
11. **Invoice Matching** — a supplier's invoice lines matched to
    catalogue SKUs (`_predict sku`, a link into `products`). Aurora-only:
    it needs a catalogue with metadata worth matching against. See
    "Invoice matching" below — the case has more constraints on it than
    the others, and they are the interesting part.
12. **Recommendations** — "bought together" (`_relate` lift over
    `baskets`) + similar products (a `_search`, scored by a labelled
    rule). Aurora-only. See "Cross-sell is `_relate` over baskets".

### Operations
13. **Project Portfolio** — predicted success for each active project
    (`_predict success=true` over `projects`, no `team_members` in the
    where clause) plus a broad **Success factors** panel discovered by
    `_relate`: people from `assignments.person` (String — one row per
    assignment, no Text tokenisation) and project-level categoricals
    (`manager`, `project_type`, `priority`) from `projects`. Backed by
    two tables: `projects` (one row per project; `team_members` is a
    display-only String) and `assignments` (canonical project_id ×
    person × role, with `project_type` and `project_success`
    denormalised for direct `_predict` / `_relate` filters).
14. **Utilization & Capacity** — per-person current load + at-risk
    allocation + historical norm; "what if" forecast uses
    `_predict assignments.role|allocation_pct` filtered by the
    denormalised `project_type` column. Studio-only.
15. **Engagement Planner** — a proposal (customer, scope, quote,
    duration, team size, site) in; a staffed team, a price check,
    delivery risk and a predicted customer objection out. Roles from
    `_predict assignments.role` — the role vocabulary is DISCIPLINES
    (`frontend`, `ux design`, `site manager`), not seniority bands.
    People from `_predict person` per role; `assignments.person` links
    to `people`, so one call returns the ranking **and** the matched
    person's title, skills, site and seniority, which is what the
    match chips show. Delivery from `_predict success | on_time`, and
    the sales read from `_predict quotes.won` + `loss_reason`. Team
    size is itself predicted (`_predict projects.team_size`). Each seat
    shows one assignee with a picker listing every candidate, score and
    reason. Metsä + Studio.

    **Delivery risk is Futurice's 3+3, not time-and-budget.** The core
    three — makes money, team stays happy, customer stays happy — are
    what decide whether an engagement was worth doing; the qualifying
    three are predictability, whether the thing worked, and whether it
    opened a door. Six `_predict` calls, six `$why` trees, because a
    schedule risk and a morale risk have different drivers. `success`
    is a composite of the core three, so "on time and on budget while
    burning the team and losing the account" scores as the failure it
    is. Fits a Nordic consultancy far better than a margin-and-schedule
    scorecard.

    **Role counts are capped by history.** `_predict role` returns a
    share, and scaling a share to a big team asks for two project
    managers on eight people. `_role_caps` reads the most of each role
    that ever appeared on ONE project, so a singleton stays a
    singleton — without anyone hard-coding which roles are management.

    **The candidate number is not a quality score.** It is
    `P(person | role, stack, sector)` — how often they are the
    one who does work like this. The column says "Usual pick" and the
    picker says so in words, because "Fit 43%" invited the reading
    that Aito rates how well someone does their job. It does not, and
    a demo that implies it would be selling something the database
    cannot do. A separate assignment-quality rating is a real
    follow-up; it is not this number.

    **Chips carry provenance.** Each reason next to a candidate is
    tagged `aito` (Aito's `$why` named that field as evidence — teal),
    `match` (coincides with the proposal, computed here — gold) or
    `fact` (context, argued nothing — grey). Painting all three alike
    implied the database had endorsed someone's certifications.

    **Two kinds of clause, and the difference is the lesson.**
    `project_type` / `role` describe the JOB (the job's `site` is suspended from the person ranking until aito-core#1463 is fixed) and are
    *evidence* — they let Aito rank on how such work was staffed
    before. The `person.*` clauses are linked-field *filters* on the
    candidate: `person.site` (where someone is based, not where the job
    is), `person.seniority`, and `$match` over `person.skills`. Aito
    applies them in the query, so a filtered-out person never reaches
    the shortlist. Requirements are held PER ROLE — a proposal-wide
    "must have Next.js" staffed the QA and project-manager seats with
    frontend developers, because the filter is enforced while `role` is
    only weighed.

    **The role list is editable.** ± seats per role, `+ add role`, a
    per-seat requirement, and `reset to predicted mix`. The prediction
    is a starting point, not a verdict.

    **Availability is a window, not a number.** `assignments` carries
    the months each booking occupies, and `absences` carries planned
    leave; `availability_service` combines them into per-person load
    across the *project's own* months. Same proposal starting in
    September and in March staffs differently — the best frontend fit
    is on annual leave in December, so September's seat goes to someone
    else and March's goes to him. This is plain aggregation, not
    prediction: a calendar is a fact, and dressing arithmetic up as
    inference is the sort of thing this demo must not teach.

    **The candidate columns are "did well" and "done", not a share.**
    `_predict person` returns a distribution over WHO GETS PICKED,
    normalised across the shortlist — so it summed to 1, moved when the
    shortlist moved, and came back 18-22% across five people while
    saying nothing. It is no longer a headline. "Did well" is
    `_predict went_well` with the PERSON in the where (34%-62% across
    the same five, and the fixture's chaotic people land at the
    bottom), and "done" is a plain count, because a count is a fact
    about a person and a share is a fact about the list.

    An earlier version asked `_recommend ... goal={went_well: true}`
    once per role — cheaper, and nearly useless: 0.73-0.83 across every
    candidate while the underlying per-person rates run 10% to 87%.
    Goal-ranking smooths across the candidate set. Asking about one
    person at a time does not, so the shortlist is fanned out.

    **No dialog inside a dialog.** The drivers used to sit behind a `?`
    that opened a popover on top of the candidate list. They are two
    facts that fit on a line, so they are on the line. A `?` is worth
    having only where there is a real factor tree behind it — the
    delivery-risk rows — and nowhere else.

    **Two columns, two questions.** "Usual pick" is
    `P(person | role, stack, sector)` — who does this. "Did well"
    is `_recommend person goal={went_well: true}` — who did well when
    they did. They diverge, and the gap is the conversation: the second
    most usual project manager scores 16% usual and 28% did-well.
    `assignments.went_well` is deliberately not a restatement of
    `project_success`: a good person on a doomed project still did
    their bit.

    **Seats are phased.** A designer is wanted at the start and a QA
    engineer at the end, so each seat books only the months its role
    historically occupies and availability is asked about THOSE months.
    The phases are measured from `assignments` × `projects` rather than
    declared in the service — a constant copied across that boundary
    would drift, the way the booktest's roster did.

    **Bid / Delivery.** Two jobs on one screen were crowding each
    other; the objection ranking is a sales artefact and the capacity
    table is a delivery one.

    **Levers answer "so what".** Six probabilities describe a risk;
    none says what to do about it. `_levers` re-runs the same outcome
    `_predict` against a context that differs in one field — three
    weeks longer, one fewer person, one more — and reports the delta.
    "Three weeks buys 17 points of on-time and costs 26 of margin" is a
    decision; "on-time is 51%" is a fact. No new query shape, just the
    same question asked about a slightly different project.

    **Where Aito stops.** Aito ranks candidates per role; it does not
    allocate a team. "Who fits this role" is an inference; "who gets
    which seat given everyone else's" is an assignment problem, and
    pretending the second falls out of the first books one person into
    three roles. `_fill_seats` is a deliberate, documented greedy pass
    over Aito's ranking (no double-booking, skip the overloaded) and
    every seat stays overridable.
16. **Revenue Outlook** — the order book spread over the coming months
    by percentage-of-completion, then risk-adjusted by
    `_predict on_time` / `on_budget` per in-flight project. Answers
    "when does sold work turn into cash, and how much of that date do
    we believe". Metsä + Studio (Aurora hides it with `/projects`).

### Overview
17. **Automation Overview** — coverage stats + learning curve

---

## Aito query patterns

| Service | Endpoint | Purpose |
|---------|----------|---------|
| po_service | `_predict` | Account code, cost center, approver |
| smartentry_service | `_predict` (multi) | 5 fields in one session |
| approval_service | `_predict` | Approval level |
| anomaly_service | `_predict` (inverse) + `_search` | Categorical anomalies via `1 − p(actual)`; amount/vendor anomalies via search |
| supplier_service | `_relate` | Late delivery predictors |
| rulemining_service | `_relate` | High-confidence patterns |
| catalog_service | `_predict` (multi) | Missing product attributes |
| pricing_service | `_estimate` | Quote vs estimate from earlier prices only (`price_reference` / `price_quotes`) |
| demand_service | `_estimate` | Units forecast on held-out months (`monthly_demand` / `_holdout`) |
| inventory_service | `_estimate` + `_search` | Cover vs lead time from `stock`, checked against the holdout |
| project_service | `_predict` + `_relate` | Project success forecast + broad success factors (people from `assignments`, categoricals from `projects`) |
| forecast_service | `_predict` ×2 | `on_time` / `on_budget` per in-flight project → risk-adjusted revenue by month |
| matching_service | `_predict` (link target) | Invoice line → catalogue SKU, run as a batch |
| planner_service | `_predict` ×N + `_search` | Role mix + people per role; delivery risk; `quotes.won` / `loss_reason` for the predicted objection |

---

### The outcome drivers, and why there are five of them

From a real software-project post-mortem, and the reason they earn
their place is that their effects **diverge** across the 3+3. A single
success score averages exactly that away.

| driver | what it does |
|---|---|
| `contract_type` × `scope_clarity` | fixed price on an unclear scope: money 33% vs 71% on a clear one |
| `novelty` | a new stack: money **38%**, team **90%** — the clearest case for scoring more than one thing |
| `team_seniority` | the one factor that moves all six the same way (71/89/73 vs 44/63/52) |
| `customer_size` | small clients: customer-happy 48% vs 59%, doors opened 11% vs 26% |

`team_seniority` is derived from who is actually on the crew rather
than drawn separately, so "senior team → everything goes better" is a
relationship between two columns and not two independent dice.

These are also what make the levers worth having: on a fixed-price,
unclear-scope, new-stack, small-client proposal the planner reports
money at 16% and team happiness at 76%, and says nailing the scope
buys +29 points of on-time while three more weeks buys nothing —
because the problem was never duration.

### Invoice matching, and the constraints it was built under

A purchase invoice arrives with one row per product and no product id.
The supplier wrote each line their own way, and somebody has to say
which catalogue row it means. It is the most universally requested
case on the prospect list, and it is one `_predict` — `sku` is a link
into `products`, so a single call ranks catalogue ROWS and returns
their columns, which is what lets the shortlist argue for itself
instead of showing five bare identifiers.

**The order was prototype → evaluate → demo, not prototype → demo →
fix.** The second order is how another demo shipped a confident number
nobody had checked. `./do match-eval` scores 2000 held-out lines that
were never loaded, and it existed before the view did.

**The training and test halves are generated together and only one is
loaded.** `data/generate_invoice_lines.py` renders each catalogue name
through the billing supplier's own style — uppercased, reordered,
prefixed with their article number, written in Finnish, abbreviated, or
cut down to an article code with none of the name left. If the
description were the catalogue name this would be a string join and
would prove nothing.

**The corpus declares its regime mix, and `./do match-eval` prints it.**
Bucketed by how much of the catalogue name survives into the line, this
corpus is ~52% verbatim, ~19% partial, ~5% nothing-shared. That matters
because they are different problems: a verbatim line is a LOOKUP a text
index should win, and it does (66.5% to 41.4%); a line sharing no words
can only be answered from history, where the text index scores 0.0% and
Aito 23.7%. A single blended number averages the task Aito is not needed
for against the task it exists for. Never reweight the mix until the
database wins — publish the shares and report per regime.

**Half the vendors write in Finnish, and that is the point.** Cross-
language is the case a text index cannot answer at all — 0.0% where the
line and the name share no words, against Aito's 88.5% — and at three
vendors out of seventeen the corpus was under-weighting the one thing
the database exists for. Ten of twenty vendors now translate, either
wholly (`translate_all`) or by halves (`translate_partial`, the nouns
go native and the brand and model number stay), and two of the four
cold vendors are among them: a first-time supplier who also writes in
the other language is the hard case and an entirely ordinary one here.
Reweighting a corpus toward what you sell is a real hazard, which is
why `./do match-eval` publishes the regime shares on every run and the
view prints them on screen — the shift is visible rather than flattering.

**Attributes belong to the rows they make sense on.** The size axis was
per CATEGORY, so every `electronics` row drew from one pool and earbuds
were sold in 128GB while a `TV 55"` could pick up a second screen size.
That is not untidy, it is misleading: `128GB` then sat on earbuds, a
tablet and a TV alike, so the token argued for three unrelated rows and
a line reading `langaton nappikuulokkeet 128gb` matched a tablet. An
attribute every row shares discriminates nothing; one that is nonsense
for its row is worse than absent, because it is evidence pointing the
wrong way. `TEMPLATE_AXES` overrides the category per product.

**`origin` is one axis, and its values are mutually exclusive.** It used
to mix a provenance CLASS with a provenance PLACE — `kotimainen` and
`lähituote` alongside `Turku` and `Oulu` — which are not alternatives to
each other, because Turku stock IS kotimainen. Two labels for
overlapping sets split the vendor→origin correlation between them, and
that correlation is the whole of what a first-time vendor has to lean
on. Origin is now a place (`Kouvola`, `Turku`, `Tampere`, `Oulu`,
`Tallinn`, `Riga`); the class word survives in the DESCRIPTION, where it
reads as the hierarchy it actually is and a line quoting either one
narrows rather than contradicts.

Vendors gained the matching distinction: `city` is where the vendor IS,
`sells_origin` is where their goods COME FROM. They coincide for a
regional wholesaler and diverge for an importer — a Helsinki office
sourcing from Tallinn — which is what keeps the two columns from being
one column written twice.

**The seeding pass has to seed plausible pairs.** It guaranteed every
sellable product three vendors by drawing them UNIFORMLY, which injected
~7000 off-profile lines into the training half only and dragged the
vendor→origin correlation the training half teaches down to 75.8% while
the test half still exhibited 87.1%. An 11-point dilution of the one
signal cold start depends on, produced by the pass meant to make the
corpus learnable. It now seeds from vendors matching the product's
origin, preferring those that also match its grade, and the training
half teaches 89.2%.

**Fixtures regenerate to the same universe.** `random.seed(hash(...))`
on a str is salted per process, so every run produced a DIFFERENT
catalogue — which is why regenerating at build time was ruled out
rather than fixed, and why a fixture change could not be reviewed by
regenerating and diffing. `zlib.crc32` is stable across processes and
machines.

**Three properties the corpus needs, each learned by getting it wrong.**
A supplier's article code must be STABLE per SKU (`_stable_code`) — the
first version drew a fresh random number per line, which made it
unlearnable by construction and dragged every headline down. A
translating supplier must translate the WHOLE name (`VOCABULARY`, which
covers the catalogue's ~165 tokens) — swapping head nouns only left 95%
token overlap and tested nothing. And `billing_supplier` must actually
predict something about the product (`SUPPLIER_BIAS`) — drawn uniformly
it carried no signal at all, so the most legible thing a `$why` tree
could show a human was absent from the data.

**Every cold vendor has a warm twin on (origin, grade, style), and
that is why cold start reads 90.4%.** Not to make it easy — the
vendor's own name and article codes are still absent from the history,
and that is the part being measured — but because a vendor whose style
AND profile are both unprecedented is *unanswerable* rather than hard.
`abbreviate` on a single cold vendor scored 28.7% for exactly that
reason: nothing in the training half had ever truncated a word the way
it does. Twinning them independently was not enough; a warm
`abbreviate` vendor on a different (origin, grade) abbreviates a
different slice of the catalogue, so the pair has to match.

This is also what a first-time supplier really is: not an unprecedented
event, but one that RESEMBLES suppliers already on file. The honest
consequence is that cold now runs at PARITY with warm rather than below
it, so "a familiar vendor is easier" is no longer a claim this corpus
supports, and the test that asserted it has been rewritten to guard
what it was really there for — a leak, which would look like cold
running far ahead. If the genuinely-unprecedented case is wanted back
as its own number, the way to do it is a fifth cold vendor with no twin,
reported on its own line rather than blended into the headline.

**Four suppliers exist only in the test half**, so cold start is
measurable rather than asserted. It is reported as its own number
because it is the argument: any matcher does well on a supplier whose
lines it has seen a thousand times, and the question a finance team
asks is what happens the first time a new supplier invoices.

**The unit of work is a batch.** Lines arrive as documents, overnight
and in bulk. The view runs the queue at N workers and puts throughput
on screen, because the constraint on this shape of work is rows per
hour and not the latency of any one line.

**Nothing posts unattended, and the measurement is why.** The obvious
demo is an auto-post threshold. The coverage/precision table says that
bar does not exist here: tightened as far as it goes, the top pick is
right 59% of the time, and no AP team signs off on four wrong lines in
ten. So the claim is the smaller, real one — the *search* goes away.
A clerk gets five ranked rows with the evidence attached instead of
hunting 3200 SKUs, and for a supplier already in the history the right
one is among them 65% of the time. `PRESELECT_THRESHOLD` decides only
whether the top row arrives pre-filled or open; both end in front of a
human. The table is on screen so a reader picks their own bar, and a
test fails if the threshold ever stops matching a measured row.

**The queue comes from Aito, not from `data/`.** The held-out rows are
loaded into `invoice_lines_holdout` and the view reads its queue from
there. The first version read the fixture files off disk, which worked
on a laptop and showed an empty queue in production — `data/` is
gitignored, so a deployed container has no fixtures at all. Every other
view gets its data from the database; this one does too.

That table is **deliberately link-free**. `invoice_lines.sku` links to
`products` and `billing_supplier` to `vendors`; giving the holdout the
same links would let rows Aito is supposed to have never seen feed
`_predict invoice_lines.sku` through those shared tables, and accuracy
would go UP — the worst symptom, because it reads as progress.
`test_the_holdout_table_carries_no_links` fails if a link appears.

Regenerating at build time is not an alternative: `generate_personas`
seeds with `random.seed(hash(tenant_id))`, and Python randomises string
hashing per process, so a rebuild produces a DIFFERENT universe from the
one loaded into Aito.

**The held-out label is shown on screen.** A production queue has no
truth column. A demo that has one and hides it is asking to be
trusted, and the ✗ rows are the honest half of the pitch.

**Two things it must not claim.** The catalogue is 3200 SKUs, not
20 000 — a real catalogue of that size is a harder problem, and the
difference gets stated rather than glossed. And the data is generic
retail goods: the case this was drawn from is a flower wholesaler with
no NDA in place and unconfirmed volumes, so nothing here is modelled
on it. Generic transfers to every other line-matching prospect anyway.

**The inference preset is named, not inherited** (`INFERENCE_PRESET`).
The engines default differently — rep1 to And-only, rep2 to Group
re-expression — so a v1/v2 comparison with no `config.ai` compares two
PRESETS as much as two engines, which is how a six-point "rep2 is
behind" reading survived several rounds of measurement here. Setting
`and` explicitly on both makes the comparison about the engine again,
and on rep2 it is worth 2.2 points overall and 25% lower latency.

Measured on the full held-out split, rep2: default `group` 74.9% top-1,
`and` **77.1%**, `high` (and+group) a further ~0.4 for measurably more
time. Note this contradicts the upstream guidance in `V2QueryDocs`,
which says And+Group "adds cost without improving accuracy on the
corpora" — on this corpus And beats Group-only by several points, and
line matching is the case that doc's own `ProductMatchingTest` exists
for.

It also fixes the explanations at the source: `$group` bundles
correlated tokens into one theme and highlights only some members, so
`{Konfektyr, Fazer}` arrived with no marked terms at all. Under `and`
the `$why` is `$and`/`$has`, the same shape v1 emits.

**The numbers are per engine, and the view says which it is quoting.**
rep1 and rep2 answer this query differently and rep2 is ahead in every
regime (36.5% overall against 30.6%, and 32.9% against 13.5% where the
words genuinely differ), so `MEASURED_BY_ENGINE` holds both and
`measured_for(api_version)` picks. A single shared block would be wrong
for whichever engine the demo is not running.

It has moved twice, in both directions. On core `38a234a6` rep2 scored
16.8% against rep1's 26.8% and that was filed as core #1281; the
`nameBoost` work in 2.8.0 turned it around. Then 2.8.4 → 2.10.0 took
**90.0% to 83.9%** on an unchanged corpus — same fixtures, same floor
(58.2%), same regime shares — with the verbatim regime losing the most
(88.6% → 79.9%). Filed as core #1464, and still open: 2.10.3 measures
identically to 2.10.0. Two lessons worth keeping — a number here has a
build attached to it, and `./do v2-check` proves query SHAPE, not
accuracy, which is why it reported all 17 views green throughout.

**The answer is always derivable, and that is the design.** A clerk
doing this by hand is not guessing: the invoice, the vendor master and
the catalogue between them identify exactly one row. An earlier corpus
had half the catalogue sharing a name, which capped ANY matcher at 63%
and made the case a test of luck rather than of inference. Every
catalogue row now has a distinct name and the ceiling is 100%.

Three routes in, and every line has at least one:

  1. **The words** — exact, a synonym, or the other language
     (`VOCABULARY`, `SYNONYMS`). `rose` → `Ruusu`.
  2. **The vendor** — `vendors` carries a city and a market position,
     which map onto product `origin` and `grade`. That is what makes
     `billing_supplier` a discriminator between two otherwise identical
     rows rather than a category hint, and it is reached through a
     LINKED clause (`billing_supplier.sells_origin`), so a vendor
     invoicing for the FIRST time still inherits "a premium importer in
     Tallinn sells rows like these". When a vendor sells off its usual
     profile the LINE names the origin, so the information never simply
     vanishes.
  3. **The description** — `products.description` carries the sizes a
     row covers in words AND figures ("8m tai pitkä"), so a line
     quoting `40cm` reaches a row named `Pitkä` through that and
     nothing else.

The pair that must be unique is **(base name, origin)**: the text
carries the first, the vendor the second. When a base name is taken for
an origin the discriminator goes into the BASE ("Mk2"), because hiding
it in a trailing qualifier the invoice never repeats just moves the
ambiguity somewhere it cannot be seen.

**`./do booktest-matching` guards all of the above.** Nine offline
tests assert the properties that make the case answerable — distinct
names, (base, origin) unique, every sellable product invoiced, article
codes stable, the split genuinely held out, cold vendors absent from
training, a real vendor→origin correlation, descriptions carrying both
size forms, every style represented — and four live tests score the
held-out half against the claims the view makes. Every one of those
nine is a mistake this corpus actually shipped with at some point, and
none of them looked like a bug from the outside: they all looked like a
mediocre database.

**A prior is Aito saying "I have not seen this row, but I have seen
rows like it".** The query passes `basedOn: ["name"]`, so where a
catalogue row's own history is too thin to judge a factor, Aito
generalises across rows sharing its supplier and reports which
attribute carried it — a `prior` nested inside the factor. That is
worth +1.7 points overall and +2.0 on familiar vendors, and it is the
only way to get the explanation at all: without `basedOn` there are no
priors in the tree to show.

**The `basedOn` choice is engine-specific, and was re-measured.**
`["supplier"]` was picked on 2.8.4, where it was worth +1.7 overall. On
2.10.0 it is worth less than nothing — a plain `basedOn: none` beats it
— while declaring the Text `name` gives 88.2% against its 83.9%, and
90.7% on first-time vendors. That is most of the 2.8.4 → 2.10.0
regression recovered, though it is a mitigation and not the fix (core
#1464 / #1465). The cost is ~35% throughput.

`base_name` — the catalogue name with its trailing `(origin)` stripped
— was tried on the theory that the qualifier is a token no invoice can
quote, so scoring a name against the query text was scoring against an
unreachable string. Every name ends that way and **zero** of 5000
training lines equal their product's full name, so the premise was
right; the conclusion was wrong. It scored 80.0% against `name`'s
88.8%, and the verbatim band fell to 67.4%. The qualifier is not noise:
origin correlates with the vendor, which is exactly the signal route 2
needs. Measured before adopting, which is the only reason it is not in
the demo.

**rep2 only, and that is the one engine branch in these services.**
The same argument costs rep1 ten points overall and twenty on cold
start — the opposite sign, an order of magnitude larger. The two
engines do not mean the same thing by it, so `rank_line` asks
`client.api_version` and a test fails if that ever stops being true.
`config.ai=and`, by contrast, helps both; the contrast is the lesson,
and only measurement separates the two cases.

It is drawn as the weaker claim it is — dashed outline, nested under
the factor it rescued, `↳ via supplier Fazer Konfektyr`. A
generalisation painted like direct evidence would have the demo
claiming the database had SEEN something it inferred, which is the
same mistake as painting the computed gold chips teal.

**The chips render the proposition, not the highlights.** `highlight`
marks some members of a group and sometimes none, so a display built
on the markers showed `{TV, ea, 55"}` as "unit of measure ea" and a
five-column vendor group as one supplier name — the factor was on
screen and most of its content was not. This is the second time that
exact omission shipped. The proposition is the complete inventory;
highlights only win where they agree on the count, because then they
add which token in the description matched.

**History has to exist before it can be learned from.** At 10 000 lines
over 3200 SKUs the corpus averaged 4.2 per product, 795 products had
never been invoiced at all, and a line arriving in Finnish had a 50%
chance its product had never been written in Finnish — which was half
the measured cold-start failure and nothing to do with the engine. It
is 60 000 lines now, ~19 per SKU, with a seeding pass that guarantees
every sellable product appears under three different vendors.

### Demand, price and stock, and why they are not `orders`

`orders` draws `units_sold` uniformly from 1-35, independent of product
and month. There was nothing to forecast, so the Demand, Pricing and
Inventory views filled the gap with rule-of-thumb confidences, hand-
typed quotes and invented euro figures. They now read five additive
tables from `data/generate_demand.py`: `monthly_demand` (+ a link-free
`_holdout` of the last six months), `stock`, and `price_history` split
at the same cutoff into `price_reference` / `price_quotes`. `orders` is
untouched and still feeds the trending ribbon.

**Measured before it was shown, and it did not win everywhere.**
`./do demand-eval`: Aito is ahead of "same month last year" on Metsä
and behind it on Aurora and Studio, and has 15-42% less error than the
trailing-average rule a reorder point uses. `./do price-eval`: parity
with the product's own median, the median slightly ahead. The views quote those numbers and
compute their wording from them. Two things that were tried and did
NOT work are recorded rather than hidden: without a recency feature
(`last_year_band`) the demand estimate lost to the naive rule by 6-9
points, and a price for a never-bought product misses by 46-70%, partly
because `_estimate` on v2 rejects linked fields in its `where`.

Add the tables to a live database with `python -m src.data_loader
--tenant=all --add=<tables>`: it creates only the named tables, refuses
if one exists, and never drops anything — unlike the full load, which
drops every table and so refuses a master env.

### Cross-sell is `_relate` over baskets, and it is parity with counting

"Frequently bought together" asks how much MORE often a product is in
baskets that contain the anchor — lift — so it is one `_relate` over
`baskets` (a String[] per basket, `data/generate_impressions.py`), with
a support floor of 3 shared baskets and the counts beside every ratio.
Two earlier versions answered other questions and are why:

- goal `_recommend` over `impressions` ranked products seen once or
  twice anywhere above ones bought with the anchor hundreds of times —
  under-shrunk small samples, aito-core#1525 (not #890's collapse);
- a non-exclusive `_predict products.$feature` (aito-demo's cart
  pattern) answers "how likely is X in this basket", so every list
  filled with the store's best-sellers.

`./do crosssell-eval` scores the view against counting co-occurrences:
55/90 vs 57/90 of each anchor's true companions on well-bought anchors
(parity), 1/90 vs 18/90 on rarely-bought ones, where the view lists few
rows rather than guess. It claims nothing better than parity. The
picker offers the most-bought products, since cross-sell for a product
nobody buys is an empty list.

On an array field v2 answers `related` as a feature, `{"$has": sku}`;
`AitoClient` unwraps it so callers read one shape.

"Similar products" is a `_search` over the anchor's category scored in
the service (0.5 category, 0.3 supplier, 0.2 price) — a hand-weighted
rule, labelled as one. Making it an Aito query is a separate change.

`generate_personas.py` still draws its old impressions walk and throws
it away: every table generated after it reads the same random stream.

### Why `proposals` is its own table

Booked work is not the whole claim on a person's time. Two or three
open bids have the same architect pencilled in, and the first delivery
lead to press go wins — which is why a plan reads as feasible right up
until it isn't. `proposals` holds provisional teams for bids that have
not closed.

Counted **separately**, never folded into booked load: treating a
40%-likely bid as booked time makes everyone look busy and the planner
useless, while ignoring it lets three leads each plan the same person.
It surfaces as "2 bids want them" and breaks ties in seat-filling —
a warning, not a subtraction.

### Role mixes are per project type, and that is the point

`assignments.role` used to be drawn uniformly across every discipline,
which staffed a **design** project with backend developers and QA, and
made `_predict role` return the same near-flat mix for every service
line — because that is genuinely what the data said. Each project type
now declares the disciplines it uses (`project_types[t]["roles"]`), so
strategy is architect-led, retainers carry devops, and design is
designers. If the planner ever proposes an incoherent team again, this
is the first place to look: the prediction is only as good as the
correlation in the fixture.

Note the residual: asking for eight seats where comparable work used
three spreads the long tail of the mix onto the team. The mix is right,
the size is not, and the form says so in red rather than silently
producing a strange team.

### Why `absences` is its own table

Booked work says where someone's hours went. It cannot say they are on
parental leave from November — an empty calendar and parental leave
look identical from `assignments`, and only one of them means the
person is available. That fact lives in an HR calendar, is derivable
from nothing else here, and is what invalidates a staffing plan two
weeks after it is made.

### `skills` is a `String[]`, not prose

Both API versions support array columns, so a skill is one value:
`{"skills": {"$has": "UI design"}}` matches people who have that skill,
not everyone with the word "design" somewhere in a sentence.

It was Text, whitespace-joined, which shredded every multi-word skill
into fragments — "UI", "design", "user" — and made "management" appear
three times in one person's list, from "stakeholder management",
"risk management" and "vendor management". React reported that as
duplicate keys, which is how it was found: a rendering warning
pointing at a modelling mistake. The chip keys are positional now too,
so the next data slip surfaces as bad data rather than as silently
dropped chips.

`domains` is the same shape for the same reason.

### Why `people` is its own table

`assignments` records who worked on what. It cannot say *why* they were
the right choice — that is their discipline, title, skills and site,
which in a real company lives in an HR system the scheduler never
queries. `people` holds it and `assignments.person` links to it, so a
`_predict person` returns the ranking and the profile together and a
staffing suggestion can be argued with in the terms a delivery lead
uses ("React, based in Tampere") rather than a bare score.

Note the projection gotcha: with **no** `select`, Aito returns the
whole linked row by default. The moment you name a `select` — which
this client must, for `$why` — that default is replaced, so linked
columns have to be named explicitly. That is what
`AitoClient.predict(select_extra=…)` is for.

### Why there is a `quotes` table

`projects` records work that was **won**. Nothing else in the schema
can answer "will this proposal land, and if not what will they say",
because every row in every other table is a survivor. `quotes` carries
the losses and a nullable `loss_reason`, and it is what the Engagement
Planner's sales read is built on. `price_band` is bucketed on purpose:
Aito reads "we quoted well over" far more reliably than it reads a raw
Decimal it has never seen, and the bucket is what a salesperson argues
about anyway.

## Mock data principles

- Finnish supplier names: Elenia, Wärtsilä, Telia, Neste, Lindström, Abloy,
  Caverion, Fazer, Berner, Siemens Finland, Harjula Consulting
- SKU numbers: SKU-4421, SKU-8812, SKU-2234, SKU-9901, SKU-5560, SKU-FUEL,
  SKU-HVAC
- PO numbers: PO-7841 through PO-7846
- All numbers internally consistent across views

---

## Design system

Fonts: DM Serif Display, DM Mono, DM Sans (Google Fonts)

| Element | Value |
|---------|-------|
| Nav background | `#0c0f0a` |
| Main background | `#f8f6f0` |
| Card background | `#ffffff` |
| Gold accent | `#d4a030` / `#f5e9c8` / `#6b4f0e` |
| Aito panel bg | `#0c0f41` |
| Aito teal | `#12B5AD` |
| Aito purple | `#9B69FF` |

---

## Public-demo deployment

**Build-time:** `NEXT_PUBLIC_AMPLITUDE_KEY` must be set before
`./do frontend-build`. Next.js inlines `NEXT_PUBLIC_*` into the bundle,
so setting it afterwards does nothing, and analytics then no-ops in the
browser with only a `console.warn` — a missing key is silent, not loud.
Amplitude runs on the production host only (EU zone, `.aito.ai` cookie
domain); the GA4 measurement ID is hardcoded in
`frontend/lib/analytics.ts`.

**Before pointing a deploy at an Aito environment**, run
`./do preflight [--api-version=v2] --tenant=all`. It exits non-zero on
an unscoped URL (which silently resolves to `master`), on a loaded
schema missing a column this build declares, and on a required table
that is empty or unreadable. `./do v2-check` answers a different
question — whether the query shapes survive — and has been green
through both of those failures.

**Middleware order matters, and CORS goes on last.** Starlette applies
`add_middleware` outside-in — whatever is registered LAST wraps
everything else — and a middleware that answers on its own never
reaches what was registered before it. The rate limiter returns 429
directly, so with CORS registered first a throttled response carried no
`Access-Control-Allow-Origin` and the browser refused to read it: every
view showed "Failed to fetch" at once and it read as a total outage
rather than a rate limit. `tests/test_app_middleware.py` fails if CORS
stops being outermost.

CORS is same-origin only unless `CORS_ORIGINS` (comma-separated) names
other origins, in any mode; an unset variable never means `*`.

Set `PUBLIC_DEMO=1` in the deployed environment to enable:
- **`/api/health`** leaves out the Aito URL.
- **Three-tier rate limiting** (per-IP, per-tenant, global) — caps
  configurable via `RATE_LIMIT_PER_IP` / `RATE_LIMIT_PER_TENANT` /
  `RATE_LIMIT_GLOBAL`. Localhost bypasses the per-IP tier so
  screenshot/booktest tooling still runs.
- **`/api/tenants`** returns just ids (no raw Aito URLs).
- **`/api/schema`** returns 404 (don't leak Aito table layout).
- **Submission sanitisation**: TTL-bounded queue (1h), 50-entry FIFO
  cap, per-field length clipping, control-char stripping, EUR
  amount clamped to [0, 1M].
- **Memory-only cache**: `init_persistent_cache` becomes a no-op.
  The Aito `prediction_cache` table isn't touched, so the demo
  works with read-only API keys. Trade-off: cold cache after every
  restart; warmup pays the predict cost again. Acceptable.

The landing page (`/`) is the public entry point: a three-tile
persona picker that sets the tenant in localStorage and routes to
its `defaultRoute`. Visitors can deep-link to `/po-queue/...` etc.
which bypasses the landing — that's intentional for sales links
that want to drop a CTO straight into a specific view.

Per-tenant Aito-panel content lives in `frontend/lib/panel-content.ts`.
Pages that all three personas see (PO Queue, Supplier Intel,
Anomalies — the universal-traffic surfaces) call `useTenant()` and
pull the persona-tailored config: Metsä's panel mentions Wärtsilä
and account 4220, Aurora's mentions Valio and account 4010, Studio's
mentions Adobe and account 5530. Switching personas in the TopBar
re-tones the panel without a route change.

## Autonomy rules

### Do autonomously
- Bug fixes that don't change interaction behaviour
- CSS adjustments within the design system
- Data consistency fixes across views
- Code formatting

### Propose before implementing
- Any new view or navigation item
- Changes to Aito query patterns shown in panels
- New colours, fonts, or component styles
- Adding external dependencies

### Stop and escalate
- Two failed attempts at the same bug
- Aito query syntax questions you can't resolve from the spec
- Changes that would alter the sales narrative
- Anything that breaks mobile collapsible panel behaviour

---

## Code style

- Python: PEP 8, dataclasses with `to_dict()`, functions take AitoClient first
- TypeScript: strict mode, `"use client"` on all interactive components
- CSS: custom properties for all design tokens, no hardcoded colours
- No external JS dependencies beyond React/Next.js
- Comments explain WHY, not WHAT

---

## What this project does NOT want

- **Speculative abstraction.** No interfaces or factories until the second use
- **Framework maximalism.** Vanilla CSS, minimal dependencies
- **Clever code.** Obvious > clever. Boring > smart
- **Coverage theater.** Tests that teach Aito usage, not boilerplate tests
- **Broken cross-view consistency.** SKU-4421 is a seal kit everywhere
