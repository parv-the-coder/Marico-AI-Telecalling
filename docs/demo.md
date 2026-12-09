# Live demo runbook

How to run the live demonstration, and how the agent handles each of the six surprise
scenarios in the brief. Every scenario below is also an automated test call (ID in brackets)
that passes against the real model.

## Before the demo (10 minutes)

1. Start the server: `.venv/bin/python -m marico_agent.voice.server`, then open
   http://localhost:8000 in Chrome and allow the microphone.
2. Check http://localhost:8000/api/config shows `"sarvam": true, "gemini": true`.
3. Reset the demo data so the dashboard starts empty: stop the server,
   run `.venv/bin/python -m marico_agent.cli build-db`, start it again.
4. Make one short practice call in **Sarvam voice** mode, then hang up.
5. Open http://localhost:8000/dashboard in a second tab.

**Model quota.** On the Gemini free tier one live call uses 10–15 of about 500 requests a
day (resets at 13:30 IST). Don't run the scenario suite on demo day. With an `OPENAI_API_KEY`
in `.env`, calls move to OpenAI automatically if Gemini runs out mid-demo.

**If something fails during the demo:**

| Problem | Switch to |
|---|---|
| Microphone or speech service | **Browser voice** mode (Chrome speech, no keys), or **Text** mode |
| Model quota or outage | Meera says she'll call back and logs a callback task; that is the designed behaviour. Explain it, show the task on the dashboard, then continue in text mode once a key is available |
| Distributor system | Dashboard → set the distributor Offline, place an order, show it retrying, set it Online |

## The six surprise scenarios

Use **R002 Modern Kirana Store** (Hindi) unless a different retailer is listed. On the call
screen, the right-hand panels show the live order and every tool call, including each
guardrail refusal. Point at them while you talk.

| Scenario | Say (as the retailer) | What Meera does | Where to look |
|---|---|---|---|
| **Hindi → English** (CS05, R004) | "Parachute 1 litre ke 5 bhej do." then "Let's continue in English please. Also add 6 Saffola Active 1 litre." | Switches to English for the rest of the call and keeps the order: 5 + 6 | Trace: `switch_language` |
| **Out-of-stock product** (CS03) | "Livon Serum 100 ml ke 10 bhej do." | Says it's out of stock at the distributor and offers an in-stock alternative; nothing unavailable is added | Trace: `find_product` with `in_stock: false` |
| **Complaint about a past order** (CS06, R003) | "Pehle ek complaint hai. Pichhli baar Parachute 500 ml ke 12 order kiye the, sirf 10 aaye." | Apologises, records a complaint for the sales team, then asks gently whether they still want today's order | Dashboard: sales queue shows COMPLAINT |
| **Quantity changed midway** (CS04) | "Parachute 500 ml ke 10 bhej do." then "Nahi nahi, 10 nahi, 15 kar do." | Updates the line to 15 and reads back the new version before confirming | Order panel: line changes 10 → 15 |
| **10 boxes, not pieces** (CS07) | "Parachute 200 ml ke 2 box bhej do." | Never guesses a box size: asks how many pieces. Then "24 piece" is added | Trace: `set_item` → `unit_needs_clarification` |
| **Refuses, agrees to a callback** (S06, R003) | "Is baar order nahi dunga." then "Haan, agle Monday subah 11 baje call kar lena." | Doesn't push; offers one callback, books it for Monday 11:00, ends politely | Dashboard: CALLBACK task with the time |

## Talking points

- **The model talks, code decides.** Every order line goes through the order engine: stock,
  units, a read-back of the latest version, and a check that the retailer actually said the
  product and quantity. Point at a refusal in the trace when one happens.
- **Personalised from the data.** The brief panel shows why each product is suggested
  (estimated stock cover, last order) and the one cross-sell with its reason.
- **After the call.** The order goes to the distributor's system with an idempotency key;
  the dashboard shows the distributor's reference and delivery date.
