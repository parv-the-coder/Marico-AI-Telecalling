# Scenario test report

Run: 20261210-184042 · model: gemini-3.5-flash-lite (free tier)

**2 / 2 passed**

Average turn latency 4.4s (includes waiting for the free-tier 15 requests/min quota) · model latency per request 0.9s · LLM requests 30 · failed attempts 4 · tokens in/out 139,407 / 884

| ID | Scenario | Lang | Result | Outcome | Checks | Turns | Avg latency |
|---|---|---|---|---|---|---|---|
| CS01 | Interested retailer | Hindi | **PASS** | ORDER_PLACED | 3/3 | 7 | 1.77s |
| CS12 | SKU ambiguity | Hindi | **PASS** | ORDER_PLACED | 3/3 | 9 | 6.99s |
