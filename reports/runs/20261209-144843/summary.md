# Scenario test report

Run: 20261209-144843 · model: gemini-3.5-flash-lite (free tier)

**6 / 6 passed**

Average turn latency 6.1s (includes waiting for the free-tier 15 requests/min quota) · model latency per request 1.0s · LLM requests 53 · failed attempts 1 · tokens in/out 231,577 / 1,664

| ID | Scenario | Lang | Result | Outcome | Checks | Turns | Avg latency |
|---|---|---|---|---|---|---|---|
| CS08 | Discount request | Hindi | **PASS** | ORDER_PLACED | 3/3 | 8 | 1.74s |
| CS09 | Not interested | Hindi | **PASS** | DECLINED | 3/3 | 5 | 10.74s |
| S06 | Refuses order, agrees to callback | Hindi | **PASS** | CALLBACK_SCHEDULED | 2/2 | 5 | 11.1s |
| CS02 | Busy retailer | Hindi | **PASS** | CALLBACK_SCHEDULED | 3/3 | 3 | 1.59s |
| CS19 | No order but demand signal | Hindi | **PASS** | CALLBACK_SCHEDULED | 2/2 | 6 | 9.56s |
| CS16 | Callback not consented | Hindi | **PASS** | DO_NOT_CALL | 3/3 | 5 | 1.86s |
