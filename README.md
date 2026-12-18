<p align="center"><img src="frontend/icon-192.png" width="96" alt="SafeSigri logo"></p>

<h1 align="center">SafeSigri</h1>
<p align="center"><b>DETECT · ALERT · PROTECT</b><br><i>Angithi jalaayein, par surakshit soyein.</i> Light the angithi, but sleep safe.</p>

<p align="center">
🌐 <b>Live app:</b> <a href="https://safesigri-frontend.amplify.app">safesigri-frontend.amplify.app</a> &nbsp;·&nbsp;
🎥 <b>Demo:</b> <code>https://youtu.be/&lt;id&gt;</code> &nbsp;·&nbsp; ☁️ AWS ap-southeast-2
</p>

**Team Hykers** · AWS Winter Hacks 2026 (WeMakeDevs × AWS Bharat Builds Tour)

---

## The problem

Every winter, families in India keep coal **angithis**, sigris, wood fires and gas heaters burning in
**closed rooms**. These produce **carbon monoxide (CO)**: no colour, no smell, and no warning for a
sleeping person. A study from AIIMS New Delhi found that **about 90% of fatal CO poisonings happened
between November and February**. CO alarms are rare in Indian homes. The people most at risk often have
only a phone.

## What SafeSigri does

| | Feature | How |
|---|---|---|
| 📷 | **AI room scan, no forms** | One photo. The AI finds the fire source (coal, wood fire, gas, kerosene, heater, candle), whether someone sleeps there, and draws boxes on the photo. Anything wrong is one tap to correct. |
| 📈 | **CO forecast** | A physics model (room mass balance) predicts how CO would build up overnight: *"862 ppm after 1 hour · danger in 3 min"*. |
| 🧮 | **Explainable score** | A 0–100 score where every point shows its source: **AI**, **you**, **assumed**, weather or clock. |
| 🔊 | **Hindi voice warning** | Amazon Polly reads the warning in Hindi and English, for people who can't read well. |
| 🛡️ | **Night Guard** | Live CO gauge (sensor, or the forecast), countdown check-in, and an **"I'm safe"** button. |
| ⚡ | **Autopilot at 50 ppm** | Switches the **heater plug OFF**, the **exhaust fan ON**, sounds a **loud alarm with a voice**, and emails family. It runs even when the app is closed (every minute in the cloud). |
| 👨‍👩‍👧 | **Family alerts** | A missed check-in or CO danger sends an email in **English, हिन्दी and తెలుగు**, with a **live status page**. |
| 🔌 | **Sensor kit (₹700)** | ESP32 + MQ-7 CO sensor + DHT22 + relay gives a **real ppm and room temperature**, and cuts the heater locally even without Wi-Fi. Firmware is in `hardware/`. |

> ⚠️ A camera cannot see CO or measure room temperature. Without the sensor kit, CO values are a clearly
> labelled **estimate**. SafeSigri is a safety net, not a certified CO alarm. Emergency: **112**.

## Architecture

```
 Phone (PWA on Amplify)
   │  photo / taps / polling
   ▼
 API Gateway (HTTP API) ──► Lambda safesigri-analyze ──► Rekognition (labels + boxes)
   │                                   │                  Polly (Hindi voice)
   │                                   └──────────────► Open-Meteo (weather)
   └──► Lambda safesigri-session ──► DynamoDB (users, sessions)
              ▲     │                SNS (family email, per-user filter policy)
 ESP32 sensor ┘     └─ Autopilot ──► smart-plug webhooks (heater OFF, fan ON)
 EventBridge rate(1 min) ──► Lambda safesigri-check ──► Autopilot + missed check-in alerts
```

**AWS services (9):** Rekognition, Polly, Lambda, API Gateway, DynamoDB, SNS, EventBridge, Amplify,
CloudWatch, plus Translate (with built-in reviewed Hindi/Telugu text as a fallback).

## The CO model (why the forecast is believable)

A single-zone mass balance: `dC/dt = G/V − λ·C`, so `C(t) = G/(λV) · (1 − e^(−λt))`.

| Input | Values used |
|---|---|
| G: CO emission | coal/angithi 40 g/h · wood fire 25 · kerosene 2.5 · gas 1.5 · candle 0.1 · electric 0 |
| V: room volume | small 20 m³ · medium 35 · large 60 |
| λ: air changes/hour | closed 0.3 · slightly open 1.5 · open 5 · **+6 with the exhaust fan (Autopilot)** |

Thresholds: **10 ppm** warning colour, **35 ppm** rising, **50 ppm** Autopilot (where home CO alarms start sounding).

## Design decisions

- **AI fills everything, you correct it.** No checklist. Every factor is tagged *AI / you / assumed*, so the score is honest.
- **Safe defaults.** Ventilation is *assumed closed* at night or in cold weather; the user can say otherwise.
- **Cloud-side Autopilot.** The EventBridge check runs every minute, so a phone that's asleep or offline doesn't matter.
- **Graceful fallbacks.** Bedrock and Translate are blocked on this account, so vision uses Rekognition, and alerts use hand-written Hindi and Telugu text. Alerts never fail because one service is missing.
- **One email, many devices.** The SNS filter policy is merged per email, so family confirm once.
- **Low cost.** Serverless, pay-per-use, within the free tier for a pilot.

## API (session)

`POST {action: saveUser | startGuard | imSafe | getStatus | reading}` · `GET ?id=<sessionId>` returns live status
(CO now, devices, timeline). The sensor posts `{"action":"reading","deviceCode","ppm","tempC","humidity"}` and
gets `{"relay":"OFF|ON","fan":"ON|OFF"}`.

## Repo

```
frontend/   index.html (app), status.html (family page), logo/icons, manifest, sw.js, config.js
backend/    analyze/ session/ check/ lambda_function.py  (session+check are built from common/core.py)
hardware/   safesigri_sensor.ino   (ESP32 + MQ-7 + DHT22 + relay)
tools/      build_lambdas.py, test.html
```

## Roadmap

WhatsApp alerts · a Bedrock vision model for "is the window open?" · a certified CO sensor (electrochemical) ·
Telugu/Hindi UI · NGO partnerships for winter distribution of sensor kits.

## Team Hykers

Phanindra (lead, backend/AWS) · Kurella Sai Shashaknath (frontend) · Manohar Chary (AI/scoring) · Sudhir Kumar S (testing, docs, video)
