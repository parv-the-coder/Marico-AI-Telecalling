# Scenario test report

Run: 20261208-183800 · model: gemini-3.5-flash-lite (free tier)

**2 / 2 passed**

Average turn latency 12.6s (includes waiting for the free-tier 15 requests/min quota) · model latency per request 4.0s · LLM requests 29 · failed attempts 3 · tokens in/out 129,908 / 884

| ID | Scenario | Lang | Result | Outcome | Checks | Turns | Avg latency |
|---|---|---|---|---|---|---|---|
| CS12 | SKU ambiguity | Hindi | **PASS** | ORDER_PLACED | 2/2 | 8 | 10.25s |
| CS13 | Stock constraint | Hindi | **PASS** | ORDER_PLACED | 1/1 | 7 | 15.0s |
