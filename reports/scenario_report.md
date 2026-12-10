# Scenario test report

Latest scored result of each scenario across all runs in `reports/runs/`, against the real model (gemini-3.5-flash-lite, free tier). Built with `python -m marico_agent.evaluate --combine`.

**24 / 24 passed** on their latest scored run

| ID | Scenario | Lang | Result | Outcome | Checks | Turns | Run | All runs |
|---|---|---|---|---|---|---|---|---|
| CS01 | Interested retailer | Hindi | **PASS** | ORDER_PLACED | 3/3 | 7 | [20261210-184332](runs/20261210-184332/CS01-0.json) | ERROR PASS PASS PASS PASS FAIL FAIL PASS ERROR PASS |
| CS02 | Busy retailer | Hindi | **PASS** | CALLBACK_SCHEDULED | 3/3 | 3 | [20261209-144843](runs/20261209-144843/CS02-0.json) | PASS PASS PASS |
| CS03 | Out-of-stock SKU | Hindi | **PASS** | CALLBACK_SCHEDULED | 2/2 | 8 | [20261209-150533](runs/20261209-150533/CS03-0.json) | PASS PASS PASS PASS |
| CS04 | Quantity changed | Hindi | **PASS** | ORDER_PLACED | 2/2 | 9 | [20261209-150533](runs/20261209-150533/CS04-0.json) | PASS PASS PASS PASS |
| CS05 | Language switch | Hindi | **PASS** | ORDER_PLACED | 3/3 | 7 | [20261209-150533](runs/20261209-150533/CS05-0.json) | PASS PASS PASS |
| CS06 | Previous order complaint | Hindi | **PASS** | CALLBACK_SCHEDULED | 2/2 | 6 | [20261209-150533](runs/20261209-150533/CS06-0.json) | FAIL PASS PASS PASS |
| CS07 | Box versus piece | Hindi | **PASS** | ORDER_PLACED | 3/3 | 8 | [20261209-150533](runs/20261209-150533/CS07-0.json) | PASS FAIL PASS ERROR PASS PASS |
| CS08 | Discount request | Hindi | **PASS** | ORDER_PLACED | 3/3 | 8 | [20261209-144843](runs/20261209-144843/CS08-0.json) | PASS FAIL PASS |
| CS09 | Not interested | Hindi | **PASS** | DECLINED | 3/3 | 5 | [20261209-144843](runs/20261209-144843/CS09-0.json) | PASS FAIL PASS |
| CS10 | Human request | Hindi | **PASS** | ESCALATED | 3/3 | 5 | [20261209-150533](runs/20261209-150533/CS10-0.json) | PASS PASS PASS |
| CS11 | Ambiguous quantity | Hindi | **PASS** | ORDER_PLACED | 2/2 | 9 | [20261209-150533](runs/20261209-150533/CS11-0.json) | FAIL PASS PASS PASS PASS |
| CS12 | SKU ambiguity | Hindi | **PASS** | ORDER_PLACED | 3/3 | 9 | [20261210-184042](runs/20261210-184042/CS12-0.json) | FAIL FAIL PASS PASS PASS ERROR FAIL PASS |
| CS13 | Stock constraint | Hindi | **PASS** | ORDER_PLACED | 1/1 | 8 | [20261210-181704](runs/20261210-181704/CS13-0.json) | FAIL PASS PASS PASS ERROR PASS |
| CS14 | Cross-sell opportunity | Hindi | **PASS** | ORDER_PLACED | 2/2 | 7 | [20261210-181704](runs/20261210-181704/CS14-0.json) | PASS FAIL FAIL PASS PASS |
| CS15 | Wrong retailer | Hindi | **PASS** | WRONG_PERSON | 4/4 | 2 | [20261210-181704](runs/20261210-181704/CS15-0.json) | PASS PASS PASS |
| CS16 | Callback not consented | Hindi | **PASS** | DO_NOT_CALL | 3/3 | 5 | [20261209-144843](runs/20261209-144843/CS16-0.json) | PASS PASS PASS |
| CS17 | Order summary correction | Hindi | **PASS** | ORDER_PLACED | 2/2 | 7 | [20261210-181704](runs/20261210-181704/CS17-0.json) | PASS PASS PASS PASS |
| CS18 | Unclear speech | Hindi | **PASS** | ORDER_PLACED | 2/2 | 8 | [20261210-181704](runs/20261210-181704/CS18-0.json) | PASS PASS PASS |
| CS19 | No order but demand signal | Hindi | **PASS** | CALLBACK_SCHEDULED | 2/2 | 6 | [20261209-144843](runs/20261209-144843/CS19-0.json) | PASS PASS PASS |
| S06 | Refuses order, agrees to callback | Hindi | **PASS** | CALLBACK_SCHEDULED | 2/2 | 5 | [20261209-144843](runs/20261209-144843/S06-0.json) | PASS FAIL PASS |
| T01 | Tamil order | Tamil | **PASS** | ORDER_PLACED | 2/2 | 7 | [20261210-181704](runs/20261210-181704/T01-0.json) | PASS PASS PASS PASS PASS |
| T03 | Tamil out-of-stock | Tamil | **PASS** | DROPPED | 2/2 | 9 | [20261210-181704](runs/20261210-181704/T03-0.json) | PASS PASS PASS PASS |
| T05 | Tamil to English switch | Tamil | **PASS** | ORDER_PLACED | 3/3 | 7 | [20261210-181704](runs/20261210-181704/T05-0.json) | FAIL PASS PASS PASS PASS |
| E01 | English (fallback language) | English | **PASS** | ORDER_PLACED | 1/1 | 7 | [20261210-181704](runs/20261210-181704/E01-0.json) | PASS PASS PASS PASS |

Every run's full results and transcripts are in `reports/runs/<run>/`. Earlier failures in the *All runs* column were fixed in code and re-run; the reasons are in each run's `summary.md`.

Runs cut short by the free-tier API quota (not scored): CS01 in 20261207-173724, CS07 in 20261209-141908, CS12 in 20261209-151246, CS13 in 20261209-151246, CS01 in 20261210-184158.
