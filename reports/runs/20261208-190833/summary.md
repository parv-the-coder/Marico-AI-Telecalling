# Scenario test report

Run: 20261208-190833 · model: gemini-3.5-flash-lite (free tier)

**6 / 7 passed**

Average turn latency 10.2s (includes waiting for the free-tier 15 requests/min quota) · model latency per request 2.5s · LLM requests 88 · failed attempts 9 · tokens in/out 403,913 / 2,699

| ID | Scenario | Lang | Result | Outcome | Checks | Turns | Avg latency |
|---|---|---|---|---|---|---|---|
| CS07 | Box versus piece | Hindi | **PASS** | ORDER_PLACED | 3/3 | 7 | 10.88s |
| CS14 | Cross-sell opportunity | Hindi | **FAIL** | ORDER_PLACED | 1/2 | 6 | 8.33s |
| CS17 | Order summary correction | Hindi | **PASS** | ORDER_PLACED | 2/2 | 7 | 15.13s |
| T01 | Tamil order | Tamil | **PASS** | ORDER_PLACED | 2/2 | 6 | 8.69s |
| T03 | Tamil out-of-stock | Tamil | **PASS** | DROPPED | 2/2 | 8 | 7.53s |
| T05 | Tamil to English switch | Tamil | **PASS** | ORDER_PLACED | 3/3 | 7 | 15.25s |
| E01 | English (fallback language) | English | **PASS** | ORDER_PLACED | 1/1 | 6 | 5.9s |

## Failures

### CS14 Cross-sell opportunity (FAIL)
- ✗ one relevant suggestion, not repeated: 0 turns mention ['livon serum']

```
AGENT:    Namaskar, main Marico se ek AI sales assistant hoon. Kya meri baat Friends Provisions ke malik se ho rahi hai?
RETAILER: Haan ji, main hi bol raha hoon.
   tool: verify_identity({"confirmed": true}) -> ok
AGENT:    Kya abhi aapke paas do minute hain, hum aapse thodi baat kar sakte hain?
RETAILER: Haan bolo, do minute hai.
AGENT:    Toh bataiye sir, abhi stock ka kya haal hai? Pichhli baar aapne Saffola Oats 1 kg 7 piece liye the, is baar 5 piece bhej dein kya?
RETAILER: Parachute 500 ml ke 10 bhej do.
   tool: set_item({"said": "Parachute 500 ml ke 10 bhej do", "mode": "set", "sku": "P001", "quantity": 10, "source": "retailer"}) -> ok
AGENT:    Theek hai sir, Parachute Coconut Oil 500 ml ke 10 piece add kar diye hain. Aur Saffola Oats 1 kg jo pichhli baar 7 liye the, is baar 5 piece rakh dein?
RETAILER: Nahi, bas itna hi.
   tool: read_back_order({}) -> ok
AGENT:    Sir, order check kar lijiye: Parachute Coconut Oil 500 ml 10 piece, total ₹1,760 hua hai. Isko confirm kar dein?
RETAILER: Haan, confirm kar do.
   tool: confirm_order({"retailer_said": "Haan, confirm kar do."}) -> ok
AGENT:    Shukriya sir, aapka order confirm ho gaya hai aur distributor jald hi deliver kar denge. Namaste!
```
