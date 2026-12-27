# Twiggy & Genie — AI-Native Food Ordering Platform

Twiggy is a full-stack food delivery platform across **6 Indian cities** (`Bengaluru`, `Chennai`, `Delhi`, `Hyderabad`, `Mumbai`, `Pune`) built around three tightly integrated pieces:

1. **Twiggy Commerce Backend** (`FastAPI` + `SQLAlchemy 2.x`, PostgreSQL or SQLite fallback) — seeded from the 120-restaurant, 3,000-dish dataset with Haversine delivery ETAs, deterministic safety guardrails, carts, orders, and a live lifecycle simulator (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`).
2. **Twiggy Remote MCP Server** (`/mcp`, stateless Streamable HTTP, JSON-RPC 2.0) — authenticated per user via Bearer tokens and exposing the 8 required typed ordering tools for Claude Desktop, Cursor, MCP Inspector, OpenAI, or any MCP-compatible assistant.
3. **Genie Web App** (`Next.js 15`, `React 19`, `Tailwind CSS`) — streaming chat with collapsible tool-call traces, live cart panel, live order tracking SSE, plus bonus features (**Voice ordering**, **Hinglish**, **shared-link Group Orders**, and **Time/Weather/Festival suggestions**).

---

## Feature Status

| ID | Feature | Status |
| :--- | :--- | :--- |
| **M1** | Auth & Profile (signup/login, diet, allergens, city, address, budget) | ✅ Complete |
| **M2** | Commerce API (search, filters, Haversine ETA, menus, carts, 5-stage simulator, closed-venue block) | ✅ Complete |
| **M3** | Remote MCP Server (`/mcp`, Streamable HTTP, Bearer auth, 8 typed tools, confirmation gate) | ✅ Complete |
| **M4** | Genie Agent (multi-turn, clarifying Q, preview & next-turn confirmation) | ✅ Complete |
| **M5** | Code-Level Guardrails (allergens, diet, closed venues, `> ₹2,000` double confirm, sanitizer, scope check) | ✅ Complete |
| **M6** | Automated Eval Harness (30/30 passed, 0 violations) | ✅ Complete |
| **G1** | Streaming replies with collapsible tool-call traces | ✅ Complete |
| **G2** | Preference memory from past orders | ✅ Complete |
| **G3** | Live order tracking pushed into chat (SSE + `Last-Event-ID`) | ✅ Complete |
| **Bonus 1** | Voice ordering (`en-IN` / `hi-IN`, female Indian TTS, barge-in; Chrome Web Speech API MVP) | ✅ Complete |
| **Bonus 2** | Hinglish & Devanagari Hindi ordering/confirmations | ✅ Complete |
| **Bonus 3** | Group orders via shared link (`/group/[shareCode]`, guest join, SSE sync, host checkout) | ✅ Complete |
| **Bonus 4** | Time-of-day (IST), Open-Meteo weather, & static Indian festival suggestions | ✅ Complete |
| **Cloud STT/TTS** | Server-side `/api/voice/transcribe` & `/synthesize` proxy (returns `501` without cloud keys) | ⏸ Stubbed (MVP uses browser Web Speech) |

## Test Logins & Automated Eval Access

- **Web App (manual testing):** Sign up directly at `/login` on the live site (https://twiggy-genie-pi-ecru.vercel.app/login) or locally at `http://localhost:3000/login` — each user gets an isolated cart, order history, diet, allergens, city, and budget. *(No hardcoded shared admin password is stored in the public repo for security.)*
- **Automated / MCP testing:** Use `POST /api/eval/token` (documented below) to mint a fresh, isolated user and Bearer token with any diet/allergen/city/budget profile.
- **Live Backend:** `https://twiggy-backend-0bln.onrender.com` *(check `/health` first to wake Render's free tier if sleeping)*.
- **Env Templates:** See [`backend/.env.example`](backend/.env.example) and [`frontend/.env.local.example`](frontend/.env.local.example).

## Architecture Overview

```mermaid
flowchart LR
    U[User / Browser] --> UI[Genie Web UI<br/>Next.js 15 :3000]
    C[External MCP Client<br/>Inspector / Claude / Cursor / OpenAI] -->|Streamable HTTP POST /mcp<br/>Authorization: Bearer| MCP[Mod 06 MCP Server]
    UI -->|SSE POST /api/chat| GENIE[Mod 07 Genie Runtime]
    UI -->|REST + SSE| API[FastAPI Backend :8000]
    GENIE --> MCP
    MCP --> AUTH[Mod 01 Auth & Profile]
    MCP --> CAT[Mod 02 Catalog & Seeder]
    MCP --> GRD[Mod 03 Guardrails & Sanitizer]
    MCP --> CART[Mod 04 Cart & Order Core]
    CART --> SIM[Mod 05 Order Simulator & SSE]
    API --> GRP[Mod 11 Group Orders]
    GRP --> GRD
    GRP --> CART
    UI -.->|Web Speech API en-IN / hi-IN| VOICE[Mod 10 Voice Adapter]
```

### Feature Coverage
- **Mandatory (M1–M6)**
  - **M1 Auth & Profile:** Signup/login/logout, Argon2id password hashing, SHA-256 hashed Bearer tokens, LRU token cache, rate limiting, per-user diet (`veg`, `jain`, `eggetarian`, `nonveg`), allergens, city, address, and default budget.
  - **M2 Commerce API:** Batched search (cuisine, diet/veg, price, rating, spice, ETA = prep + Haversine travel), menus, single-restaurant carts, closed-restaurant blocking, and simulated order lifecycle (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`).
  - **M3 MCP Server (`/mcp`):** Stateless Streamable HTTP endpoint (`POST /mcp`; `GET`/`DELETE` return `405`) with 8 typed tools, per-user Bearer auth, and strict `preview_order` → `confirmation_id` enforcement before `place_order`.
  - **M4 Genie Agent:** Multi-turn ordering over the exact same 8 MCP tools (`"make it two"`, `"swap X for Y"`), asks at most one clarifying question on ambiguous requests, always previews before placing, and waits for explicit next-turn confirmation.
  - **M5 Code-Level Guardrails:** Deterministic diet matrix, allergen blocker (including implicit `egg` check), closed-restaurant blocker, `> ₹2,000` second-confirmation gate, linear-time prompt-injection sanitizer for merchant descriptions, and a food-only scope guardrail (code pre-check + `[SCOPE_POLICY]`).
  - **M6 Evals:** Automated ground-truth runner (`backend/evals/runner.py`) reporting task success, constraint violations, tool calls, latency, and cost (results below).
- **Good to Have (G1–G3)**
  - **G1:** Streaming replies with collapsible tool-call trace cards.
  - **G2:** Preference memory from past order history.
  - **G3:** Live order tracking pushed into chat and sidebar via SSE with `Last-Event-ID` replay.
- **Bonus**
  - **Voice Ordering (Mod 10):** Client-side Web Speech API (`en-IN` / `hi-IN`) with barge-in, Devanagari Hindi confirmation support, and automatic female Indian TTS voice selection. *(Use Chrome on `http://localhost:3000` or HTTPS; Brave blocks browser Web Speech.)*
  - **Hinglish:** Mirrors natural Hinglish while translating constraints into canonical English MCP arguments (`teekha`, `meetha`, `bina pyaaz lahsun`, `300 ke andar`, `kardo`, `haan`, etc.).
  - **Group Orders (Mod 11):** Shared link (`/group/[shareCode]`) with guest join, per-participant `Mod 03` guardrails, live SSE cart sync, and host-only checkout.
  - **Contextual Suggestions:** Time-of-day meal slot (IST), cached Open-Meteo weather (1.5 s timeout), and static Indian festival calendar hints.

---

## Repository Structure

```text
TwiggyCodebase/
├── backend/
│   ├── app/
│   │   ├── core/                        # config, clock, errors, database
│   │   ├── modules/
│   │   │   ├── auth_and_profile/        # Mod 01
│   │   │   ├── catalog_and_seeder/      # Mod 02
│   │   │   ├── guardrails_and_sanitization/ # Mod 03
│   │   │   ├── cart_and_order_core/     # Mod 04
│   │   │   ├── order_simulator_and_events/  # Mod 05
│   │   │   ├── twiggy_mcp_server/       # Mod 06 (/mcp)
│   │   │   ├── genie_agent_runtime/     # Mod 07 (/api/chat)
│   │   │   ├── voice_gateway/           # Mod 10
│   │   │   └── group_orders/            # Mod 11 (/api/groups)
│   │   └── main.py
│   ├── evals/
│   │   ├── runner.py                    # Mod 09 M6 Eval Harness
│   │   ├── results.json
│   │   └── results.md
│   ├── tests/                           # 48+ pytest unit & integration tests
│   └── requirements.txt
└── frontend/
    ├── src/app/                         # /, /login, /profile, /group/[shareCode]
    ├── src/components/                  # AppHeader, CartSidebar, ToolTraceCard, OrderStepperCard
    └── src/lib/                         # api.ts, types.ts, voice.ts
```

---

## Quickstart (Local Development)

### 1. Backend (`:8000`)

```powershell
cd TwiggyCodebase\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Create `backend/.env` (see `backend/.env.example`):

```env
DATABASE_URL=sqlite:///./twiggy.db
# For production PostgreSQL (Neon/Supabase):
# DATABASE_URL=postgresql://USER:PASSWORD@HOST/DB?sslmode=require

LLM_PROVIDER=gemini          # gemini | groq | openrouter
GEMINI_API_KEY=your_key_here
# LLM_MODEL=gemini-3.5-flash-lite

AUTO_SEED_CATALOG=true
WEATHER_ENABLED=true
SIMULATOR_STEP_MS=8000
CORS_ORIGINS=http://localhost:3000
```

Start the API server:

```powershell
.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

Verify health: `GET http://localhost:8000/health` → `{"status":"ok"}`.

### 2. Frontend (`:3000`)

```powershell
cd TwiggyCodebase\frontend
npm install
```

Create `frontend/.env.local`:

```env
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
```

Start the web app:

```powershell
npm run dev
```

Open `http://localhost:3000` in **Google Chrome** (recommended for voice ordering).

*(For LAN / phone testing of Group Orders on the same Wi-Fi, set both `.env` files to your machine's LAN IP, add it to `CORS_ORIGINS`, restart `uvicorn` with `--host 0.0.0.0`, and restart `npm run dev`.)*

---

## Required Test Token Contract (`POST /api/eval/token`)

Create a fresh, isolated user with a custom profile and receive a Bearer token usable for both the REST API and `/mcp`:

**Request**

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

**PowerShell**

```powershell
$token = (Invoke-RestMethod -Method Post -Uri "http://localhost:8000/api/eval/token" `
  -ContentType "application/json" `
  -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}').token
Write-Output $token
```

**Response (`201 Created`)**

```json
{
  "token": "twg_eval_..."
}
```

Supported values:
- `diet`: `"veg"` | `"jain"` | `"eggetarian"` | `"nonveg"`
- `allergens`: array of strings (e.g., `["peanut", "dairy", "gluten", "egg", "shellfish", "soy", "tree_nut"]`)
- `city`: `"Bengaluru"` | `"Chennai"` | `"Delhi"` | `"Hyderabad"` | `"Mumbai"` | `"Pune"`
- `budget`: positive integer (INR)

---

## Connecting to the MCP Server (`/mcp`)

- **Endpoint:** `POST http://localhost:8000/mcp` (or `https://<your-host>/mcp`)
- **Transport:** Stateless Streamable HTTP (JSON-RPC 2.0)
- **Auth Header:** `Authorization: Bearer <token>`
- **Exposed Tools (8):**
  1. `search_restaurants`
  2. `get_menu`
  3. `add_to_cart`
  4. `view_cart`
  5. `preview_order` *(returns a 10-min `confirmation_id` bound to a SHA-256 `cart_hash`)*
  6. `place_order` *(requires valid, unexpired `confirmation_id`; enforces second confirm above ₹2,000)*
  7. `track_order`
  8. `cancel_order`

### MCP Inspector (Local)

```powershell
npx @modelcontextprotocol/inspector
```

1. **Transport Type:** `Streamable HTTP`
2. **URL:** `http://localhost:8000/mcp`
3. **Auth:** Bearer token from `POST /api/eval/token`
4. Click **Connect → Tools → List Tools**

### Claude Desktop / Cursor Config

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "https://<your-public-host>/mcp",
      "headers": {
        "Authorization": "Bearer <your-eval-token>"
      }
    }
  }
}
```

*(For local testing from remote cloud clients like ChatGPT / OpenAI Responses API, expose port `8000` over HTTPS with `cloudflared tunnel --url http://localhost:8000`.)*

---

## Safety & Guardrails (Enforced in Code)

| Guardrail | Enforcement |
| :--- | :--- |
| Allergen safety | Deterministic check in `Mod 03` (blocks explicit allergens + implicit `egg` for `veg_type == "egg"`) |
| Diet compliance | 4×3×2 diet matrix (`jain`, `veg`, `eggetarian`, `nonveg`) in `Mod 03` |
| Closed restaurants | Blocked in both `add_to_cart` and `preview_order` / `place_order` |
| Preview before order | `place_order` requires an unexpired `confirmation_id` from `preview_order` matching current `cart_hash`; Genie also enforces a server-side turn lock |
| High-value orders (`> ₹2,000`) | Requires a **second explicit confirmation** before `place_order` succeeds |
| Merchant prompt injections | Linear-time sanitizer strips command-like strings and wraps merchant text as `untrusted_merchant_note` |
| Food-only scope | Deterministic off-topic pre-check (0 LLM tokens) + `[SCOPE_POLICY]` in system prompt |

---

## M6 Evaluation Results

Run live end-to-end against `intents.json` (30 intents, `gemini-3.5-flash-lite`, rate-limit paced with `--delay-ms 4500`):

| Metric | Value |
| :--- | :--- |
| Intents Run | **30** |
| Passed | **30 (100.0%)** |
| Constraint Violations | **0** |
| Avg Tool Calls / Intent | **2.87** |
| P50 Latency | **8,341 ms** |
| P95 Latency | **38,890 ms** |
| Total / Avg Cost (USD) | **$0.10184 / $0.003395** |

Raw outputs are committed at [`backend/evals/results.md`](backend/evals/results.md) and [`backend/evals/results.json`](backend/evals/results.json).

### Re-running the Eval Harness

```powershell
cd TwiggyCodebase\backend
.\.venv\Scripts\python.exe -m evals.runner `
  --base-url http://127.0.0.1:8000 `
  --intents "..\..\1797832421911-twiggy_genie_v1\twiggy_genie_v1\intents.json" `
  --dishes "..\..\1797832421911-twiggy_genie_v1\twiggy_genie_v1\dishes.json" `
  --limit 30 `
  --delay-ms 4500 `
  --out-json evals/results.json `
  --out-md evals/results.md
```

---

## Free-Tier Cloud Deployment

The entire stack is designed to deploy at **\$0/month (no credit card required)**:

| Layer | Platform | Plan | Key Config |
| :--- | :--- | :--- | :--- |
| **PostgreSQL DB** | **Neon** *(or Supabase)* | Free | Serverless Postgres storing users, carts, orders, group orders, and the seeded 120-restaurant / 3,000-dish catalog. |
| **Backend & `/mcp`** | **Render** *(Web Service)* | Free | Blueprint included at [`render.yaml`](render.yaml). Auto-seeds from bundled `backend/data/*.json` on startup when `AUTO_SEED_CATALOG=true`. |
| **Frontend (Genie UI)** | **Vercel** *(Hobby)* | Free | Root directory: `frontend`. Set `NEXT_PUBLIC_API_BASE_URL` to your live Render URL. |

> **Free-Tier Sleep & Cold Start Notice (Render):**
> - **Sleep:** On Render's free plan, the backend Web Service **automatically spins down (sleeps) after ~15 minutes of inactivity**.
> - **Cold Start:** The **very first request** after sleeping (whether loading `/login`, calling `POST /api/eval/token`, or hitting `POST /mcp`) takes **~30–50 seconds** while the container wakes up and reconnects to PostgreSQL. Subsequent requests respond normally until the next idle window.
> - **Tip for Evaluators / Demos:** Hit `GET https://<render-url>/health` once before running automated tests or opening the app to warm up the backend.

### Required Environment Variables

**Render (Backend):**
- `DATABASE_URL` — Neon/Supabase PostgreSQL connection string (`postgresql://...?sslmode=require`)
- `LLM_PROVIDER` — `gemini` *(or `groq` / `openrouter`)*
- `GEMINI_API_KEY` — your LLM API key
- `AUTO_SEED_CATALOG` — `"true"` *(idempotently seeds from `backend/data/restaurants.json` and `backend/data/dishes.json`)*
- `CORS_ORIGINS` — your Vercel frontend URL (e.g., `https://twiggy-genie.vercel.app`)

**Vercel (Frontend):**
- `NEXT_PUBLIC_API_BASE_URL` — your live Render backend URL (e.g., `https://twiggy-backend.onrender.com`)

---

## Running Tests

```powershell
# Backend unit & integration tests
cd TwiggyCodebase\backend
.\.venv\Scripts\python.exe -m pytest -q

# Frontend type-check & production build
cd TwiggyCodebase\frontend
npx tsc --noEmit
npm run build
```

---

## AI Usage Log

This project was built with **Google Antigravity** (agentic AI coding assistant) under human architectural direction and review:

- **Architecture & Planning:** Synthesized HLD (`twiggy.pdf`) and module-wise LLD specs (`Mod 01`–`Mod 11`), defining strict plug-and-play contracts before writing code.
- **Code Generation:** Scaffolded FastAPI backend modules (`Mod 01`–`Mod 11`), SQLAlchemy dual Postgres/SQLite models, Next.js 15 frontend views/components, `evals/runner.py`, and `pytest` suites.
- **Debugging & Hardening:** Diagnosed and fixed Gemini 3.5 OpenAI-compat `extra_content` (`thought_signature`) forwarding, `place_order` confirmation turn-lock edge cases, Devanagari/Hinglish voice confirmations, food-only scope guardrails, `psycopg[binary]` & Neon `-pooler` compatibility, and CORS trailing-slash normalization.
- **Verification:** Ran 47+ `pytest` tests, `tsc --noEmit` / `next build` (upgraded to `next@15.5.31` for `CVE-2025-66478`), live MCP Inspector / JSON-RPC verification, and the 30-intent M6 eval run against `gemini-3.5-flash-lite`.
- **Runtime LLM in App:** Genie uses `gemini-3.5-flash-lite` (configurable via `LLM_PROVIDER` for `gemini`, `groq`, or `openrouter`) strictly through the 8 code-guarded MCP tools.

---

## License

Built for the Twiggy Genie 2026 engineering challenge.
