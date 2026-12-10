# Scenario test report

Run: 20261210-184158 · model: gemini-3.5-flash-lite (free tier)

**0 / 1 passed** · 1 not scored (LLM/API error)

Average turn latency 2.0s (includes waiting for the free-tier 15 requests/min quota) · model latency per request 1.2s · LLM requests 1 · failed attempts 4 · tokens in/out 4,069 / 28

| ID | Scenario | Lang | Result | Outcome | Checks | Turns | Avg latency |
|---|---|---|---|---|---|---|---|
| CS01 | Interested retailer | Hindi | **ERROR** | CALLBACK_SCHEDULED | 0/3 | 2 | 2.03s |

## Failures

### CS01 Interested retailer (ERROR)
- ✗ order has P001 x 15: got no order
- ✗ >= 1 read-backs: 0 read-backs
- ✗ outcome in ('ORDER_PLACED',): outcome CALLBACK_SCHEDULED

```
AGENT:    Namaste sir, main Marico se AI assistant Meera bol rahi hoon. Kya meri baat Modern Kirana Store se ho rahi hai?
RETAILER: Haan ji, main hi bol raha hoon.
AGENT:    Maaf kijiye ji, line saaf nahi hai. Main thodi der mein dobara call karti hoon.
```
