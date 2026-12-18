"""SafeSigri /analyze  (v2 - advanced)
Photo + checklist + location -> explainable CO risk score (0-100).

AWS services: Amazon Rekognition (vision), Amazon Polly (Hindi/English voice warning).
External: Open-Meteo (free weather API, no key) for tonight's outdoor temperature.
Runtime: Python 3.12, region ap-southeast-2. Timeout: 20 s. Memory: 256 MB.

Request body (JSON, sent as text/plain or application/json):
{
  "image": "<base64 JPEG/PNG, no data: prefix>",
  "answers": {"fireBurning": true, "windowClosed": true, "someoneSleeping": true},
  "lat": 28.61, "lon": 77.21,          # optional, for weather
  "voice": true                        # optional, return Polly audio
}
"""
import base64
import json
import time
import urllib.request

import boto3

REGION = "ap-southeast-2"
rek = boto3.client("rekognition", region_name=REGION)
polly = boto3.client("polly", region_name=REGION)

FIRE_LABELS = {"Fire", "Flame", "Bonfire", "Smoke", "Coal", "Charcoal", "Campfire",
               "Fireplace", "Hearth", "Stove", "Gas Stove", "Burner", "Grill",
               "Heater", "Space Heater", "Candle", "Oven", "Ember", "Ash",
               "Explosion", "Barbecue", "Fire Pit"}
ROOM_LABELS = {"Bedroom", "Bed", "Room", "Indoors", "Interior Design", "Couch",
               "Furniture", "Bathroom", "Home Decor", "Living Room", "Dorm Room",
               "Wall", "Floor", "Housing"}
PEOPLE_LABELS = {"Person", "Human", "Baby", "Child", "Sleeping", "Man", "Woman", "Boy", "Girl"}
BOX_LABELS = FIRE_LABELS | {"Person", "Bed", "Window", "Door"}

CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Allow-Methods": "POST,OPTIONS",
    "Content-Type": "application/json",
}

VOICE = {
    "HIGH": ("सावधान! इस कमरे में कार्बन मोनोऑक्साइड का बड़ा खतरा है। "
             "सोने से पहले अंगीठी बुझाइए और खिड़की खोलिए। "
             "Warning. High carbon monoxide risk. Put out the fire and open a window before you sleep."),
    "MEDIUM": ("ध्यान दीजिए। अंगीठी या हीटर जलते समय खिड़की खुली रखिए। "
               "Caution. Keep a window open while the fire or heater is on."),
}


def reply(code, body):
    return {"statusCode": code, "headers": CORS, "body": json.dumps(body, ensure_ascii=False)}


def get_weather(lat, lon):
    """Current outdoor temperature from Open-Meteo. Returns None on any failure."""
    try:
        url = ("https://api.open-meteo.com/v1/forecast?latitude=%.3f&longitude=%.3f"
               "&current=temperature_2m,relative_humidity_2m&timezone=auto" % (float(lat), float(lon)))
        with urllib.request.urlopen(url, timeout=3) as r:
            cur = json.loads(r.read().decode()).get("current", {})
        return {"tempC": cur.get("temperature_2m"), "humidity": cur.get("relative_humidity_2m")}
    except Exception:
        return None


def speak(level):
    """Polly voice warning (Hindi + English, voice Aditi). Returns base64 mp3 or None."""
    text = VOICE.get(level)
    if not text:
        return None
    try:
        out = polly.synthesize_speech(Text=text, OutputFormat="mp3", VoiceId="Aditi",
                                      LanguageCode="hi-IN", Engine="standard")
        return base64.b64encode(out["AudioStream"].read()).decode()
    except Exception as e:
        print("Polly failed:", e)
        return None


def lambda_handler(event, context):
    method = (event.get("requestContext", {}).get("http", {}).get("method")
              or event.get("httpMethod"))
    if method == "OPTIONS":
        return reply(200, {})

    t0 = time.time()
    try:
        raw = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw).decode()
        body = json.loads(raw)
        img = base64.b64decode(body["image"].split(",")[-1])
        answers = body.get("answers", {}) or {}
    except Exception as e:
        return reply(400, {"error": f"Bad request: {e}"})

    try:
        res = rek.detect_labels(Image={"Bytes": img}, MaxLabels=40, MinConfidence=60)
    except Exception as e:
        return reply(502, {"error": f"Rekognition failed: {e}"})

    labels, boxes = {}, []
    for l in res["Labels"]:
        labels[l["Name"]] = round(l["Confidence"], 1)
        if l["Name"] in BOX_LABELS:
            for inst in l.get("Instances", []):
                bb = inst.get("BoundingBox")
                if bb:
                    boxes.append({"label": l["Name"],
                                  "confidence": round(inst.get("Confidence", l["Confidence"]), 1),
                                  "hazard": l["Name"] in FIRE_LABELS,
                                  "box": {k: round(bb[k], 4) for k in ("Left", "Top", "Width", "Height")}})

    fire_seen = sorted((n for n in labels if n in FIRE_LABELS), key=lambda n: -labels[n])
    room_seen = [n for n in labels if n in ROOM_LABELS]
    people_seen = [n for n in labels if n in PEOPLE_LABELS]

    said_fire = bool(answers.get("fireBurning"))
    closed = bool(answers.get("windowClosed"))
    sleeping = bool(answers.get("someoneSleeping"))

    weather = None
    if body.get("lat") is not None and body.get("lon") is not None:
        weather = get_weather(body["lat"], body["lon"])

    # ---- Explainable score (0-100) ----
    breakdown = []

    def add(factor, points, detail):
        breakdown.append({"factor": factor, "points": points, "detail": detail})

    if fire_seen:
        top = fire_seen[0]
        pts = round(25 + 10 * min(1.0, labels[top] / 100))  # 25-35 by AI confidence
        add("Fire/heat source seen by AI", pts, f"{top} ({labels[top]}%)")
    elif said_fire:
        add("Fire/heat source (you said)", 30, "Angithi, coal or gas heater burning")
    if closed:
        add("Closed room", 25, "Window and door closed - gases cannot escape")
    if sleeping:
        add("Someone sleeping", 20, "CO gives no warning to a sleeping person")
    if room_seen:
        add("Indoor space", 5, ", ".join(room_seen[:3]))
    if weather and weather.get("tempC") is not None:
        t = weather["tempC"]
        if t < 12:
            add("Cold night outside", 10, f"{t} °C - people keep windows shut")
        elif t < 18:
            add("Cool night outside", 5, f"{t} °C")
    hour_ist = time.gmtime(time.time() + 19800).tm_hour  # UTC+5:30
    if hour_ist >= 20 or hour_ist < 6:
        add("Night time", 5, "Most CO deaths happen while asleep at night")

    score = min(100, sum(b["points"] for b in breakdown))
    fire = bool(fire_seen) or said_fire
    if fire and closed and sleeping:      # hard safety rule
        score = max(score, 75)

    level = "HIGH" if score >= 70 else "MEDIUM" if score >= 40 else "LOW"
    if not fire:                           # no fire source -> never above LOW
        level, score = "LOW", min(score, 35)

    if level == "HIGH":
        actions = ["Put out the angithi/coal fire or switch off the gas heater before sleeping",
                   "Open a window or door at least a few inches",
                   "Never sleep in a closed room with a burning fire",
                   "Headache, dizziness or vomiting? Go outside now and call 112"]
        timer = 30
    elif level == "MEDIUM":
        actions = ["Keep a window open while the fire or heater is on",
                   "Do not leave it burning overnight",
                   "Start a SafeSigri timer so family is alerted if you don't check in"]
        timer = 60
    else:
        actions = ["Keep the room ventilated", "A CO alarm is the safest protection"]
        timer = 0

    out = {
        "riskLevel": level,
        "score": score,
        "breakdown": breakdown,
        "actions": actions,
        "timerSuggestionMinutes": timer,
        "detected": {"fire": fire_seen, "room": room_seen, "people": people_seen},
        "boxes": boxes,
        "labels": labels,
        "weather": weather,
        "note": "SafeSigri is not a CO detector. Use a CO alarm and ventilate.",
    }
    if body.get("voice", True) and level in VOICE:
        audio = speak(level)
        if audio:
            out["audio"] = audio
    out["ms"] = int((time.time() - t0) * 1000)
    return reply(200, out)
