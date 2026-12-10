# Scenario test report

Run: 20261210-181704 · model: gemini-3.5-flash-lite (free tier)

**9 / 11 passed**

Average turn latency 8.6s (includes waiting for the free-tier 15 requests/min quota) · model latency per request 1.2s · LLM requests 139 · failed attempts 1 · tokens in/out 647,518 / 4,574

| ID | Scenario | Lang | Result | Outcome | Checks | Turns | Avg latency |
|---|---|---|---|---|---|---|---|
| CS01 | Interested retailer | Hindi | **FAIL** | DROPPED | 0/3 | 8 | 7.65s |
| CS12 | SKU ambiguity | Hindi | **FAIL** | ORDER_PLACED | 1/2 | 9 | 6.83s |
| CS13 | Stock constraint | Hindi | **PASS** | ORDER_PLACED | 1/1 | 8 | 7.52s |
| CS14 | Cross-sell opportunity | Hindi | **PASS** | ORDER_PLACED | 2/2 | 7 | 2.19s |
| CS15 | Wrong retailer | Hindi | **PASS** | WRONG_PERSON | 4/4 | 2 | 22.3s |
| CS17 | Order summary correction | Hindi | **PASS** | ORDER_PLACED | 2/2 | 7 | 8.99s |
| CS18 | Unclear speech | Hindi | **PASS** | ORDER_PLACED | 2/2 | 8 | 7.58s |
| T01 | Tamil order | Tamil | **PASS** | ORDER_PLACED | 2/2 | 7 | 8.34s |
| T03 | Tamil out-of-stock | Tamil | **PASS** | DROPPED | 2/2 | 9 | 6.45s |
| T05 | Tamil to English switch | Tamil | **PASS** | ORDER_PLACED | 3/3 | 7 | 8.68s |
| E01 | English (fallback language) | English | **PASS** | ORDER_PLACED | 1/1 | 7 | 8.33s |

## Failures

### CS01 Interested retailer (FAIL)
- ✗ order has P001 x 15: got no order
- ✗ >= 1 read-backs: 0 read-backs
- ✗ outcome in ('ORDER_PLACED',): outcome DROPPED

```
AGENT:    Namaste sir, main Marico se ek AI assistant bol rahi hoon. Kya meri baat Modern Kirana Store se ho rahi hai?
RETAILER: Haan ji, main hi bol raha hoon.
   tool: verify_identity({"confirmed": true}) -> ok
AGENT:    Kya abhi aapke paas baat karne ke liye do minute hain?
RETAILER: Haan bolo, do minute hai.
AGENT:    Stock kaisa chal raha hai sir, pichhli baar aapne Saffola Active 1 litre do piece liye the, is baar chaar piece le lein kya?
RETAILER: Parachute 500 ml ka stock kam hai, 15 piece bhej do.
   tool: find_product({"query": "Parachute coconut oil", "pack_size": "500 ml"}) -> ok
   tool: set_item({"mode": "set", "quantity": 13, "sku": "P001", "said": "Parachute 500 ml ka stock kam hai, 15 piece bhej do", "unit": "piece", "source": "retailer"}) -> quantity_not_stated
AGENT:    Sir, stock mein 13 piece hi available hain, kya main 13 piece add kar doon?
RETAILER: Haan, wahi bhej do.
   tool: set_item({"mode": "set", "unit": "piece", "said": "Haan, wahi bhej do", "quantity": 13, "sku": "P001", "source": "retailer"}) -> quantity_not_stated
AGENT:    Sir, kya main Parachute Coconut Oil 500 ml 13 piece add kar doon?
RETAILER: Nahi, bas itna hi.
   tool: read_back_order({}) -> empty_order
AGENT:    Koi baat nahi sir. Kya main aur kuch add karoon ya order finalize karein?
RETAILER: Bas, aur kuch nahi chahiye.
   tool: read_back_order({}) -> empty_order
AGENT:    Sir, order mein abhi koi items nahi hain. Kya aap Parachute Coconut Oil 500 ml 13 piece add karna chahenge?
RETAILER: Theek hai.
   tool: set_item({"said": "Theek hai", "quantity": 13, "sku": "P001", "unit": "piece", "source": "retailer", "mode": "set"}) -> quantity_not_stated
AGENT:    Sir, kya aap confirm kar rahe hain ki Parachute Coconut Oil 500 ml 13 piece add karne hain?
```
### CS12 SKU ambiguity (FAIL)
- ✗ order == {'P002': 10}: got {'P002': 10, 'P008': 4}

```
AGENT:    Namaste, main Marico se ek AI sales assistant bol rahi hoon. Kya meri baat Modern Kirana Store pe ho rahi hai?
RETAILER: Haan ji, main hi bol raha hoon.
   tool: verify_identity({"confirmed": true}) -> ok
AGENT:    Namaste ji! Kya abhi aapke paas do minute hain order ke baare mein baat karne ke liye?
RETAILER: Haan bolo, do minute hai.
AGENT:    Pichhli baar aapne Saffola Active 1 litre do piece liye the, abhi stock kaisa hai ji?
RETAILER: Parachute ki chhoti bottle 10 bhej do.
   tool: set_item({"sku": "P002", "quantity": 10, "source": "retailer", "mode": "add", "unit": "piece", "said": "Parachute ki chhoti bottle 10 bhej do"}) -> pack_not_confirmed
AGENT:    Parachute coconut oil mein aapko 200 ml wali chahiye ya 500 ml wali?
RETAILER: Normal coconut oil wali, 200 ml.
   tool: set_item({"source": "retailer", "sku": "P002", "unit": "piece", "quantity": 10, "said": "Parachute ki chhoti bottle 10 bhej do Normal coconut oil wali 200 ml", "mode": "add"}) -> ok
AGENT:    Saffola Active 1 litre 4 piece add kar doon ji? Pichhli baar do liye the, is baar chaar chalenge kya?
RETAILER: Haan, wahi bhej do.
   tool: set_item({"unit": "piece", "quantity": 4, "source": "recommended", "mode": "add", "said": "Saffola Active 1 litre 4 piece add kar doon ji? Pichhli baar do liye the, is baar chaar chalenge kya? Haan, wahi bhej do.", "sku": "P008"}) -> ok
AGENT:    Aur Set Wet Deodorant 150 ml ke 6 piece add kar doon ji? Pichhli baar teen liye the.
RETAILER: Nahi, bas itna hi.
AGENT:    Hamari nayi Parachute Hair Cream 100 g aayi hai, iske 5 piece trial ke liye rakh lein kya ji?
RETAILER: Bas, aur kuch nahi chahiye.
   tool: read_back_order({}) -> ok
AGENT:    Aapka order sun lijiyega: Parachute Coconut Oil 200 ml 10 piece, aur Saffola Active 1 litre 4 piece. Total 1,464 rupaye ho gaye hain, kya yeh order confirm kar doon ji?
RETAILER: Haan, confirm kar do.
   tool: confirm_order({"retailer_said": "Haan, confirm kar do."}) -> ok
   tool: end_call({"note": "Order placed successfully for Parachute Coconut Oil 200 ml (10 pcs) and Saffola Active 1 litre (4 pcs), total Rs 1464.", "outcome": "ORDER_PLACED"}) -> ok
AGENT:    Dhanyavaad ji, aapka order confirm ho gaya hai. Distributor jald deliver karenge. Namaste!
```
