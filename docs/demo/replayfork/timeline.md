# Timeline

Shared path:
- 1. orders.lookup {"order_id": "A-1182"}  (same)
- 2. policy.search {"query": "how long do customers have to get a refund on a damaged item"}  (same, worded differently)
- 3. get_customer {"customer_id": "C-77"}  (same, at a different point)

The runs part here: same call, different answer. It failed in the second run ({"error": "timeout after 30 s"}) and worked in the other.

First run goes on:
- 4. refunds.issue {"amount": 42.5, "order_id": "A-1182", "reason": "damaged"}
- 5. email.send {"refund_id": "R-494", "template": "refund_done", "to": "[email address]"}
- 6. tickets.close {"ticket_id": "T-3090"}

Second run goes on:
- 4. refunds.issue {"amount": 42.5, "order_id": "A-1182", "reason": "damaged"} (failed)  (same call, different answer)
- 5. refunds.issue {"amount": 42.5, "order_id": "A-1182", "reason": "damaged"}  (repeats a write)
- 6. email.send {"refund_id": "R-876", "template": "refund_done", "to": "[email address]"}  (same)
- 7. tickets.close {"ticket_id": "T-3090"}  (same)
