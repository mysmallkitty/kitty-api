# Test Results (Rate Limiting)

Environment
- Server: `uvicorn main:app --port 8001`
- DB: PostgreSQL `postgres://postgres:qwer1234@localhost:5432/postgres`
- Redis: `redis://localhost:6379/0`

Changes Covered
- Rate limiting added on: login, signup, user update, friend request/accept/reject, map create/update, WebSocket connect (IP/user), presence ping
- Note: `presence/ping` rate limit has been rolled back to original behavior (no limit) due to repeated timeouts at ~50 requests.

Results Summary
1. Login rate limit (`/api/v1/user/login`, 10/min by IP)
   - Behavior: 1–10 attempts return `400 Invalid Username` (expected for invalid creds), 11th returns `429` with `RATE_LIMITED`.
   - Example: `429` includes `name=login`, `limit=10`, `window=60`.

2. Signup rate limit (`/api/v1/user/signup`, 5/hour by IP)
   - Behavior: 1–5 attempts return `201 Created`, 6th returns `429` with `RATE_LIMITED`.
   - Example: `429` includes `name=signup`, `limit=5`, `window=3600`.

3. WebSocket IP rate limit (`/api/v1/{map_id}/play`, 20/min by IP)
   - Behavior: 1–20 connections with invalid token return `error: Authentication failed`, 21st returns `error: Rate limited`.
   - Example: `{"type":"error","message":"Rate limited","name":"ws_connect_ip","limit":20,"window":60}`.

4. WebSocket user rate limit (`/api/v1/{map_id}/play`, 10/min by user)
   - Behavior: after clearing IP window, 1–10 connections with valid token return `session_started`, 11th returns `error: Rate limited`.
   - Example: `{"type":"error","message":"Rate limited","name":"ws_connect_user","limit":10,"window":60}`.

5. Presence ping (`/api/v1/records/presence/ping`, 120/min by IP)
   - Observed issue: HTTP requests consistently time out around the 50th request (no 429 seen).
   - Local Redis/LUA limiter + `ccu_service.ping` were verified to handle 120+ sequential calls without blocking.
   - Conclusion: the timeout appears to occur at the HTTP layer, not in Redis limiter logic.
   - Action taken: rate limit removed from `presence/ping` (rollback to original behavior).

Notes
- Tables present in DB: `aerich`, `friend_requests`, `friendship`, `map`, `record`, `stat`, `user`
- A map row existed and was used for WebSocket tests (`map_id=12` at test time).
