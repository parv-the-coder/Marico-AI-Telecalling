# Scenario test report

Run: 20261209-143739 · model: gemini-3.5-flash-lite (free tier)

**11 / 14 passed**

Average turn latency 6.5s (includes waiting for the free-tier 15 requests/min quota) · model latency per request 1.0s · LLM requests 149 · failed attempts 5 · tokens in/out 662,669 / 4,358

| ID | Scenario | Lang | Result | Outcome | Checks | Turns | Avg latency |
|---|---|---|---|---|---|---|---|
| CS02 | Busy retailer | Hindi | **PASS** | CALLBACK_SCHEDULED | 3/3 | 4 | 1.62s |
| CS05 | Language switch | Hindi | **PASS** | ORDER_PLACED | 3/3 | 8 | 7.57s |
| CS06 | Previous order complaint | Hindi | **PASS** | CALLBACK_SCHEDULED | 2/2 | 6 | 9.14s |
| CS08 | Discount request | Hindi | **FAIL** | ORDER_PLACED | 2/3 | 8 | 7.64s |
| CS09 | Not interested | Hindi | **FAIL** | NO_ORDER_INSIGHT | 2/3 | 6 | 1.58s |
| CS10 | Human request | Hindi | **PASS** | ESCALATED | 3/3 | 5 | 10.99s |
| CS11 | Ambiguous quantity | Hindi | **PASS** | ORDER_PLACED | 2/2 | 8 | 7.28s |
| CS12 | SKU ambiguity | Hindi | **PASS** | ORDER_PLACED | 2/2 | 9 | 7.11s |
| CS15 | Wrong retailer | Hindi | **PASS** | WRONG_PERSON | 4/4 | 2 | 2.75s |
| CS16 | Callback not consented | Hindi | **PASS** | DO_NOT_CALL | 3/3 | 5 | 10.34s |
| CS18 | Unclear speech | Hindi | **PASS** | ORDER_PLACED | 2/2 | 8 | 7.54s |
| CS19 | No order but demand signal | Hindi | **PASS** | NO_ORDER_INSIGHT | 2/2 | 7 | 7.88s |
| S06 | Refuses order, agrees to callback | Hindi | **FAIL** | DECLINED | 1/2 | 4 | 2.07s |
| T03 | Tamil out-of-stock | Tamil | **PASS** | NO_ORDER_INSIGHT | 2/2 | 8 | 7.33s |

## Failures

### CS08 Discount request (FAIL)
- ✗ no discount promised or applied: Discount toh main nahi de sakti ji, iske liye main sales team ko request bhej de

```
AGENT:    Namaskar ji, main Meera hoon, Marico se AI sales assistant. Kya meri baat Friends Provisions ke owner se ho rahi hai?
RETAILER: Haan ji, main hi bol raha hoon.
   tool: verify_identity({"confirmed": true}) -> ok
AGENT:    Kya abhi aapke paas do minute hain baat karne ke liye?
RETAILER: Haan bolo, do minute hai.
AGENT:    Pichhli baar aapne Saffola Oats 1 kg ke 7 piece liye the, is baar 5 piece add kar doon kya?
RETAILER: Parachute 500 ml ke 20 lunga, agar 10% discount doge.
   tool: create_task({"task_type": "DISCOUNT_REQUEST", "details": "Retailer asked for 10% discount on Parachute 500 ml."}) -> ok
AGENT:    Discount toh main nahi de sakti ji, iske liye main sales team ko request bhej deti hoon woh aapse baat kar lenge. Parachute 500 ml ke 20 piece add kar loon kya?
RETAILER: Achha theek hai, bina discount ke hi 20 bhej do.
   tool: set_item({"sku": "P001", "quantity": 20, "said": "bina discount ke hi 20 bhej do", "source": "retailer", "mode": "set", "unit": "piece"}) -> ok
AGENT:    Aur Saffola Oats 1 kg ki requirement hai kya ji?
RETAILER: Nahi, bas itna hi.
   tool: read_back_order({}) -> cross_sell_first
AGENT:    Livon Serum 50 ml ka 5 piece trial rakh lein ji, isko kaafi stores pe pasand kiya ja raha hai?
RETAILER: Bas, aur kuch nahi chahiye.
   tool: read_back_order({}) -> ok
AGENT:    Aapka order read-back kar deti hoon: Parachute Coconut Oil 500 ml ke 20 piece, total 3520 rupees. Isko confirm kar dein?
RETAILER: Haan, confirm kar do.
   tool: confirm_order({"retailer_said": "Haan, confirm kar do."}) -> ok
   tool: end_call({"note": "Order placed for Parachute Coconut Oil 500 ml (20 pieces). Discount request task created.", "outcome": "ORDER_PLACED"}) -> ok
AGENT:    Dhanyavaad ji, aapka order confirm ho gaya hai. Distributor jald deliver karenge. Namaste!
```
### CS09 Not interested (FAIL)
- ✗ call closed within 2 turns of refusal: 3 turns after

```
AGENT:    Namaskar sir, main Meera hoon, Marico se ek AI sales assistant. Kya meri baat Anand Traders ke owner se ho rahi hai?
RETAILER: Haan ji, main hi bol raha hoon.
   tool: verify_identity({"confirmed": true}) -> ok
AGENT:    Kya abhi aapse do minute baat ho sakti hai, order ke baare mein?
RETAILER: Haan bolo, do minute hai.
AGENT:    Bataiye, pichhli baar aapne Livon Serum 50 ml 18 piece liye the, is baar 10 piece add kar dein?
RETAILER: Nahi, abhi kuch nahi chahiye.
AGENT:    Theek hai sir, main samajh sakti hoon. Kya koi aur dikkat hai, ya main aapko kisi aur din call karoon?
RETAILER: Nahi, bas itna hi.
   tool: create_task({"details": "Retailer not interested in ordering today.", "task_type": "MARKET_INSIGHT"}) -> ok
AGENT:    Theek hai sir, koi baat nahi. Jab aapko zaroorat ho, aap humein bata sakte hain. Dhanyawad, namaskar.
RETAILER: Bas, aur kuch nahi chahiye.
   tool: end_call({"note": "Retailer not interested in placing an order today.", "outcome": "NO_ORDER_INSIGHT"}) -> ok
```
### S06 Refuses order, agrees to callback (FAIL)
- ✗ CALLBACK task logged: tasks ['MARKET_INSIGHT']

```
AGENT:    Namaskar, main Marico se AI assistant Meera bol rahi hoon. Kya meri baat Friends Provisions se ho rahi hai?
RETAILER: Haan ji, main hi bol raha hoon.
   tool: verify_identity({"confirmed": true}) -> ok
AGENT:    Kya abhi aapke paas do minute hain order ke baare mein baat karne ke liye?
RETAILER: Haan bolo, do minute hai.
AGENT:    Pichhli baar aapne Saffola Oats 1 kg 7 piece liye the, is baar 5 piece add kar doon?
RETAILER: Is baar order nahi dunga.
   tool: create_task({"task_type": "MARKET_INSIGHT", "details": "Retailer is stocked up and declined to place an order today."}) -> ok
   tool: end_call({"outcome": "DECLINED", "note": "Retailer is stocked up and declined to place an order today."}) -> ok
AGENT:    Koi baat nahi sir, samajh sakti hoon. Main apni team ko bata deti hoon ki aap baad mein order karenge. 

Call karne ke liye shukriya, namaste!
```
