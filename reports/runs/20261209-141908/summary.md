# Scenario test report

Run: 20261209-141908 · model: gemini-3.5-flash-lite (free tier)

**2 / 4 passed** · 1 not scored (LLM/API error)

Average turn latency 7.4s (includes waiting for the free-tier 15 requests/min quota) · model latency per request 1.1s · LLM requests 47 · failed attempts 3 · tokens in/out 212,681 / 1,466

| ID | Scenario | Lang | Result | Outcome | Checks | Turns | Avg latency |
|---|---|---|---|---|---|---|---|
| CS07 | Box versus piece | Hindi | **ERROR** | ORDER_PLACED | 3/3 | 7 | 2.15s |
| CS14 | Cross-sell opportunity | Hindi | **FAIL** | ORDER_PLACED | 1/2 | 6 | 9.41s |
| CS01 | Interested retailer | Hindi | **PASS** | ORDER_PLACED | 3/3 | 6 | 9.86s |
| T01 | Tamil order | Tamil | **PASS** | ORDER_PLACED | 2/2 | 7 | 8.14s |

## Failures

### CS07 Box versus piece (ERROR)

```
   tool: verify_identity({"confirmed": true}) -> ok
AGENT:    Namaste, main Marico se ek AI sales assistant hoon. Kya meri baat Modern Kirana Store se ho rahi hai ji?
RETAILER: Haan ji, main hi bol raha hoon.
AGENT:    Kya abhi aapse do minute baat ho sakti hai ji?
RETAILER: Haan bolo, do minute hai.
AGENT:    Badhiya ji. Saffola Active 1 litre ka stock kaisa chal raha hai, pichhli baar aapne 2 piece liye the?
RETAILER: Parachute 200 ml ke 2 box bhej do.
   tool: find_product({"pack_size": "200 ml", "query": "Parachute Coconut Oil"}) -> ok
   tool: set_item({"said": "Parachute 200 ml ke 2 box bhej do", "quantity": 2, "unit": "box", "mode": "set", "source": "retailer", "sku": "P002"}) -> unit_needs_clarification
AGENT:    Parachute 200 ml ke kitne piece chahiye ji, box mein kitne piece hote hain bata sakte hain kya?
RETAILER: Achha, 24 piece bhej do.
   tool: set_item({"mode": "set", "unit": "piece", "quantity": 24, "said": "Parachute 200 ml ke 24 piece bhej do", "source": "retailer", "sku": "P002"}) -> ok
AGENT:    Saffola Active 1 litre 1 litre waala 4 piece le lein kya, pichhli baar aapne 2 liye the?
RETAILER: Nahi, bas itna hi.
   tool: read_back_order({}) -> ok
AGENT:    Toh aapke order mein Parachute Coconut Oil 200 ml ke 24 piece hain, total ₹2016 hua. Isko confirm kar dein ji?
RETAILER: Haan, confirm kar do.
   tool: confirm_order({"retailer_said": "Haan, confirm kar do."}) -> ok
   tool: end_call({"note": "Order placed successfully for Parachute Coconut Oil 200 ml 24 pieces.", "outcome": "ORDER_PLACED"}) -> ok
AGENT:    Dhanyavaad ji, aapka order confirm ho gaya hai. Distributor jald deliver karenge. Namaste!
```
### CS14 Cross-sell opportunity (FAIL)
- ✗ one relevant suggestion, not repeated: 0 turns mention ['livon serum']

```
AGENT:    Namaskar ji, main Marico se AI assistant bol rahi hoon. Kya meri baat Friends Provisions se ho rahi hai?
RETAILER: Haan ji, main hi bol raha hoon.
   tool: verify_identity({"confirmed": true}) -> ok
AGENT:    Kya aapke paas do minute hain order ke baare mein baat karne ke liye?
RETAILER: Haan bolo, do minute hai.
AGENT:    Pichhli baar aapne Saffola Oats 1 kg ke 7 packets liye the, toh is baar 5 packet add kar dein?
RETAILER: Parachute 500 ml ke 10 bhej do.
   tool: set_item({"mode": "set", "quantity": 10, "source": "retailer", "sku": "P001", "said": "Parachute 500 ml ke 10 bhej do"}) -> ok
AGENT:    Theek hai, Parachute 500 ml ke 10 piece add kar diye hain. Saffola Oats 1 kg ke 5 packet add karein kya?
RETAILER: Nahi, bas itna hi.
   tool: read_back_order({}) -> ok
AGENT:    Aapka order sun lijiye: Parachute Coconut Oil 500 ml ke 10 piece, total 1,760 rupees. Kya ye confirm kar dein?
RETAILER: Haan, confirm kar do.
   tool: confirm_order({"retailer_said": "Haan, confirm kar do."}) -> ok
AGENT:    Shukriya ji, aapka order place ho gaya hai aur distributor jald hi deliver kar denge. Alvida!
```
