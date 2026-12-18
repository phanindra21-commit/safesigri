# 🔥 SafeSigri: stay warm, wake up safe

> *Angithi jalaayein, par surakshit soyein.* Light the angithi, but sleep safe.

SafeSigri is an AI safety app that helps families in India avoid **carbon-monoxide (CO) poisoning in
winter**. You photograph your room before sleeping. AWS AI spots fire and heat sources, the app gives an
**explainable 0–100 risk score** and a **voice warning in Hindi and English**, and a **safety timer**
alerts your family in **English, Hindi and Telugu** if you don't check in.

**Team Hykers** · AWS Winter Hacks 2026 (WeMakeDevs × AWS Bharat Builds Tour)

| | |
|---|---|
| 🌐 Live app | `https://<your-amplify-url>` *(added after deployment)* |
| 🎥 Demo video | `https://youtu.be/<id>` *(added on 20 Dec)* |
| ☁️ Region | AWS Asia Pacific (Sydney) `ap-southeast-2` |

---

## 1. The problem

Every winter, people in North India keep coal angithis, sigris, gas heaters and gas geysers burning in
**closed rooms** to stay warm. These produce **carbon monoxide**, a gas with no colour and no smell. A
sleeping person gets no warning: headache and drowsiness turn into unconsciousness and death.

- A study from AIIMS New Delhi found that **about 90% of fatal CO poisoning cases happened between
  November and February**, the winter months.
- News reports regularly describe **families found dead in the morning** after sleeping with an angithi
  burning in a shut room, along with deaths from **gas geysers in closed bathrooms**.
- CO alarms are rare in Indian homes, and the people most at risk are poor families, migrant workers
  and the elderly, who often have only a phone.

**The gap:** nothing warns people *before* they sleep, and nobody notices if they don't wake up.

## 2. Our solution

SafeSigri turns the phone people already own into a bedtime safety check and a safety net.

| Step | What happens | Powered by |
|---|---|---|
| 1. **Room check** | Take a photo. AI finds fire, flames, stoves, heaters, beds and people, and **draws boxes** on the photo. | Amazon Rekognition |
| 2. **Explainable risk score** | A **0–100 score** built from what the AI sees, a 3-tap checklist, **tonight's outdoor temperature** and the time of night. Every point is shown. | Lambda + Open-Meteo |
| 3. **Voice warning** | HIGH or MEDIUM risk plays a spoken warning in **Hindi + English**, which helps people who can't read well. | Amazon Polly |
| 4. **Safety timer** | Start a timer before sleeping. Tap **"I'm safe"** when you wake. | Lambda + DynamoDB |
| 5. **Family alert** | Missed check-in → family get an email in **English, हिन्दी and తెలుగు** with a link to a **live status page**. | EventBridge + Translate + SNS |

> ⚠️ **SafeSigri is not a CO detector.** It nudges safer behaviour (ventilate, put out fires, use a CO alarm) and adds a check-in safety net. In an emergency, call **112**.

## 3. How the risk score works

The score is **transparent by design**: users and judges can see exactly why a room is risky.

| Factor | Points | Source |
|---|---|---|
| Fire or heat source seen by AI (scaled by confidence) | +25 to +35 | Rekognition labels: Fire, Flame, Coal, Stove, Heater, Smoke… |
| …or user says a fire/heater is burning (if AI didn't see one) | +30 | Checklist |
| Window and door closed | +25 | Checklist |
| Someone will sleep in the room | +20 | Checklist |
| Indoor room detected | +5 | Rekognition: Bedroom, Bed, Indoors… |
| Cold night outside (< 12 °C) / cool (< 18 °C) | +10 / +5 | Open-Meteo live weather for the user's city |
| Night time (8 PM–6 AM IST) | +5 | Server clock |

- **HIGH ≥ 70 · MEDIUM 40–69 · LOW < 40**
- **Hard safety rule:** fire + closed room + sleeping → always at least **75 (HIGH)**.
- **No fire source** → never above LOW.

## 4. Architecture

```
                 Phone browser  (AWS Amplify Hosting)
                 index.html · status.html (family live page)
                        │                      │
          POST /analyze │                      │ POST/GET /session
                        ▼                      ▼
              ┌──────────── Amazon API Gateway (HTTP API, CORS) ────────────┐
              │                                                            │
      Lambda: safesigri-analyze                               Lambda: safesigri-session
       ├─ Amazon Rekognition  (labels + boxes)                 ├─ DynamoDB: safesigri-users
       ├─ Amazon Polly        (Hindi/English voice)            ├─ DynamoDB: safesigri-sessions
       └─ Open-Meteo          (outdoor temperature)            └─ Amazon SNS subscribe (per-user filter)

      Amazon EventBridge rule  rate(1 minute)
              ▼
      Lambda: safesigri-check ── scans overdue ACTIVE timers in DynamoDB
              ├─ Amazon Translate  (English → Hindi, Telugu)
              └─ Amazon SNS        (email to that user's family only)

      Amazon CloudWatch Logs: all Lambdas
```

### AWS services used (10)

| Service | Why we use it |
|---|---|
| **Amazon Rekognition** | Detects fire, smoke, stoves, heaters, beds and people in the room photo, with bounding boxes |
| **Amazon Polly** | Speaks the warning in Hindi + English (voice *Aditi*) for low-literacy users |
| **Amazon Translate** | Family alert in English, Hindi and Telugu |
| **AWS Lambda** | Three serverless functions: analyze, session, check |
| **Amazon API Gateway** | One HTTP API with CORS for the web app |
| **Amazon DynamoDB** | Users and safety-timer sessions with a timeline of events |
| **Amazon SNS** | Family email alerts. **Filter policies** make sure each family only gets alerts for their own member |
| **Amazon EventBridge** | Runs the missed-check-in job every minute |
| **AWS Amplify Hosting** | Hosts the web app and the family status page over HTTPS |
| **Amazon CloudWatch** | Logs and debugging for every function |

### Design decisions

- **Serverless end to end:** no servers to manage, and it costs almost nothing when idle, which matters for a free public-safety tool.
- **Explainable rules on top of AI vision:** for a safety decision, a transparent score beats a black box. Every point is visible and easy to tune.
- **Bedrock to Rekognition pivot:** we planned Amazon Bedrock for vision, but new AWS accounts are held from Bedrock runtime until AWS enables them. We built a **pluggable risk engine** on Rekognition + rules instead. Bedrock can be added as an extra layer for natural-language explanations.
- **EventBridge rule instead of per-timer schedules:** one rule every minute needs no extra IAM roles and scales to many timers with a single DynamoDB scan (a GSI on `status` is the next step at scale).
- **No duplicate alerts:** a DynamoDB conditional update flips a session from `ACTIVE` to `ALERTED` only once.
- **Privacy:** photos are analysed in memory and **not stored**. Only the score and a timeline are saved.

## 5. API

Base URL: `https://<api-id>.execute-api.ap-southeast-2.amazonaws.com`

**`POST /analyze`**
```json
{ "image": "<base64 jpeg>", "answers": {"fireBurning": true, "windowClosed": true, "someoneSleeping": true},
  "lat": 28.61, "lon": 77.21, "voice": true }
```
Returns `riskLevel`, `score`, `breakdown[]`, `actions[]`, `boxes[]`, `labels`, `weather`, `audio` (base64 mp3).

**`POST /session`** (with an `action` field)

| action | body | returns |
|---|---|---|
| `saveUser` | `name, city, lat, lon, contacts[]` | `userId` |
| `startTimer` | `userId, minutes, riskLevel, score` | `sessionId, deadline` |
| `imSafe` | `sessionId` | `status: SAFE` |

**`GET /session?sessionId=…`**: live status and timeline (used by the family status page).

## 6. Repository structure

```
backend/
  analyze/lambda_function.py   photo → score, boxes, weather, Polly voice
  session/lambda_function.py   contacts, safety timer, I'm safe, status
  check/lambda_function.py     every minute: missed check-in → translated family alert
frontend/
  index.html                   the app (room check · safety timer · family setup)
  status.html                  family live status page
  config.js                    API URLs
tools/
  test.html                    quick API tester
SETUP.md                       step-by-step AWS console setup
```

## 7. Run it yourself

Full click-by-click steps are in **[SETUP.md](SETUP.md)**. In short:

1. Create the DynamoDB tables `safesigri-users` (key `userId`) and `safesigri-sessions` (key `sessionId`), and the SNS topic `safesigri-alerts`.
2. Create 3 Lambda functions (Python 3.12) from `backend/`, and set the environment variables.
3. Add an EventBridge rule `rate(1 minute)` → `safesigri-check`.
4. Create an HTTP API: `POST /analyze` and `ANY /session`, with CORS enabled.
5. Put the API URLs in `frontend/config.js` and deploy `frontend/` to Amplify Hosting.

## 8. Limitations and what's next

**Limitations (we're honest about these):**
- A photo cannot measure CO. SafeSigri estimates **risk from conditions**; it is not a gas sensor.
- Email alerts need the family member to confirm their SNS subscription once.
- Rekognition labels are general-purpose, so a small or dim angithi may be missed. The checklist covers this.

**Next steps:**
- 📱 SMS and WhatsApp alerts (SNS SMS needs DLT registration in India)
- 🧠 Amazon Bedrock for natural-language room explanations and a regional-language chatbot
- 🎯 Rekognition Custom Labels trained on angithi, sigri and gas-geyser photos
- 📟 Optional low-cost CO sensor (ESP32 + MQ-7) through AWS IoT Core for real gas readings
- 🗺️ Heatmap for NGOs and local bodies showing where high-risk nights cluster (anonymised)
- 🌐 More languages: Punjabi, Bengali, Urdu

## 9. Team Hykers

| Member | Role |
|---|---|
| **O.V.A. Phanindra** (team lead) | Backend & AWS architecture |
| **Kurella Sai Shashaknath** | Frontend & AWS account |
| **Manohar Chary** | AI & risk scoring |
| **Sudhir Kumar S** | Testing, documentation & demo video |

ACE Engineering College, Hyderabad

---

*Built during AWS Winter Hacks, 17–20 Dec 2026. Stay warm, ventilate, and look out for each other.* 🔥
