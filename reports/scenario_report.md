# Scenario test report

Run: 20261209-151246 · model: gemini-3.5-flash-lite (free tier)

**0 / 2 passed** · 2 not scored (LLM/API error)

Average turn latency 1.0s (includes waiting for the free-tier 15 requests/min quota) · model latency per request 0.5s · LLM requests 5 · failed attempts 4 · tokens in/out 20,700 / 112

| ID | Scenario | Lang | Result | Outcome | Checks | Turns | Avg latency |
|---|---|---|---|---|---|---|---|
| CS12 | SKU ambiguity | Hindi | **ERROR** | CALLBACK_SCHEDULED | 1/2 | 4 | 1.97s |
| CS13 | Stock constraint | Hindi | **ERROR** | CALLBACK_SCHEDULED | 0/1 | 1 | 0.02s |

## Failures

### CS12 SKU ambiguity (ERROR)
- ✗ order == {'P002': 10}: got no order

```
AGENT:    Namaste, main Marico se ek AI sales assistant hoon. Kya meri baat Modern Kirana Store se ho rahi hai?
RETAILER: Haan ji, main hi bol raha hoon.
   tool: verify_identity({"confirmed": true}) -> ok
AGENT:    Kya aapke paas baat karne ke liye do minute hain?
RETAILER: Haan bolo, do minute hai.
AGENT:    Pichhli baar aapne Saffola Active 1 litre do piece liye the, is baar chaar piece add kar doon kya?
RETAILER: Parachute ki chhoti bottle 10 bhej do.
   tool: find_product({"query": "Parachute Coconut Oil", "pack_size": "200 ml"}) -> ok
AGENT:    Maaf kijiye ji, line saaf nahi hai. Main thodi der mein dobara call karti hoon.
```
### CS13 Stock constraint (ERROR)
- ✗ order has P008 x 6: got no order

```
AGENT:    Maaf kijiye ji, line saaf nahi hai. Main thodi der mein dobara call karti hoon.
```
