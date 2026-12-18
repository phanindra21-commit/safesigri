# Deploy SafeSigri v3 (about 20 minutes, on Kurella's laptop)

Nothing new to create in AWS. You only replace code, change 2 settings and upload the new site.

## 1. GitHub (5 min)
Upload the new repo files (drag the folders into GitHub, then commit "SafeSigri v3"):
`README.md`, `DEPLOY_V3.md`, `frontend/*`, `backend/*`, `hardware/*`, `tools/*`.
Delete the old `backend/check/lambda_function1.py` if it's still there.

## 2. Lambda code (3 × 2 min)
For each function: open the raw file on GitHub → Ctrl+A, Ctrl+C → Lambda **Code** → Ctrl+A, Ctrl+V → **Deploy**.

| Lambda | File |
|---|---|
| safesigri-analyze | `backend/analyze/lambda_function.py` |
| safesigri-session | `backend/session/lambda_function.py` |
| safesigri-check | `backend/check/lambda_function.py` |

## 3. Two settings
- **safesigri-session → Configuration → General → Timeout 15 sec**
- **safesigri-session → Configuration → Environment variables → Add**
  `STATUS_URL` = `https://safesigri-frontend.amplify.app/status.html`

(check already has STATUS_URL. Session doesn't need GRACE_SECONDS.)

## 4. Website (Amplify)
Amplify → **safesigri-frontend** → **Deploy updates** (or Hosting → Deployments) → drag in
`safesigri-frontend-v3.zip` → Save and deploy. On the phone, refresh the site twice.

## 5. Test (5 min)
1. **Family**: save your email. It should say "already confirmed".
2. **Scan**: photograph a heater, angithi or candle and the bed. Check the boxes, score and forecast. Tap a tile to change it.
3. **Night Guard**: 1 min + Demo mode ON → Start. With a gas or coal fire, CO climbs, and at 50 ppm the
   alarm screen appears: heater OFF, fan ON, and a family **DANGER** email in 3 languages.
4. **Device → Sensor simulator**: send 80 ppm during a Night Guard and Autopilot fires from the "sensor".
5. **Share live status** → open on another phone.
