# Incident timeline

**Best-supported explanation: CHG-2041; orders-api; lower db pool size from 40 to 4; deploy**

- Clock in orders-api.log was 253 seconds fast (from 260 shared request IDs)

| Time (UTC) | What | Times seen | Where |
|---|---|---|---|
| 07:40:00 | CHG-2038; website; update footer text; deploy | 1 | changes.csv:2 |
| 09:00:17 | disk usage at 70% on backup-1 | 24 | postgres.log:2 |
| 10:26:00 | CHG-2041; orders-api; lower db pool size from 40 to 4; deploy | 1 | changes.csv:3 |
| 10:30:15 | checkout failed: upstream orders-api timed out req=e0f8c110fb | 43 | gateway.log:151 |
| 10:30:15 | could not get a connection from the db pool within 5000 ms req=e0f8c110fb | 43 | orders-api.log:151 |
| 10:37:00 | Sam: two customers say checkout just spins | 1 | support-notes.md:4 |
| 10:42:00 | Priya: gateway looks healthy, orders-api is slow | 1 | support-notes.md:5 |
| 11:01:00 | Priya: rolled back CHG-2041, orders-api db pool size is 40 again | 1 | support-notes.md:6 |
| 11:13:00 | No new errors for ten minutes, watching | 1 | support-notes.md:7 |

## Possible explanations

1. CHG-2041; orders-api; lower db pool size from 40 to 4; deploy (changes.csv:3)
   - For: It came 4 minutes before the first error [changes.csv:3]
   - For: It and the errors both mention orders-api, orders, pool [gateway.log:151]
   - For: Errors stopped within 12 seconds of it being undone [support-notes.md:6]
2. CHG-2038; website; update footer text; deploy (changes.csv:2)
   - Against: It came 2.8 hours before the first error, which is a long gap [changes.csv:2]
   - Against: It doesn't mention anything the failing lines mention [gateway.log:151]
3. disk usage at 70% on backup-1 (postgres.log:2)
   - Against: It was already happening 90 minutes before the errors, 4 times, without trouble [postgres.log:2]
   - Against: It doesn't mention anything the failing lines mention [gateway.log:151]
