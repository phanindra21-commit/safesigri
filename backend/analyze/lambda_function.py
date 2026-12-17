"""SafeSigri /analyze - photo + 3 checklist answers -> CO risk level.
Runtime: Python 3.12, region ap-southeast-2. Uses Amazon Rekognition DetectLabels.

Request body (JSON):
{
  "image": "<base64 JPEG/PNG, no 'data:' prefix, under ~4 MB>",
  "answers": {"fireBurning": true, "windowClosed": true, "someoneSleeping": true}
}
"""
import base64
import json

import boto3

rek = boto3.client("rekognition", region_name="ap-southeast-2")

FIRE_LABELS = {"Fire", "Flame", "Bonfire", "Smoke", "Coal", "Charcoal", "Campfire",
               "Fireplace", "Hearth", "Stove", "Gas Stove", "Burner", "Grill",
               "Heater", "Space Heater", "Candle", "Oven", "Ember"}
ROOM_LABELS = {"Bedroom", "Bed", "Room", "Indoors", "Interior Design", "Couch",
               "Furniture", "Bathroom", "Home Decor"}
PEOPLE_LABELS = {"Person", "Human", "Baby", "Child", "Sleeping"}

CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Allow-Methods": "POST,OPTIONS",
    "Content-Type": "application/json",
}


def reply(code, body):
    return {"statusCode": code, "headers": CORS, "body": json.dumps(body)}


def lambda_handler(event, context):
    if event.get("requestContext", {}).get("http", {}).get("method") == "OPTIONS":
        return reply(200, {})
    try:
        raw = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw).decode()
        body = json.loads(raw)
        img = base64.b64decode(body["image"].split(",")[-1])
        answers = body.get("answers", {})
    except Exception as e:
        return reply(400, {"error": f"Bad request: {e}"})

    try:
        res = rek.detect_labels(Image={"Bytes": img}, MaxLabels=30, MinConfidence=70)
    except Exception as e:
        return reply(502, {"error": f"Rekognition failed: {e}"})

    labels = {l["Name"]: round(l["Confidence"], 1) for l in res["Labels"]}
    fire_seen = sorted(n for n in labels if n in FIRE_LABELS)
    room_seen = [n for n in labels if n in ROOM_LABELS]
    people_seen = [n for n in labels if n in PEOPLE_LABELS]

    fire = bool(fire_seen) or bool(answers.get("fireBurning"))
    closed = bool(answers.get("windowClosed"))
    sleeping = bool(answers.get("someoneSleeping"))
    indoors = bool(room_seen)

    reasons, actions = [], []
    if fire_seen:
        reasons.append(f"Heat/fire source detected in photo: {', '.join(fire_seen)}")
    elif answers.get("fireBurning"):
        reasons.append("You said a fire, coal or gas heater is burning")
    if closed:
        reasons.append("Window/door is closed - CO and smoke cannot escape")
    if sleeping:
        reasons.append("Someone will sleep here - CO poisoning gives no warning while asleep")
    if indoors:
        reasons.append("Photo looks like an indoor room")

    # Core safety rule: fire + closed room + sleeping = HIGH, always.
    if fire and closed and sleeping:
        level = "HIGH"
    elif fire and (closed or sleeping):
        level = "MEDIUM"
    elif fire:
        level = "LOW"
    else:
        level = "LOW"
        reasons.append("No fire or heater found in the photo")

    if level == "HIGH":
        actions = ["Put out the angithi/coal fire or switch off the gas heater before sleeping",
                   "Open a window or door at least a few inches",
                   "Never sleep in a closed room with a burning fire",
                   "If anyone has headache, dizziness or vomiting: go outside and call 112"]
        timer = 30
    elif level == "MEDIUM":
        actions = ["Keep a window open while the fire or heater is on",
                   "Do not leave it burning overnight",
                   "Start a SafeSigri timer so family is alerted if you don't check in"]
        timer = 60
    else:
        actions = ["Keep the room ventilated", "A CO alarm is the safest protection"]
        timer = 0

    return reply(200, {
        "riskLevel": level,
        "reasons": reasons,
        "actions": actions,
        "timerSuggestionMinutes": timer,
        "detectedLabels": labels,
        "people": people_seen,
        "note": "SafeSigri is not a CO detector. Use a CO alarm and ventilate.",
    })
