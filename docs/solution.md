# AI telecalling agent for General Trade: architecture, business logic, impact and roadmap

**Shah Parv** · December 2026

Deliverables B–E of the Marico build challenge. The working prototype (deliverable A) is in this
repository; `README.md` explains how to run it.

**How to read the numbers.** Figures marked *measured* come from the prototype or the supplied
workbook. Figures marked *assumption* are inputs to replace with Marico's own numbers. Prices are
list prices checked in December 2026, converted at ₹88 to the US dollar.

---

## Summary

- **What it is.** "Meera" is an AI sales assistant that calls a retailer and checks it is the
  right shop. She suggests what is due from the shop's own purchase history and offers one
  new product. She takes the order in Hindi, Tamil or English, reads it back, gets an explicit
  yes, and sends a structured order to the distributor's order system.
- **The design principle: the language model talks, code decides.** The model handles the
  conversation. A deterministic order engine checks every action before it reaches an order:
  - stock and minimum order quantity
  - units ("10 boxes" is never guessed into pieces)
  - whether the retailer actually said this product, pack and quantity, checked against the
    words speech recognition heard, not the model's summary of them (a live Tamil call once
    turned "Parachute 500 ml" into Nihar; that is now refused)
  - a read-back of the latest version before confirmation
  - billing-price-only pricing

  A model mistake becomes a question to the retailer, not a wrong delivery.
- **Tested so far (measured):**

  | Test | Result |
  |---|---|
  | Scripted test calls covering all 19 workbook scenarios plus Tamil and English variants | 24 of 24 pass on their latest run against the real model. The first full run passed 21; each failure found since was fixed and re-tested |
  | Spoken calls end to end (synthesised retailer voice → speech recognition → agent → confirmed order → distributor system), Hindi and Tamil | both placed the correct order and the distributor system accepted it |
  | Automated tests of the order engine, guardrails, voice server and distributor hand-off | 101, all passing |
  | Speech recognition on Hindi, Tamil and English test lines | exact in every case, 0.3–0.6 s per utterance |

- **Scaling to 5 lakh outlets a day is mostly a telephony, speech and cost problem, not a model
  problem.** At peak it means about 5,000 simultaneous calls. At list prices a connected call costs
  roughly ₹3.5–6, and telephony and speech make up most of that.

---

## B. Product and technology architecture

### B1. The prototype as built

```mermaid
flowchart TB
  R[Retailer: browser mic or text] <--> WS[Voice server, FastAPI WebSocket]
  WS -- audio --> STT[Speech to text<br/>Sarvam saaras:v4]
  STT -- text --> AG[Agent loop: Gemini 3.5 Flash-Lite<br/>with function calling; OpenAI backup]
  AG -- reply --> TTS[Text to speech<br/>Sarvam bulbul]
  TTS -- audio --> WS
  AG <-- tool calls --> OE[Order engine<br/>deterministic rules]
  REC[Recommender: who to call,<br/>what, how much] -- call brief --> AG
  OE --> DB[(SQLite: workbook, orders,<br/>tasks, call log, outbox)]
  DB --> REC
  DB -- outbox --> SYNC[Sync worker] -- idempotent push --> DMS[Distributor order system<br/>mock API]
  DB --> DASH[Outcomes dashboard]
```

| Layer | Prototype choice | Why |
|---|---|---|
| Voice interface | Browser call screen over WebSocket. The browser detects when the retailer stops speaking (about 0.75 s of silence) and lets them interrupt the agent. A Chrome-speech mode needs no keys. | Can be tested without a phone line. The brief asks for real calls to be simulated. |
| Speech to text | Sarvam `saaras:v4`, language auto-detected per utterance | Built for Indian languages and mixed Hindi-English. Measured: exact on Hindi, Tamil and English test lines in 0.3–0.6 s. |
| Text to speech | Sarvam `bulbul:v4-flash` for Hindi and English (about 1.1 s per reply); `bulbul:v3` "kavitha" for Tamil | v4-flash halved speaking delay against v3 (2.5 s) but has no female Tamil voice, so Tamil keeps v3 to stay consistent with Meera. |
| Language model | Gemini 3.5 Flash-Lite through the REST API, with function calling. Requests are re-sent if slow, with a fallback model. | About 1.5 s per request (measured median). Handles tool calls in Hindi-English well. Free tier for the prototype. Providers sit behind two files (`llm.py` for Gemini, `llm_failover.py` for the OpenAI backup). |
| Conversation logic | The system prompt holds the persona, call flow and hard rules, plus a per-call brief. 9 tools (identity, language switch, find product, set/remove item, read back, confirm, follow-up task, end call). | The model follows the flow; every commitment goes through a tool. |
| Order engine | Python rules in `order.py`: stock, MOQ, units, evidence of what was said, read-back version check, stock re-check at confirmation | Guarantees that do not depend on how the model behaves. |
| Recommendation engine | Deterministic and explainable (`recommender.py`); section C | Sales teams can audit and tune it. Each suggestion carries a reason the agent can say aloud. |
| Data integration | Workbook loaded into SQLite. Orders, follow-up tasks, call log and an order outbox are written to the same database. | One transactional store for the prototype. |
| Distributor integration | Outbox plus a sync worker pushing to a mock distributor order system API. The order ID is sent as an idempotency key, so a resend can't create a second order. Retries with growing waits; escalation if rejected or unreachable. | An order the retailer heard confirmed is either delivered or put in front of a person. |
| Monitoring | Outcomes dashboard: conversion, order value, distributor status, follow-up queue, guardrail refusals, call plan | Shows the business result, not just the conversation. |

**Latency per turn (measured, prototype).** Speech to text takes 0.3–0.6 s. The model takes about
1.5 s per request, and a turn needs 1.7 requests on average (tool call, then reply). Text to speech
takes about 1.1 s. That is roughly 3.5–4.5 s from the retailer finishing to Meera starting to speak.
If a reply takes longer than 1.6 s, a short holding line plays first ("Ji, ek second").
Production needs streaming at every stage to get under 1.5 s (B3).

### B2. What the prototype already does that a production system needs

- **Guardrails a model can't talk around.** The order engine refuses a line when the retailer's
  quoted words don't contain the quantity. It also refuses a pack size that is ambiguous, an
  unknown unit, a box count, or more than the stock available. Confirmation is refused unless the
  latest version of the order was read back. In the latest scripted test runs the engine blocked
  4 model actions that would have put a wrong line into an order (measured): a quantity the
  retailer never said, an ambiguous pack, an unclear unit and more than the stock available. In a
  live Tamil call it also blocked the model swapping the Parachute the retailer asked for with
  Nihar from the call brief.
- **Native-script speech handled.** The speech service writes "पैराशूट 500 मिलीलीटर" and
  "பாராஷூட் 500 மில்லி லிட்டர்". The product catalog resolves these, and spoken English numbers
  ("five hundred", "one fifty"), to exact SKUs.
- **Failure handling.**
  - Slow model requests are re-sent in parallel, with a fallback model. Overload errors ("high demand", timeouts) are retried with short back-off, alternating models, for up to 10 s (4 s when a backup provider is set) before the call moves on.
  - A model reply that writes a tool call as text is detected and regenerated.
  - A second provider (OpenAI) takes over when Gemini fails outright, such as when its daily quota
    is used up: the call so far is replayed into the backup, which finishes the call. The two Gemini
    models share one free-tier quota, so a different provider is what gives real redundancy.
  - If no model is available, Meera promises a call back, logs it, and ends the call politely.
  - Orders are queued in the same database write that saves them, so a distributor outage loses nothing.

### B3. Roadmap to 5 lakh outlets called in a day

**Sizing.** Peak load comes from the retailers' preferred calling windows in the workbook:

| Window | Share of retailers | Share of calls |
|---|---|---|
| 17:00–19:00 | 40% | **the peak** |
| 12:00–14:00 | 29% | |
| 15:00–17:00 | 19% | |
| 10:00–12:00 | 12% | |

| Quantity | Value | Basis |
|---|---|---|
| Outlets called per day | 5,00,000 | target |
| Connected call length | 2.5 min | assumption (scripted calls average 6.3 turns) |
| Calls in the 17:00–19:00 window | 2,00,000 | 40% of calls (measured share) |
| Simultaneous calls at peak | ~4,200 connected, ~5,000 including ringing and retries | 2,00,000 × 2.5 min ÷ 120 min |
| Simultaneous calls if spread over 10:00–19:00 | ~2,300 | 5,00,000 × 2.5 ÷ 540 min |
| Model requests at peak | ~400 per second | 1.7 requests per turn (measured), a turn about every 20 s |
| Model input tokens per call | ~49,000 now; target under 15,000 | measured; the system prompt and history are re-sent with every request |
| Outlets needed to sustain it | ~75 lakh | 5 lakh a day on a ~15-day reorder cycle (workbook median 15–17 days) |

**Production architecture.**

```mermaid
flowchart TB
  PLAN[Planning, nightly and intraday: distributor sales and stock feeds,<br/>feature store, call planner with priority, window, capacity, holdouts]
  PLAN --> Q[[Call queue per window and language]]
  Q --> DIAL[Dialler and carriers: SIP, routing,<br/>pacing, retries, voicemail detection]
  DIAL <--> MEDIA[Voice agent workers:<br/>streaming STT, LLM, TTS, barge-in]
  MEDIA <--> ORD[Order engine service<br/>+ live stock API]
  MEDIA --> OBS[Recordings, transcripts,<br/>QA sampling, cost per order]
  ORD --> PG[(Orders, tasks, outbox)]
  PG --> SY[Sync workers] --> DMS[Distributor order systems]
  PG --> CRM[Sales rep queue: callbacks,<br/>complaints, escalations, live transfer]
```

What changes from the prototype, and why:

1. **Telephony and dialler.**
   - SIP trunks from at least two carriers, for failover and price leverage.
   - Pacing per window and per carrier; no-answer retries rolled into the next slot in the
     retailer's window; answering-machine detection.
   - DLT registration and calling-line rules under TRAI's commercial communication regulations.
   - Honour the do-not-call flag and opt-outs on every call. The prototype already refuses to
     dial do-not-call retailers.
2. **Streaming voice pipeline.**
   - Streaming speech to text (Sarvam's real-time WebSocket), a streaming model response, and
     text to speech started sentence by sentence. That brings voice-to-voice under ~1.5 s.
   - Barge-in at the telephony layer.
   - Run on a framework such as Pipecat or LiveKit Agents, as stateless workers on Kubernetes
     with call state in Redis.
   - Workers mostly relay audio to APIs, so CPU need is modest. Assume ~50–100 calls per
     4-vCPU worker, i.e. 50–100 workers at peak (assumption; load-test this).
3. **Model capacity and cost.**
   - Cut tokens per call 3–4×: cache the fixed prompt prefix and send compact order state
     instead of full tool results.
   - Buy provisioned throughput for the ~400 requests per second peak.
   - Contract capacity with two providers. The failover between them is already built (B2).
   - At this volume, test a fine-tuned smaller model, self-hosted in India, on recorded calls.
4. **Data.**
   - Replace the workbook with the daily secondary-sales feed from distributor systems, and
     live stock through an API cached for a few minutes. The engine already re-checks stock
     when the order is confirmed.
   - Map retailers to distributors from the master data, not by city.
5. **Distributor integration.**
   - One adaptor per distributor system behind the same idempotent outbox.
   - Order acknowledgement and delivery date flow back to the retailer by SMS or WhatsApp.
6. **Operations.**
   - Record every call.
   - Automatically re-run the scripted test suite (`evaluate.py`) on every prompt or model change.
   - Have people review a sample of calls each day, scored for conversation quality and order accuracy.
   - Track cost per order, conversion and refusal rates by language and region on the dashboard.

**Cost per connected call at list prices (2.5 min, measured usage where available).**

| Item | ₹ per call | Basis |
|---|---|---|
| Language model | 0.4–1.4 | 49,000 input and 360 output tokens (measured) at $0.30 / $2.50 per million. The low end assumes caching the repeated prefix at about $0.03 per million (rate not yet confirmed on Google's page). |
| Speech to text | 0.5–1.25 | ₹30 per hour. Low end: only the retailer's speech is sent (prototype). High end: the whole call is streamed. |
| Text to speech | 1.2–2.3 | ~780 characters spoken per call (measured) at ₹15–30 per 10,000 characters |
| Telephony | ~1.25 | **Assumption:** ₹0.50 per minute. Carriers quote this on request. |
| **Total** | **~3.5–6** | At 5 lakh calls a day: ~₹17–31 lakh a day before volume discounts |

The model is the smallest line item. Most of the cost is speech and telephony, so the scale levers
are negotiated telephony, volume speech pricing or self-hosted speech models, cached audio for fixed
phrases, and shorter calls.

---

## C. Business logic

Everything below is deterministic code in `marico_agent/recommender.py` and `order.py`, with
thresholds in `config.py`. The model never decides what to recommend or what goes into an order.
It voices the brief and proposes tool calls, which the engine checks.

### C1. When to call a retailer

For each retailer and SKU in the purchase history, estimate what is left on the shelf:

```
daily_rate     = average monthly quantity / 30
est_on_hand    = max(0, last order quantity − daily_rate × days since last order)
days_of_cover  = est_on_hand / daily_rate
due            = days_of_cover ≤ the retailer's purchase cycle (Purchase_Frequency_Days)
```

A retailer is called when at least one line is due or a callback was promised. Do-not-call
retailers are excluded. The call list is ordered by:

```
priority = expected basket value (₹ thousand) × (1 + 0.5 × share of due lines likely empty on the shelf)
           + 10 if a callback was promised
```

This puts value at stake first and boosts stores that are probably losing sales now. Each entry
in the plan carries the retailer's preferred calling window. At scale the dialler places the call
inside that window (B3); the prototype lists the window but doesn't schedule calls.

> **Data note.** In the supplied snapshot the median time since last order is 26 days, against a
> median cycle of about 15 days. So 87% of retailer-SKU lines are due and 97 of the 100 retailers
> qualify today. With live data, a retailer comes due roughly once per cycle (about 6–7% of
> outlets a day). That is the arithmetic behind the 5 lakh/day sizing.

### C2. What to recommend

- **Due lines.** Pitch the most urgent first: lowest cover, then longest likely out of stock,
  then highest value. Skip anything out of stock at the retailer's distributor. If the retailer
  asks for one of those, the agent says so plainly and offers one in-stock alternative from the
  same family.
- **Keep the basket realistic.** At most 5 lines, and up to 1.3× the retailer's typical order
  value. Lines that would push past that are skipped. The aim is order value growth, not loading
  the retailer.
- **Every suggestion carries a reason the agent can say aloud.** For example: "last order of 2
  has probably run out (~30 days without stock); they sell ~4 a month".

### C3. How much to recommend

```
suggested = max(MOQ, ceil(daily_rate × (cycle + 3 safety days) − est_on_hand)), capped at distributor stock
```

That is enough to last until the next call plus a small buffer. If the retailer names a quantity,
theirs wins; the agent never argues. If it is more than 3× their monthly average, the engine has
the agent confirm it once in the read-back, and never propose a smaller number itself. Colloquial quantities are understood: "darjan" = 12, "aadha darjan" = 6,
"same as last time" = the last order quantity, read back to confirm. Boxes, cases and "peti" are
never converted, because the catalog has no box sizes, so the agent asks for pieces.

**Worked example: R002 Modern Kirana Store, Lucknow (Hindi, 27-day cycle, typical order ₹3,555).**
Saffola Active 1 litre: last order 2, sells ~4 a month, 45 days since the last order.

- Estimated on hand: 0
- Suggested: ceil(0.133 × 30 − 0) = **4**, within the distributor's stock of 6

The full brief is 5 due lines worth ₹4,356, plus one cross-sell (below).

### C4. When to cross-sell (and trade up)

- **One suggestion per call, made once, just before the read-back**, after the retailer has
  ordered what they need. If declined, it is dropped. The agent never pushes twice, and never
  pitches to a busy or unhappy retailer.
- **Enforced in code, not left to the prompt.** In tests the model skipped the suggestion in 6
  of 10 order calls. The order engine now declines the first read-back once if the suggestion
  has not been made, and tells the model to make it. It never blocks twice, so the pitch cannot
  repeat.
- **Cross-sell: a SKU the retailer has never bought, with at least 5 in stock at their
  distributor.** It is scored as:
  - +2 if the workbook's Cross_Sell_Opportunity tag points to it **and the purchase history
    agrees**. 20 tags contradict the history, so tags are a signal, not an instruction.
  - +1 if it is from one of their preferred brands.
  - +1.5 × the share of outlets of the same type that stock it.

  A trial quantity of about half of what typical adopters sell in a month.
  Example for R002: Parachute Hair Cream 100 g × 5, because they like Parachute and 48% of similar
  kirana stores stock it.
- **Trade-up when there is no cross-sell: a bigger pack of something they already buy small**
  (e.g. Parachute 200 ml → 500 ml, Saffola Gold 1 l → 5 l). The bigger pack is always cheaper per
  ml or gram at billing price (checked for all 6 pairs), so the pitch is better value for the
  shop's customers. It moves about half the small-pack volume.

Measured on today's call plan: a cross-sell exists for 90 of 97 retailers (median trial value
₹608) and a trade-up for 48 (median ₹880).

### C5. When to escalate to a person

| Situation | What the agent does | Follow-up created |
|---|---|---|
| Retailer asks for a person | Agrees immediately and ends the call | ESCALATION |
| Complaint about a past order | Apologises, takes the details, then asks gently whether they still want today's order | COMPLAINT |
| Discount, scheme or credit request | Says it can't offer one and continues | DISCOUNT_REQUEST |
| Something it can't handle (returns, credit, new outlet, legal) | Says a person will call | ESCALATION |
| Busy, call later | Asks for a time and ends the call | CALLBACK with time |
| Wrong number | Reveals nothing about the account and ends the call | WRONG_CONTACT |
| "Don't call again" | Apologises and ends the call | DO_NOT_CALL |
| Competitor or market information | Notes it | MARKET_INSIGHT |
| Model unavailable during the call | Promises a call back and ends politely | CALLBACK in 30 min |
| Distributor rejects the order, or is unreachable after 5 tries | Order held; retailer not contacted again by the AI | ESCALATION to the sales rep |

In production, an ESCALATION during working hours should transfer the call live to the territory
sales officer. Today it is a task in the sales team's queue on the dashboard.

---

## D. Business impact assessment

How each outcome improves, how it is measured, and what the prototype shows. Uplift numbers can
only come from a controlled pilot (E, phase 1), so this section gives the mechanism and how to
size it, not a promised result.

| Outcome | How the agent moves it | Metric (on the dashboard) | Evidence so far |
|---|---|---|---|
| **Retailer engagement** | Calls inside the retailer's own window, in their language, at most once per cycle. Always asks if they have two minutes. Never pushes after a "no". | Reach rate, calls per retailer per cycle, opt-out rate, complaint rate | Scripted calls covered busy, refusal, complaint and do-not-call cases correctly. Only 3 languages so far. |
| **Calling productivity** | No ceiling on simultaneous calls; every call follows the same flow; after-call work (order entry, notes) is automatic | Calls and orders per day, cost per connected call | Structured order and follow-up created with no manual entry (measured) |
| **Order conversion** | Calls when stock is likely low, quotes the retailer's own last quantities, handles out-of-stock with an alternative instead of losing the line | Orders ÷ retailers reached | 64% in the scripted test set, which is built around hard cases. Not a field forecast. |
| **Average order value** | Basket sized to need (up to 1.3× typical value), plus one cross-sell or trade-up per call | Average order value against the retailer's typical value, cross-sell uptake | Median cross-sell trial ₹608, trade-up ₹880 (measured). Scripted retailers declined them, so uptake is 0 of 14 in tests. |
| **Assortment penetration** | Cross-sells only products the retailer has never bought, chosen by what similar outlets stock | SKUs per outlet, new-SKU trials and repeat buys | Median retailer buys 10 of 20 SKUs (measured), so there is room to grow |
| **Cost per order** | Below; dominated by telephony and speech | Cost per connected call ÷ order rate | ₹3.5–6 per connected call at list prices |

**Sizing the value: replace each assumption with pilot data.**

- **Order value from cross-selling, per call:** uptake × trial value. At 20% uptake (assumption)
  × ₹608 median, that is about ₹120 per connected call.
- **Recovered stock-outs.** In the snapshot, 51% of due lines are estimated already empty on the
  shelf. Every day a line is empty is lost sell-through for Marico. Calling inside the cycle
  instead of after it is where most of the value lies. Measure it as fewer days out of stock in
  the distributor's sales data, against a control group.
- **Cost per order.** At ₹5 per connected call and a 40–60% order rate, that is ~₹8–13 per order.
  Compare it with the fully loaded cost of a human telecaller's order. For example, a telecaller
  costing ₹25,000 a month (assumption) and making ~60 connected calls a day comes to ~₹16 per
  connected call before telephony. The bigger gain is coverage: outlets a beat salesman can't
  visit economically get a touchpoint on every cycle.

**The commercial case is incremental value, not gross order value.** Many of these orders would
otherwise come through a salesman's visit. So the pilot measures the difference against matched
outlets that are not called by the AI:
- sell-through
- out-of-stock days
- SKUs per outlet
- average order value
- cost to serve

---

## E. Future roadmap: prototype to production

| Phase | Scope | Must be true to move on |
|---|---|---|
| **0. Prototype (done)** | 3 languages, browser voice, synthetic data, mock distributor system, 24 scripted scenarios | Done: 24 of 24 scenarios pass; spoken Hindi and Tamil calls placed orders end to end |
| **1. Pilot, about 3 months** | 1–2 distributors, ~2,000 outlets, Hindi plus one regional language. Real telephony through an approved, consent-based setup. Live distributor system integration. Randomised control group. | Order accuracy ≥ 99.5% against recordings; conversion and average order value at or above the control group; opt-out and complaint rates within agreed limits; voice-to-voice under 1.5 s at the 90th percentile |
| **2. Regional rollout, about 6 months** | ~50,000 outlets a day, 6+ languages, streaming pipeline, live transfer to sales officers, WhatsApp/SMS order confirmation | Cost per order on target; operating dashboards in use by regional sales managers |
| **3. National scale** | 5 lakh outlets a day, multiple carriers and regions, provisioned model capacity or a fine-tuned self-hosted model | Peak load proven by load test (5,000 simultaneous calls); disaster-recovery drill; monthly model and prompt review |

**What production needs beyond the prototype:**

1. **Compliance and consent.**
   - DLT registration and calling rules under TRAI's commercial communication regulations.
   - Recorded consent from retailers.
   - AI disclosure at the start of every call (already in the agent's first line).
   - Data handling under the Digital Personal Data Protection Act, 2023: retailer names and
     numbers, and call recordings and their retention.
   - Legal review of these points before any real calls.
2. **Language coverage.** Add Gujarati, Marathi, Bengali, Telugu, Kannada, Malayalam, Odia and
   Assamese. These are 55% of the workbook's retailers; today they fall back to Hindi or English.
   Sarvam's speech models cover them. Each language needs its own scripted test calls, native
   reviewers and product-name aliases.
3. **Real data and integration.**
   - Distributor sales and stock feeds, and box and case conversions in the product master.
   - Scheme and price lists, so the agent can quote approved schemes instead of logging
     every request as a task.
   - Retailer identity from verified phone numbers.
4. **Quality assurance.**
   - Grow the 24 scripted scenarios into hundreds, drawn from recorded calls (noisy shops,
     interruptions, code-switching).
   - Block any release that lowers order accuracy.
   - Score sampled calls daily for conversation quality.
5. **Learning loop.** Feed outcomes back into the recommender: cross-sell uptake by SKU and
   outlet type, best time to call, and the suggested-quantity buffer. Then test changes against
   holdout groups.
6. **People and process.** A follow-up queue owned by territory sales officers, with service
   levels for callbacks and complaints. Clear rules for live transfer. Train sales teams to treat
   the agent's market-insight tasks as input.

**Main risks and mitigations.**

| Risk | Mitigation |
|---|---|
| Wrong orders reaching distributors | Engine-level guardrails (built), read-back before confirm (built), a distributor-side validation check (mocked), daily order-accuracy audits |
| Retailer trust | AI disclosure, one cross-sell per call, a person one sentence away, strict frequency caps |
| Stock data going stale | Re-check stock at confirmation (built); a live stock API with a short cache |
| Cost at scale | Telephony and speech dominate: negotiate volume pricing, cache fixed audio, self-host where cheaper |
| Model or provider outage | Fallback model (built), second provider: OpenAI with mid-call failover (built), callback-and-end behaviour (built) |

---

## Sources for prices

- Gemini 3.5 Flash-Lite: [Google AI pricing](https://ai.google.dev/pricing), [Vercel AI Gateway listing](https://vercel.com/ai-gateway/models/gemini-3.5-flash-lite), [eesel.ai summary](https://eesel.ai/blog/gemini-3-5-flash-lite-pricing)
- Sarvam speech to text and text to speech: [Sarvam pricing](https://docs.sarvam.ai/api/getting-started/pricing), [sarvam.ai/api-pricing](https://sarvam.ai/api-pricing)
- Telephony billing model (pulse-based, rates on request): [Exotel pricing model](https://developer.exotel.com/docs/billing/pricing-model), [Exotel voice API guide](https://exotel.com/blog/voice-call-api-in-india/)
