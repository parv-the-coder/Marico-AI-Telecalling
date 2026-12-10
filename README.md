# Marico AI telecalling agent (prototype)

An AI sales agent that calls General Trade retailers, recommends products from
their purchase history, checks distributor stock, and captures a confirmed order.

Submission documents:

| Document | PDF | Present in a browser |
|---|---|---|
| Solution presentation (5 slides: architecture, technology stack, key integrations) | [PDF](docs/solution-presentation.pdf) | [HTML](docs/solution-presentation.html) |
| Scalability approach (3 slides: pilot to 5 lakh retailers, geographies and languages) | [PDF](docs/scalability-approach.pdf) | [HTML](docs/scalability-approach.html) |
| Full write-up: architecture, business logic, business impact and roadmap | [PDF](docs/solution.pdf) | [Markdown](docs/solution.md) |
| Longer 19-slide deck covering everything above, for a walkthrough | [PDF](docs/slides.pdf) | [HTML](docs/slides.html) |

The HTML decks work offline: arrow keys to move, N for speaker notes, F for full screen. All decks are built from
[docs/slides/](docs/slides/) with `python3 docs/slides/build.py`. Live demo runbook, including the six surprise
scenarios: [docs/demo.md](docs/demo.md).

## Layout

| Path | What it does |
|---|---|
| `marico_agent/config.py` | Every business-rule threshold, in one place |
| `marico_agent/data.py` | Loads the Excel workbook into SQLite; orders, tasks and call logs are written there too |
| `marico_agent/catalog.py` | Turns spoken product names into an exact SKU, or a clarifying question |
| `marico_agent/order.py` | Order engine: stock, MOQ and unit checks, read-back, confirmation, outcomes |
| `marico_agent/recommender.py` | When to call, what to suggest and how much, one cross-sell, one trade-up |
| `marico_agent/quality.py` | Data-quality findings, and how the agent handles each one |
| `marico_agent/llm.py` | Gemini client: hedged requests and model fallback |
| `marico_agent/llm_failover.py` | OpenAI client, and failover from Gemini to OpenAI mid-call |
| `marico_agent/tools.py` | The 9 tools the model can call, each wrapping an order-engine method |
| `marico_agent/prompt.py` | Persona, conversation rules, and the per-call brief |
| `marico_agent/agent.py` | One call: model ↔ tools loop, hang-up handling, transcript |
| `marico_agent/chat.py` | Text-mode call: you play the retailer |
| `marico_agent/scenarios.py` | 24 test scenarios (CS01–CS19, surprise S06, Tamil/English variants) with pass checks |
| `marico_agent/evaluate.py` | Plays every scenario against the live agent and writes `reports/scenario_report.md` |
| `marico_agent/voice/speech.py` | Sarvam speech-to-text (saaras:v4) and text-to-speech (bulbul) |
| `marico_agent/voice/server.py` | Voice call server: browser ↔ WebSocket ↔ speech-to-text → agent → text-to-speech |
| `marico_agent/voice/static/index.html` | Call screen: conversation, pre-call brief, live order, every tool call and guardrail |
| `marico_agent/distributor.py` | Hands confirmed orders to the distributor: outbox, retries, escalation, plus a mock distributor order system |
| `marico_agent/dashboard.py` | Call-outcome metrics for the dashboard; imports evaluation runs |
| `marico_agent/voice/static/dashboard.html` | Outcomes dashboard (http://localhost:8000/dashboard) |
| `tests/` | Rule tests, mapped to the Call_Scenarios IDs (CSxx) |

## Run

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m marico_agent.cli build-db      # load the Excel file into data/marico.db
.venv/bin/python -m marico_agent.cli plan          # today's prioritised call list
.venv/bin/python -m marico_agent.cli brief R031    # pre-call brief for one retailer
.venv/bin/python -m marico_agent.cli quality       # data-quality findings
.venv/bin/python -m marico_agent.chat R031 --trace   # talk to the agent as the retailer
.venv/bin/python -m pytest -q tests
.venv/bin/python -m marico_agent.evaluate                 # all scenarios (~25 min on the free tier)
.venv/bin/python -m marico_agent.evaluate --only CS04,CS07
.venv/bin/python -m marico_agent.evaluate --rerun-failed
.venv/bin/python -m marico_agent.evaluate --combine        # report: latest result of every scenario, no calls
```

The test report, [reports/scenario_report.md](reports/scenario_report.md), shows the latest scored result of each
scenario and the history of every run.

In a call, type `/order` to see the current order, `/brief` to see what the agent knows, and `/quit` to hang up.
Transcripts are saved to `data/transcripts/`.

API keys go in `.env`, which is never committed: copy `.env.example` to `.env` and fill it in.

## Voice call

```bash
.venv/bin/python -m marico_agent.voice.server      # then open http://localhost:8000 in Chrome
```

Pick a retailer, pick a voice mode, press **Start call** and talk as the shopkeeper.

| Mode | Needs | Notes |
|---|---|---|
| Sarvam voice | `SARVAM_API_KEY` in `.env` | Best for Hinglish and Tamil. The browser detects when you stop speaking and sends that stretch of audio; you can interrupt Meera. |
| Browser voice | Chrome | Free. Chrome's own recognition and voices; you speak after Meera finishes. |
| Text | nothing | Type the retailer's lines. |

Meera's voice: Hindi and English use Sarvam `bulbul:v4-flash` (about 1.1 s per reply);
Tamil uses `bulbul:v3` `kavitha`, because v4-flash has no female Tamil voice.
To change one, set it in `.env` as model/speaker, e.g. `SARVAM_VOICE_HINDI=bulbul:v4-flash/ritu_hi_sales`.
The key must come from the **Sarvam API** section of the Sarvam dashboard; a Voice Agents (`sk_samvaad_…`) key is refused.

You can also type in every mode. If a reply takes more than 1.6 s, Meera says a short holding line ("Ji, ek second").
Orders placed in the UI are written to `data/marico.db` and reduce distributor stock;
run `cli build-db` to reset the data before a demo (it also clears the mock distributor's orders and the transcripts).

## Orders to distributors, and the outcomes dashboard

A confirmed order is saved together with a queue entry (`order_sync`), in one transaction. A background worker in the
server pushes it to the distributor's order system, using the order ID as the idempotency key so a retry never
creates a duplicate. The distributor's system is mocked at `/dms/v1/...` with its own database (`data/dms.db`).
- Accepted: the distributor's reference and delivery date are stored.
- Unreachable: retried after 30 s, 2 min, 10 min and 30 min; after 5 attempts the sales rep gets an escalation task.
- Rejected (e.g. a price that doesn't match the billing price): escalation task straight away.

http://localhost:8000/dashboard shows outcomes, order value, distributor status, the sales team's follow-up queue,
today's call plan and the data issues found. Its source picker switches between live calls and evaluation runs
(each `evaluate` run writes `reports/runs/<run>/calls.db`). To import older runs:

```bash
.venv/bin/python -m marico_agent.dashboard import reports/runs/2026120[789]-* reports/runs/20261210-* --name combined-20261210
```

To demo a distributor outage, use the dashboard's Offline/Online buttons, place an order, and watch it retry.

## Free-tier limit

The Gemini free tier allows 15 requests per minute per model. `llm.py` paces requests to stay under it (set `GEMINI_RPM` to change the limit) and uses the backup model when the main one is at its limit.
It also allows about 500 requests a day, shared by both Gemini models (a live call uses 10–15, a full scenario run about 300).

## OpenAI as a backup provider

Add `OPENAI_API_KEY=...` to `.env` and calls keep Gemini as the main model, with OpenAI as the backup (`marico_agent/llm_failover.py`). If Gemini fails outright (daily quota used up, an outage, or overload lasting more than about 4 s), the call moves to OpenAI with the conversation so far replayed, and stays there until it ends. OpenAI has its own quota, so this covers the case the second Gemini model can't.

| Setting | Default | Purpose |
|---|---|---|
| `OPENAI_MODEL` | `gpt-4.1-mini` | Backup model; a fast model without a reasoning step suits voice |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Any OpenAI-compatible API |
| `OPENAI_REASONING_EFFORT` | unset | Only for reasoning models, e.g. `low` |
| `LLM_PRIMARY` | `gemini` | Set to `backup` to run on the backup alone, e.g. to test it with `evaluate` |
| `LLM_BACKUP` | `openai` | Set to `groq` to use Groq (`GROQ_API_KEY`, `GROQ_MODEL`, default `openai/gpt-oss-120b`). Groq's free tier allows 8,000 tokens a minute, less than two of Meera's requests, so it only carries a call on a paid Groq tier |
