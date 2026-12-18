# 🔥 SafeSigri – stay warm, wake up safe

**Every winter, families in North India die in their sleep from carbon monoxide** given off by angithis,
coal stoves and gas heaters in closed rooms. SafeSigri is a web app that checks a room with AI,
explains the risk, and alerts family if a person doesn't check in.

Team **Hykers** · AWS Winter Hacks 2026 (WeMakeDevs × AWS Bharat Builds)

## What it does
1. **AI room check** – photograph the room. Amazon Rekognition finds fire, stoves, heaters, beds and people
   and draws boxes on the photo.
2. **Explainable risk score (0–100)** – AI detections + a 3-question checklist + tonight's outdoor
   temperature + time of night. Every point is shown, so users see *why*.
3. **Voice warning** – Amazon Polly speaks the warning in Hindi and English.
4. **Safety timer** – start a timer before sleeping; tap **"I'm safe"** when you wake.
5. **Family alert** – miss the check-in and family get an email in **English, Hindi and Telugu**
   (Amazon Translate + Amazon SNS) with a link to a **live status page**.

> SafeSigri is not a CO detector. It nudges safer behaviour: ventilate, put out fires, use a CO alarm. Emergency: 112.

## Architecture (all in ap-southeast-2)
```
Phone browser (Amplify Hosting)
   │  POST /analyze                 POST/GET /session
   ▼                                 ▼
API Gateway (HTTP API, CORS) ────────┤
   │                                 │
Lambda: analyze                  Lambda: session ── DynamoDB (users, sessions)
 ├─ Rekognition (labels+boxes)        └─ SNS subscribe (per-user filter policy)
 ├─ Polly (Hindi/English voice)
 └─ Open-Meteo weather
EventBridge rule (every 1 min) → Lambda: check ── DynamoDB scan (overdue timers)
                                       ├─ Translate (hi, te)
                                       └─ SNS → family email
```
**AWS services:** Rekognition, Polly, Translate, Lambda, API Gateway, DynamoDB, SNS, EventBridge, Amplify, CloudWatch.

## Engineering note
We planned Amazon Bedrock for vision, but new accounts are held from Bedrock runtime until AWS
enables them. We built a **pluggable risk engine** on Amazon Rekognition plus transparent rules, which
is faster, cheaper and fully explainable. Bedrock can be added as an extra explanation layer.

## Repo layout
```
backend/analyze/lambda_function.py   photo → score, boxes, weather, voice
backend/session/lambda_function.py   contacts, timer, I'm safe, status
backend/check/lambda_function.py     every-minute missed check-in → family alert
frontend/index.html                  the app
frontend/status.html                 family live status page
frontend/config.js                   API URLs
tools/test.html                      quick API tester
SETUP.md                             step-by-step AWS setup
```
