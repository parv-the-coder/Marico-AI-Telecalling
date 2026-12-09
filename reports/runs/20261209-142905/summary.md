# Scenario test report

Run: 20261209-142905 · model: gemini-3.5-flash-lite (free tier)

**10 / 10 passed**

Average turn latency 6.5s (includes waiting for the free-tier 15 requests/min quota) · model latency per request 1.0s · LLM requests 129 · failed attempts 8 · tokens in/out 589,632 / 3,806

| ID | Scenario | Lang | Result | Outcome | Checks | Turns | Avg latency |
|---|---|---|---|---|---|---|---|
| CS14 | Cross-sell opportunity | Hindi | **PASS** | ORDER_PLACED | 2/2 | 7 | 1.57s |
| CS07 | Box versus piece | Hindi | **PASS** | ORDER_PLACED | 3/3 | 8 | 7.41s |
| CS01 | Interested retailer | Hindi | **PASS** | ORDER_PLACED | 3/3 | 7 | 8.17s |
| CS03 | Out-of-stock SKU | Hindi | **PASS** | DROPPED | 2/2 | 8 | 7.0s |
| CS04 | Quantity changed | Hindi | **PASS** | ORDER_PLACED | 2/2 | 8 | 7.48s |
| CS13 | Stock constraint | Hindi | **PASS** | ORDER_PLACED | 1/1 | 8 | 7.37s |
| CS17 | Order summary correction | Hindi | **PASS** | ORDER_PLACED | 2/2 | 7 | 8.66s |
| T01 | Tamil order | Tamil | **PASS** | ORDER_PLACED | 2/2 | 7 | 1.93s |
| T05 | Tamil to English switch | Tamil | **PASS** | ORDER_PLACED | 3/3 | 8 | 13.03s |
| E01 | English (fallback language) | English | **PASS** | ORDER_PLACED | 1/1 | 7 | 2.05s |
