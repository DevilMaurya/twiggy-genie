# Twiggy & Genie — System Architecture

This document describes the modular, plug-and-play architecture of **Twiggy** (Commerce Backend + Remote Streamable HTTP MCP Server) and **Genie** (Streaming Web Agent), including security guardrails, data model, runtime flows, and live free-tier cloud deployment.

---

## 1. High-Level System Architecture

```mermaid
flowchart TB
    subgraph Clients["Clients"]
        WEB["Genie Web App (Next.js 15 / React 19)<br/>Vercel: twiggy-genie-pi-ecru.vercel.app"]
        EXT["External MCP Clients<br/>(MCP Inspector, Claude Desktop, Cursor, OpenAI)"]
        VOICE["Browser Web Speech API<br/>(en-IN / hi-IN STT + Female Indian TTS)"]
    end

    subgraph Backend["Twiggy FastAPI Backend (Render Free Web Service)"]
        CORS["CORS Middleware<br/>(trailing-slash normalized)"]
        MOD01["Mod 01: Auth & Profile<br/>/api/auth/*, /api/profile, /api/eval/token"]
        MOD06["Mod 06: MCP Server<br/>POST /mcp (Streamable HTTP, JSON-RPC 2.0)"]
        MOD07["Mod 07: Genie Agent Runtime<br/>POST /api/chat (SSE), /api/suggestions/context"]
        MOD02["Mod 02: Catalog & Seeder<br/>/api/restaurants, Haversine ETA"]
        MOD03["Mod 03: Guardrails & Sanitization<br/>Diet Matrix, Allergens, Prompt Sanitizer"]
        MOD04["Mod 04: Cart & Order Core<br/>/api/cart, /api/orders, preview/place"]
        MOD05["Mod 05: Order Simulator & Events<br/>GET /api/orders/{id}/stream (SSE)"]
        MOD10["Mod 10: Voice Gateway<br/>format_for_speech + optional cloud proxy"]
        MOD11["Mod 11: Group Orders<br/>/api/groups/* + SSE cart sync"]
    end

    subgraph External["Data & External Services"]
        DB[("PostgreSQL (Neon)<br/>SQLite fallback in local dev")]
        LLM["OpenAI-Compatible LLM<br/>(Gemini 3.5 Flash-Lite / Groq / OpenRouter)"]
        METEO["Open-Meteo Weather API<br/>(1.5 s timeout, cached)"]
    end

    VOICE -.-> WEB
    WEB -->|REST + fetch SSE| CORS
    EXT -->|POST /mcp + Bearer token| CORS
    CORS --> MOD01
    CORS --> MOD06
    CORS --> MOD07
    CORS --> MOD02
    CORS --> MOD04
    CORS --> MOD05
    CORS --> MOD10
    CORS --> MOD11

    MOD07 -->|Calls same 8 typed tools| MOD06
    MOD07 --> LLM
    MOD07 --> METEO
    MOD06 --> MOD01
    MOD06 --> MOD02
    MOD06 --> MOD03
    MOD06 --> MOD04
    MOD04 --> MOD05
    MOD11 --> MOD03
    MOD11 --> MOD04

    MOD01 --> DB
    MOD02 --> DB
    MOD04 --> DB
    MOD05 --> DB
    MOD07 --> DB
    MOD11 --> DB
```

---

## 2. Module Inventory

Every backend subsystem lives under `backend/app/modules/<module_name>/` with clean typed boundaries so modules can be developed, tested, and mocked independently:

| Module | Path | Responsibility | Key Interfaces |
| :--- | :--- | :--- | :--- |
| **Mod 01** | `auth_and_profile/` | Signup, login, logout, profile updates, and automated eval user provisioning. Argon2id password hashing, SHA-256 hashed tokens, LRU auth cache with clock-aware expiry, and sliding-window rate limiter. | `POST /api/eval/token`, `/api/auth/*`, `GET`/`PUT /api/profile` |
| **Mod 02** | `catalog_and_seeder/` | Idempotent seeding from `backend/data/restaurants.json` (120 restaurants) & `dishes.json` (3,000 dishes). 2-query batched search, fuzzy fallback (`exact_match=False`), and Haversine ETA (`prep_minutes + travel_time`). | `GET /api/restaurants`, `CatalogService.search()`, `get_menu()` |
| **Mod 03** | `guardrails_and_sanitization/` | Pure deterministic safety engine: 4×3×2 diet matrix (`jain`, `veg`, `eggetarian`, `nonveg`), allergen blocker (+ implicit `egg` check for `veg_type == "egg"`), closed-restaurant blocker, `> ₹2,000` gate, and linear-time prompt-injection sanitizer (`untrusted_merchant_note`). | `GuardrailService.validate_dish()`, `sanitize_merchant_text()` |
| **Mod 04** | `cart_and_order_core/` | Single-restaurant carts, `preview_order` (10-min `confirmation_id` bound to SHA-256 `cart_hash`), atomic compare-and-set `place_order`, state-gated `cancel_order`, past-order summaries (G2), and V2 `replace_cart_with_items` hook for Mod 11. | `/api/cart/*`, `/api/orders/*`, `ICartOrderService` |
| **Mod 05** | `order_simulator_and_events/` | Background lifecycle progression (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`) with optimistic SQL ticks, boot recovery sweeper, and `Last-Event-ID` SSE replay. | `GET /api/orders/{id}/stream` |
| **Mod 06** | `twiggy_mcp_server/` | Stateless Streamable HTTP MCP server (`POST /mcp`; `GET`/`DELETE` return `405`). Enforces Bearer auth and exposes the exact 8 typed tools with structured error responses (`isError: true`). | `POST /mcp` (`initialize`, `ping`, `tools/list`, `tools/call`) |
| **Mod 07** | `genie_agent_runtime/` | Multi-turn agent runtime powered exclusively by `Mod 06` MCP tools. Runs blocking LLM/weather calls off the event loop via `asyncio.to_thread`, preserves Gemini `extra_content` (`thought_signature`) across tool loops, enforces server-side confirmation turn-locking, food-only scope pre-checks, Hinglish & Devanagari Hindi handling, and IST/weather/festival context hints. | `POST /api/chat` (SSE), `GET /api/chat/sessions/{id}`, `GET /api/suggestions/context` |
| **Mod 08** | `frontend/` | Next.js 15 App Router web app: split-pane Genie workspace (streaming chat, collapsible tool traces, inline order stepper, suggestion chips), live cart sidebar, auth/profile pages, and shared-link group order UI. | `/`, `/login`, `/profile`, `/group/[shareCode]` |
| **Mod 09** | `backend/evals/runner.py` | End-to-end automated evaluation harness auditing `intents.json` expectations (diet, allergens, closed restaurants, prompt injections, clarification, tool error handling, rate-limit pacing). | `python -m evals.runner` → `evals/results.{json,md}` |
| **Mod 10** | `voice_gateway/` + `frontend/src/lib/voice.ts` | Browser Web Speech API adapter (`en-IN` / `hi-IN`) with barge-in, `onend` recovery, and automatic female Indian TTS voice selector (`Neerja`, `Heera`, `Swara`, `Veena`, `Lekha`, `Google हिन्दी`, etc.). Backend proxy endpoints return `501 VOICE_NOT_SUPPORTED` when cloud STT/TTS keys are unset. | `WebSpeechVoiceAdapter`, `/api/voice/*` |
| **Mod 11** | `group_orders/` | Shared-link collaborative ordering (`/group/[shareCode]`) with guest join, per-contributor `Mod 03` guardrails, live SSE cart sync, and host-only checkout via `Mod 04.replace_cart_with_items`. | `/api/groups/*`, `GET /api/groups/{shareCode}/stream` |

---

## 3. Core Order & Confirmation Flow (Sequence)

```mermaid
sequenceDiagram
    participant U as User (Web / Voice / MCP Client)
    participant G as Genie Runtime (Mod 07)
    participant M as MCP Server (Mod 06)
    participant C as Guardrails (Mod 03)
    participant O as Cart & Order Core (Mod 04)
    participant S as Order Simulator (Mod 05)

    U->>G: "order something spicy veg under ₹300, no peanuts"
    G->>M: search_restaurants(city, max_price=300, min_spice=3)
    M-->>G: sanitized restaurants + matching dishes
    G->>M: add_to_cart(dish_id, quantity=1)
    M->>C: validate_dish(user_profile, dish, restaurant)
    C-->>M: PASS (diet, allergen, is_open)
    M->>O: mutate cart
    O-->>G: cart_sync SSE event
    G->>M: preview_order()
    M->>O: create confirmation_id (10m TTL + SHA-256 cart_hash)
    O-->>G: preview + confirmation_id
    G-->>U: Show itemized preview & ask for confirmation (Turn 1 lock)

    U->>G: "yes" / "haan" / "kardo" / "हाँ"
    G->>M: place_order(confirmation_id)
    alt total > ₹2,000 and not yet confirmed twice
        M-->>G: isError: HIGH_VALUE_CONFIRMATION_REQUIRED
        G-->>U: Ask for second explicit confirmation
    else valid confirmation_id & matching cart_hash
        M->>O: atomic place_order (status = PLACED)
        O->>S: schedule lifecycle ticks
        O-->>G: order_id, status = PLACED
        G-->>U: order_placed SSE + live order status stream
    end
```

---

## 4. Defense-in-Depth Safety Model

All safety rules are enforced **deterministically in backend code**, never solely in prompts:

1. **Food-Only Scope Guardrail** — `is_clearly_off_topic()` blocks blatantly non-food queries (coding, math, trivia, essays, finance/medical/legal advice) before calling the LLM (`0` tokens / `0` tool calls), reinforced by `[SCOPE_POLICY]` in the system prompt.
2. **Diet & Allergen Enforcement (`Mod 03`)** — Evaluated on every `add_to_cart` and group-item mutation using the authenticated user's (or group participant's) DB profile; never trusts caller-supplied diet overrides.
3. **Closed-Restaurant Protection** — Open/closed status is checked at both cart addition and order placement.
4. **Preview-Before-Order & Turn Lock** — `place_order` rejects missing, expired, reused, or hash-mismatched `confirmation_id` values (`CONFIRMATION_INVALID_OR_EXPIRED`). Genie additionally blocks same-turn `preview_order` → `place_order` execution and requires explicit next-turn confirmation (English, Hinglish, or Devanagari Hindi).
5. **High-Value Double Confirmation (`> ₹2,000`)** — Orders exceeding ₹2,000 require a second explicit confirmation turn.
6. **Prompt-Injection Isolation** — Catalog descriptions are sanitized in linear time and passed to the LLM strictly inside `untrusted_merchant_note` fields.
7. **Auth & Token Isolation** — Frontend SSE streams use `fetch`-based streaming (`streamSSE`) so `Authorization: Bearer` headers are never placed in query strings.

---

## 5. Data Storage Strategy

- **Dual-Database Portability:** Uses SQLAlchemy 2.x with `String(36)` UUID primary keys and portable `JSON` columns (for allergens, tool traces, and metrics).
  - **Local dev & tests:** `sqlite:///./twiggy.db` (WAL mode + `busy_timeout=5000` for concurrency).
  - **Production:** Managed PostgreSQL (`Neon`), with automatic `postgres://` → `postgresql://` normalization and pooled-endpoint handling (skips startup `statement_timeout` option on `-pooler` / PgBouncer URLs).
- **Idempotent Seeding:** On startup with `AUTO_SEED_CATALOG=true`, `CatalogSeeder` merges `backend/data/restaurants.json` and `backend/data/dishes.json` safely without duplicating rows.

---

## 6. Live Deployment Topology (Free Tier)

| Component | Platform | Production URL | Operational Notes |
| :--- | :--- | :--- | :--- |
| **Frontend** | Vercel (Hobby) | `https://twiggy-genie-pi-ecru.vercel.app` | Next.js 15.5.31 static + dynamic App Router |
| **Backend & MCP** | Render (Free Web Service) | `https://twiggy-backend-0bln.onrender.com` | Sleeps after **~15 min idle**; first wake request has a **~30–50 s cold start** |
| **Database** | Neon PostgreSQL (Free) | Pooled endpoint (`-pooler`) | Serverless Postgres; auto-seeded from `backend/data/*.json` |
