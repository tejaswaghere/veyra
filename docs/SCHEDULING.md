# On-time daily run (07:17 IST)

On the V2 development branch the daily checkout stops on a failed fetch or empty jobs or runs file.
Only an explicit baseline with confirmed branch absence can initialize history. Never use force or
baseline to work around an outage. Inspect branch availability and the latest successful state first.
The manual command-sync workflow also requires both files. The existing failure alert can still fire.
These safeguards take effect only after deployment.

GitHub's own `schedule:` trigger is best-effort. Since the first run it has started the Veyra workflow
5–6 hours late, between 07:08 and 07:51 UTC (12:38–13:21 IST) instead of 01:47 UTC (07:17 IST). So an
external timer starts the run on time through GitHub's `workflow_dispatch` API, and GitHub's cron stays as
a fallback.

Both triggers run `veyra run --once-per-day`. A run first reads `state/runs.jsonl`, and if a digest was
already **sent** today (Asia/Kolkata date), it exits at once without fetching or sending anything. A run
whose Telegram send failed doesn't count, so the next trigger retries it. To send again on purpose, start the
workflow by hand with **force** ticked.

```
07:17 IST  cron-job.org ──POST /dispatches──► workflow run ──► digest sent, runs.jsonl: sent=true
~13:00 IST GitHub cron (late) ─────────────► workflow run ──► "already sent at 07:18" → exit 0
```

If cron-job.org is down or its token has expired, the GitHub cron still delivers the digest, just late.

## Setup (once, ~10 minutes)

### 1. A GitHub token that can only start workflows in this repo

GitHub → Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → Generate new token:

- Name: `veyra-dispatch`
- Expiration: 1 year (put a reminder in your calendar to renew it)
- Repository access: **Only select repositories** → `tejaswaghere/veyra`
- Repository permissions: **Actions: Read and write**. Leave everything else at "No access".

Copy the token (`github_pat_…`). It is shown only once.

### 2. The timer on cron-job.org

Create a free account at <https://cron-job.org> → Create cronjob:

| Field | Value |
|---|---|
| Title | `veyra daily` |
| URL | `https://api.github.com/repos/tejaswaghere/veyra/actions/workflows/veyra.yml/dispatches` |
| Schedule | Every day at **07:17**, time zone **Asia/Kolkata** |
| Advanced → Request method | `POST` |
| Advanced → Headers | four Key/Value rows, see below |
| Advanced → Request body | `{"ref":"main"}` |
| Notifications | On failure (so an expired token is noticed) |

Headers: cron-job.org asks for each one as a separate **Key** / **Value** row (add a row per header; no
colon, no quotes):

| Key | Value |
|---|---|
| `Accept` | `application/vnd.github+json` |
| `Authorization` | `Bearer github_pat_…` (the word `Bearer`, one space, then the whole token) |
| `X-GitHub-Api-Version` | `2022-11-28` |
| `Content-Type` | `application/json` |

GitHub answers a successful dispatch with **HTTP 204** (no body). cron-job.org shows that as a success.

### 3. Test it without sending a digest

A real test run at night would send today's digest early, and the 07:17 run would then skip. So test with a
dry run first:

1. Temporarily set the request body to `{"ref":"main","inputs":{"dry_run":"true"}}`.
2. Click **Test run** in cron-job.org. Expect HTTP 204.
3. GitHub → Actions → `veyra`: a new `workflow_dispatch` run appears within a minute. Its log prints the
   digest; nothing is sent and no state is saved.
4. Set the body back to `{"ref":"main"}` and save.

The next morning, check that the digest arrives at about 07:20 and that the afternoon GitHub cron run logs
`today's digest was already sent at 07:1x (Asia/Kolkata); nothing to do (--once-per-day).`

## Troubleshooting

| cron-job.org shows | Meaning |
|---|---|
| 204 | Started. Check the Actions tab. |
| 401 | The token is wrong or has expired: make a new one (step 1) and update the header. |
| 403 / 404 | The token lacks **Actions: Read and write** on `veyra`, or the URL has a typo. |
| 422 | The body is wrong: `ref` must be `main`, and input values must be strings (`"true"`). |
