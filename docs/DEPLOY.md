# Deploying FluentUp

Supabase (Postgres and Auth) → Google Cloud Run (API) → EAS (Android build) → Google Play internal track.

Do the steps in order. Never paste a secret into a file in this repo, a commit or a chat.

## 1. Supabase

1. Create a project and note its **Project URL**, **anon key** and **service role key**.
2. Auth → Email: keep **Confirm email** on.
3. Auth → Email Templates → Reset Password: include `{{ .Token }}` in the body. The app resets passwords with that code, and the default template has only a link.
4. Auth → SMTP: add your own SMTP provider before launch. The built-in sender is heavily rate-limited.
5. Connect → **Session pooler** (port 5432): copy the connection string and change `postgresql://` to `postgresql+psycopg://`. This is `DATABASE_URL`. The direct connection is IPv6-only, which Cloud Run can't reach by default.

Alembic (`apps/backend/alembic`) owns the schema. Don't create tables in the SQL Editor. The deploy workflow runs the migrations. To run them yourself instead, from `apps/backend` with `DATABASE_URL` set:

```bash
.venv/bin/alembic upgrade head
```

Every table has row level security on and no policies, so the anon key can't read or change them. Only the API can.

## 2. Google Cloud (once)

Set these first, with your own project ID:

```bash
export PROJECT_ID=your-project-id REGION=asia-southeast1 REPO=roybipro/fluentup
```

Turn on the services, and create the image registry and two service accounts:

```bash
gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com iamcredentials.googleapis.com --project "$PROJECT_ID"
gcloud artifacts repositories create fluentup --repository-format docker --location "$REGION" --project "$PROJECT_ID"
gcloud iam service-accounts create fluentup-api --project "$PROJECT_ID"
gcloud iam service-accounts create fluentup-deploy --project "$PROJECT_ID"
```

Store the secrets. Each command waits for you to paste the value; press Ctrl-D twice at the end, without a newline:

```bash
for s in DATABASE_URL SUPABASE_ANON_KEY SUPABASE_SERVICE_ROLE_KEY GEMINI_API_KEY; do
  echo "Paste $s:"; gcloud secrets create "$s" --data-file=- --project "$PROJECT_ID"
  gcloud secrets add-iam-policy-binding "$s" --project "$PROJECT_ID" \
    --member "serviceAccount:fluentup-api@$PROJECT_ID.iam.gserviceaccount.com" --role roles/secretmanager.secretAccessor
done
```

Let the deploy account deploy:

```bash
for r in roles/run.admin roles/artifactregistry.writer; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:fluentup-deploy@$PROJECT_ID.iam.gserviceaccount.com" --role "$r"
done
gcloud iam service-accounts add-iam-policy-binding "fluentup-api@$PROJECT_ID.iam.gserviceaccount.com" --project "$PROJECT_ID" \
  --member "serviceAccount:fluentup-deploy@$PROJECT_ID.iam.gserviceaccount.com" --role roles/iam.serviceAccountUser
```

Let GitHub Actions use that account, from this repo's `main` branch only and with no JSON key:

```bash
gcloud iam workload-identity-pools create github --location global --project "$PROJECT_ID"
gcloud iam workload-identity-pools providers create-oidc fluentup --location global --workload-identity-pool github --project "$PROJECT_ID" \
  --issuer-uri https://token.actions.githubusercontent.com \
  --attribute-mapping "google.subject=assertion.sub,attribute.repository=assertion.repository" \
  --attribute-condition "assertion.repository=='$REPO' && assertion.ref=='refs/heads/main'"
export POOL="$(gcloud iam workload-identity-pools describe github --location global --project "$PROJECT_ID" --format 'value(name)')"
gcloud iam service-accounts add-iam-policy-binding "fluentup-deploy@$PROJECT_ID.iam.gserviceaccount.com" --project "$PROJECT_ID" \
  --role roles/iam.workloadIdentityUser --member "principalSet://iam.googleapis.com/$POOL/attribute.repository/$REPO"
```

## 3. GitHub repository variables

None of these is secret. Set `GCP_PROJECT_ID` last, because it switches the deploy workflow on:

```bash
gh variable set GCP_REGION --body "$REGION"
gh variable set SUPABASE_URL --body "https://your-project-ref.supabase.co"
gh variable set GCP_WIF_PROVIDER --body "$POOL/providers/fluentup"
gh variable set GCP_DEPLOY_SA --body "fluentup-deploy@$PROJECT_ID.iam.gserviceaccount.com"
gh variable set GCP_PROJECT_ID --body "$PROJECT_ID"
```

From then on, every push to `main` that passes CI builds the image, runs the migrations **on the production database**, deploys the API and checks `/health`. The run's summary shows the API URL.

### Settings the API reads in production

| Name | Where | Notes |
|---|---|---|
| `ENVIRONMENT` | workflow | `production` |
| `TRUSTED_PROXY_HOPS` | workflow | `1` on Cloud Run. Check it once against a real request. |
| `SUPABASE_URL` | repo variable | The API won't start without it |
| `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY` | Secret Manager | The API won't start without them |
| `DATABASE_URL` | Secret Manager | `postgresql+psycopg://…` |
| `GEMINI_API_KEY` | Secret Manager | AI answers fall back to fixed rules if it doesn't work |
| `SUPABASE_JWT_SECRET` | not set | Only for projects that still sign tokens with the legacy shared secret. Add it to Secret Manager and to `--set-secrets`. |
| `CORS_ALLOWED_ORIGINS` | not set | Only for a web client |
| `RATE_LIMIT_PER_MINUTE`, `AI_MAX_DAILY_REQUESTS_FREE`, `AI_MAX_DAILY_REQUESTS_PREMIUM` | not set | Optional. Defaults are 60, 30 and 300. |

## 4. Smoke test

```bash
scripts/smoke_test.sh "https://YOUR-CLOUD-RUN-URL/api/v1"
```

It creates an account and deletes it afterwards. It needs **Confirm email** off, so run it against a staging Supabase project.

## 5. Android app

Set the API URL for the builds. It must start with `https://` and end with `/api/v1`:

```bash
cd apps/mobile
npx eas-cli env:create --environment production --name EXPO_PUBLIC_API_BASE_URL --value "https://YOUR-CLOUD-RUN-URL/api/v1" --visibility plaintext
npx eas-cli env:create --environment preview --name EXPO_PUBLIC_API_BASE_URL --value "https://YOUR-CLOUD-RUN-URL/api/v1" --visibility plaintext
```

Set `EXPO_PUBLIC_PRIVACY_POLICY_URL`, `EXPO_PUBLIC_TERMS_URL`, `EXPO_PUBLIC_ACCOUNT_DELETION_URL` and `EXPO_PUBLIC_SUPPORT_EMAIL` the same way. Then build an APK for your own phone, then the Play bundle, then submit it as a draft on the internal track:

```bash
npx eas-cli build -p android --profile preview
npx eas-cli build -p android --profile production
npx eas-cli submit -p android --profile production
```

## 6. Before the Play listing goes live

- [ ] Replace every `YOUR_DOMAIN_PLACEHOLDER` in `docs/legal/`, then host those pages publicly.
- [ ] Check that the "retained data" wording in `docs/legal/delete-account.html` is true. The API keeps the user ID, a SHA-256 of the email and the reason for each deletion, and nothing removes them after 90 days.
- [ ] Data Safety form matches what the app collects.
- [ ] Content rating and target audience are filled in.
- [ ] Screenshots come from the real build.

## Rolling back

Send traffic back to an earlier revision (list them with `gcloud run revisions list`):

```bash
gcloud run services update-traffic fluentup-api --to-revisions REVISION_NAME=100 --region "$REGION" --project "$PROJECT_ID"
```

This doesn't undo database migrations.
