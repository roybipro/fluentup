# Architecture — FluentUp (as built)

This file describes what **actually runs today**. The original design document, with the full ER diagram and cost model, is in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md). Where the two differ, this file is right.

## System overview

```mermaid
flowchart LR
  subgraph Device["Android device (Expo / React Native)"]
    UI["expo-router screens"] --> Store["Zustand store\n(persisted to AsyncStorage)"]
    UI --> Engine["learningEngine.ts\nSM-2, placement"]
    Store --> Queue["Offline sync queue"]
    UI --> Api["apiClient.ts"]
    Queue --> Api
  end
  Api -- HTTPS / JSON + Bearer JWT --> BE["FastAPI backend\n(Docker, Cloud Run)"]
  BE --> DB[("Supabase Postgres\n+ RLS")]
  BE --> Auth["Supabase Auth"]
  BE --> Gemini["Gemini 2.5 Flash"]
  BE -. fallback .-> Det["Deterministic\ngrammar/tutor rules"]
```

## Mobile (`apps/mobile`)

- **Routing:** expo-router. `app/(tabs)/` holds Home (`index`), Learn, Practice, Progress and Profile. Stack screens: `onboarding`, `auth`, `lesson/[id]`, `legal`.
- **State:** one Zustand store (`src/store/useAppStore.ts`) persisted to AsyncStorage. It holds profile, level, XP, streaks, lesson progress, mistakes, flashcard state and the offline sync queue. The access token is kept in `expo-secure-store`, not in that blob.
- **Content:** bundled seed data in `src/data/curriculum.ts` and `src/data/practiceCatalog.ts`. Lessons work fully offline.
- **Learning logic:** `src/services/learningEngine.ts` runs SM-2 scheduling and placement scoring on the device.
- **Network:** `src/services/apiClient.ts` and `authApi.ts` wrap fetch. The base URL comes from `EXPO_PUBLIC_API_BASE_URL`. Release builds refuse anything but `https://`; only development builds fall back to the emulator host.
- **Validation:** Zod schemas in `src/schemas/domain.ts`.

### Offline sync flow

1. Progress events (lesson completion, quiz attempts, vocab reviews) are pushed onto the queue in the store.
2. When online and signed in, the app posts the queue to `POST /sync/batch` in batches of 50. Guests keep their queue on the device.
3. The server saves each item once (`sync_receipts` makes retries safe) and returns `ok`, `duplicate` or `error` for each. XP and pass marks come from the server's lesson catalog.
4. The app removes only `ok` and `duplicate` items. Logout syncs first and warns before discarding anything unsynced.

## Backend (`apps/backend`)

- **FastAPI** app in `app/main.py`, settings from env in `app/config.py`, JWT and rate limiting in `app/security.py`, Pydantic schemas in `app/schemas.py`, SQLAlchemy 2 models in `app/models.py`.
- **Schema:** Alembic migrations in `alembic/` are the only source; the app never creates tables. Every table has RLS on with no policies, so the app's anon key can't reach them through Supabase's REST API. The API connects as the table owner.
- **Rate limits and token revocation** live in Postgres (`rate_limit_hits`, `revoked_tokens`), so they hold across Cloud Run instances.

### Auth

- Supabase Auth owns passwords, confirmation emails and resets. `/auth/*` calls it through `app/services/auth_provider.py`; the API stores no passwords and issues no tokens.
- Tokens are checked with the project's public keys (JWKS), or a configured legacy HS256 secret, plus audience, issuer and expiry. A missing or invalid token is a 401.
- Outside development and test, the API refuses to start without its Supabase settings.

### AI

`app/services/ai_service.py` calls Gemini 2.5 Flash via httpx and asks for JSON. On error, timeout or missing key it answers with deterministic rules (`deterministic_grammar_check`, rule-based tutor feedback). The API key goes in the `x-goog-api-key` header. AI endpoints need a signed-in user, and the daily quota is reserved atomically and refunded when the fallback answered.

### Account deletion

In-app (Profile → Delete account) and a web portal for Play policy. The app wipes local data only after the server confirms. The web page opens an email to support; it doesn't delete anything itself.

## Deploy

| Part | How |
|---|---|
| Backend | `apps/backend/Dockerfile`: `python:3.13-slim`, code in `/srv/app`, `ENVIRONMENT=production`, non-root `appuser`, `HEALTHCHECK` on `/health`, uvicorn on `$PORT` (8000 by default). `.github/workflows/deploy-backend.yml` deploys `main` to Google Cloud Run once its repository variables are set. Steps: [`docs/DEPLOY.md`](docs/DEPLOY.md). |
| Database | Supabase (managed Postgres). |
| Android | EAS Build (`apps/mobile/eas.json`), package `com.fluentup.app`, target SDK 36. A `preview` profile builds a standalone APK. |

## CI (`.github/workflows/ci.yml`)

Runs on push and pull request to `main`:

- **Backend:** Python 3.13, `requirements-dev.txt`, pytest with a Postgres 15 service (for the RLS tests), then a production image build that must refuse to start without secrets.
- **Mobile:** Node 22, `npm ci`, typecheck, ESLint with no warnings allowed, Jest, Expo config check.
