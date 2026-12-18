# SafeSigri – build day setup (Fri 18 Dec)

Everything is in **ap-southeast-2 (Sydney)**. Check the address bar before you create anything.

---

## 0. Before 10 AM (your laptop, 5 min)
- [ ] Accept GitHub invites (teammates).
- [ ] Upload this whole folder to the GitHub repo (replace the old `backend/analyze/lambda_function.py`).

---

## 1. Kurella's laptop – unblock (10:00–10:30)
1. **Team access:** Console Home → **Manage team** → invite Phanindra, Manohar, Sudhir (Builder ID emails). Photo to Claude before picking a role.
2. **DynamoDB** → Create table
   - `safesigri-users`, partition key `userId` (String) → Create
   - `safesigri-sessions`, partition key `sessionId` (String) → Create
3. **SNS** → Topics → Create topic → **Standard** → name `safesigri-alerts` → Create.
   Copy the **Topic ARN** (looks like `arn:aws:sns:ap-southeast-2:4396...:safesigri-alerts`).

---

## 2. Lambdas (your laptop after invite, or Kurella's) (10:30–11:30)

For each: Lambda → **Create an Event Function** → Author from scratch → Python 3.12 → Create → paste code → **Deploy**.

| Function name | Code file | Timeout | Memory | Environment variables |
|---|---|---|---|---|
| `safesigri-analyze` (already exists – just replace code) | `backend/analyze/lambda_function.py` | 20 s | 256 MB | – |
| `safesigri-session` | `backend/session/lambda_function.py` | 10 s | 128 MB | `USERS_TABLE=safesigri-users`, `SESSIONS_TABLE=safesigri-sessions`, `TOPIC_ARN=<your topic ARN>` |
| `safesigri-check` | `backend/check/lambda_function.py` | 30 s | 128 MB | `SESSIONS_TABLE=safesigri-sessions`, `TOPIC_ARN=<your topic ARN>`, `STATUS_URL=` (fill after Amplify), `GRACE_SECONDS=30` |

Timeout/memory: **Configuration → General configuration → Edit**.
Env vars: **Configuration → Environment variables → Edit → Add**.

**Every minute trigger for `safesigri-check`:**
Add trigger → **EventBridge (CloudWatch Events)** → Create a new rule → name `safesigri-every-minute` → **Schedule expression** `rate(1 minute)` → Add.
(If only "EventBridge Scheduler" is offered: EventBridge console → **Rules** → Create rule → Schedule → `rate(1 minute)` → target Lambda `safesigri-check`.)

---

## 3. One clean API with CORS (11:30–11:50)
API Gateway → **Create API** → **HTTP API → Build**
1. **Integrations:** Add integration → Lambda → `safesigri-analyze`; Add integration → Lambda → `safesigri-session`. API name `safesigri-api` → Next.
2. **Routes:**
   - `POST /analyze` → safesigri-analyze
   - `ANY /session` → safesigri-session
   → Next → Stage `$default` (auto-deploy ON) → Next → **Create**.
3. Left menu **CORS** → **Configure**:
   - Access-Control-Allow-Origin: `*` (click Add)
   - Access-Control-Allow-Headers: `content-type`
   - Access-Control-Allow-Methods: `GET`, `POST`, `OPTIONS`
   → **Save**.
4. Copy the **Invoke URL** (e.g. `https://abc123.execute-api.ap-southeast-2.amazonaws.com`).
   - Analyze URL = Invoke URL + `/analyze`
   - Session URL = Invoke URL + `/session`
5. Put both into `frontend/config.js` and into `tools/test.html` (API URL box).

✅ Test: open `tools/test.html` → fire photo → all 3 ticks → **Risk: HIGH**.

**Backup if API Gateway fights you:** each Lambda → Configuration → **Function URL** → Create → Auth **NONE** → leave CORS **off** (our code sends the headers) → use those URLs in `config.js`.

---

## 4. Full flow test (11:50–12:45)
1. Open `frontend/index.html` (double-click) after filling `config.js`.
2. Tab **3 · Family** → your name, city, your email → Save. Open Gmail → **Confirm subscription** (AWS email).
3. Tab **1 · Room check** → photo → ticks → Check my room → score, boxes, **Hindi voice** plays.
4. Tab **2 · Safety timer** → **1 minute (demo)** → Start → don't tap → alarm at 0 → within ~2 min an email arrives in **English + हिन्दी + తెలుగు**.
5. Start again → tap **I'm safe** → status SAFE, no email.

If something fails: Lambda → **Monitor → View CloudWatch logs** → photo to Claude.

---

## 5. Hosting on Amplify (13:00–13:30)
1. Zip the **contents** of `frontend/` (index.html, status.html, config.js at the top level of the zip).
2. **Amplify** → Create new app → **Deploy without Git** → name `safesigri` → drag the zip → **Save and deploy**.
3. Copy the URL (`https://....amplifyapp.com`). Open it on a phone.
4. `safesigri-check` → env var `STATUS_URL=https://....amplifyapp.com/status.html` → Save.

---

## 6. Afternoon polish (13:30–15:00)
- Manohar: test 10 real photos; tune weights in `analyze` (search "Explainable score").
- Kurella: style/brand tweaks; React port only if time (the HTML app already works).
- Sudhir: README screenshots, architecture diagram, demo-video shot list.
- Commit everything to GitHub.

## Never cut
Photo → score, and missed timer → family email. These two are the demo.
