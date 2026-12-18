"""SafeSigri /analyze  (v3 - auto-detect + CO forecast)

Photo -> the AI fills in everything itself (no tickboxes):
  * fire / fuel source   (Amazon Rekognition labels -> coal, wood fire, gas, kerosene, heater, candle)
  * someone sleeping     (bed / pillow / blanket / couch in the room)
  * ventilation          (assumed CLOSED at night or in cold weather - the safe default)
  * room size            (assumed medium unless the user corrects it)
The user can correct any of these ("overrides"); every factor says where it came from: ai / you / assumed.

Then a physics model (single-zone mass balance, dC/dt = G/V - lambda*C) forecasts how carbon
monoxide would build up in that room over the night. This is an ESTIMATE, not a measurement -
real ppm comes from the optional SafeSigri sensor (ESP32 + MQ-7), see /hardware.

AWS services: Amazon Rekognition (vision), Amazon Polly (Hindi/English voice warning).
External: Open-Meteo (free weather API, no key).
Runtime: Python 3.12, region ap-southeast-2. Timeout: 20 s. Memory: 256 MB.

Request body (JSON):
{
  "image": "<base64 JPEG/PNG>",            # or "labels": {...} from a previous reply (re-score without a new photo)
  "overrides": {"fuel": "coal|wood|gas|kerosene|heater|candle|electric|none",
                "sleeping": true|false, "ventilation": "closed|slightly_open|open",
                "roomSize": "tiny|small|medium|large|outdoor"},
  "lat": 17.38, "lon": 78.48, "voice": true
}
"""
import base64
import json
import math
import re
import time
import urllib.request

import boto3

REGION = "ap-southeast-2"
rek = boto3.client("rekognition", region_name=REGION)
polly = boto3.client("polly", region_name=REGION)

# ---------------- knowledge tables ----------------
# CO emission rates are typical published orders of magnitude for unvented indoor burning.
FUELS = {
    "coal":     {"name": "Coal / angithi",            "g_per_h": 40.0, "points": 35, "plug": False},
    "wood":     {"name": "Open fire / wood",          "g_per_h": 25.0, "points": 32, "plug": False},
    "kerosene": {"name": "Kerosene heater",           "g_per_h": 2.5,  "points": 25, "plug": False},
    "gas":      {"name": "Gas (LPG) heater / stove",  "g_per_h": 1.5,  "points": 22, "plug": False},
    "heater":   {"name": "Room heater (type unclear)", "g_per_h": 1.5, "points": 18, "plug": True},
    "candle":   {"name": "Candle / diya",             "g_per_h": 0.1,  "points": 5,  "plug": False},
    "electric": {"name": "Electric heater (no flame)", "g_per_h": 0.0, "points": 0,  "plug": True},
    "none":     {"name": "No fire source",            "g_per_h": 0.0,  "points": 0,  "plug": False},
}
LABEL_FUEL = {  # Rekognition label -> fuel guess (most dangerous match wins)
    "Coal": "coal", "Charcoal": "coal", "Ember": "coal", "Ash": "coal", "Barbecue": "coal",
    "Grill": "coal", "Fire Pit": "coal", "Brazier": "coal",
    "Fire": "wood", "Flame": "wood", "Bonfire": "wood", "Campfire": "wood", "Fireplace": "wood",
    "Hearth": "wood", "Smoke": "wood", "Firewood": "wood",
    "Gas Stove": "gas", "Stove": "gas", "Burner": "gas", "Oven": "gas", "Lpg": "gas",
    "Heater": "heater", "Space Heater": "heater", "Radiator": "heater",
    "Candle": "candle", "Diya": "candle",
}
SLEEP_LABELS = {"Bed", "Bedroom", "Pillow", "Blanket", "Cushion", "Couch", "Mattress", "Sleeping", "Crib",
                "Bunk Bed", "Dorm Room", "Futon", "Nap", "Resting", "Lying Down", "Asleep", "Quilt", "Duvet",
                "Bedding", "Bed Sheet", "Comforter", "Sleeping Bag", "Cot", "Hammock", "Sofa", "Mat", "Linen"}
ROOM_LABELS = {"Room", "Indoors", "Interior Design", "Furniture", "Living Room", "Housing", "Wall", "Floor"}
BOX_LABELS = set(LABEL_FUEL) | {"Person", "Bed", "Window", "Door", "Pillow", "Couch"}

VENT = {"closed": {"name": "Window & door closed", "ach": 0.3, "points": 25},
        "slightly_open": {"name": "Window slightly open", "ach": 1.5, "points": 10},
        "open": {"name": "Window open", "ach": 5.0, "points": 0},
        "outdoor": {"name": "Open air (outdoors)", "ach": 30.0, "points": 0}}
ROOMS = {"tiny": {"name": "Very small space (~10 m³)", "m3": 10, "points": 10},
         "small": {"name": "Small room (~20 m³)", "m3": 20, "points": 5},
         "medium": {"name": "Medium room (~35 m³)", "m3": 35, "points": 0},
         "large": {"name": "Large room / hall (~80 m³)", "m3": 80, "points": 0},
         "outdoor": {"name": "Outdoors", "m3": 1000, "points": 0}}

# scene understanding from Rekognition labels
OUTDOOR_STRONG = {"Outdoors", "Nature", "Garden", "Yard", "Park", "Lawn", "Field", "Landscape", "Backyard",
                  "Countryside", "Street", "Road", "Scenery", "Forest", "Grass", "Sky", "Path", "Sidewalk",
                  "Courtyard", "Terrace", "Balcony", "Patio", "Rural", "Farm", "Woodland", "Highway"}
INDOOR_HINTS = {"Indoors", "Room", "Bedroom", "Living Room", "Interior Design", "Ceiling", "Wall", "Floor",
                "Bathroom", "Kitchen", "Furniture", "Bed", "Couch", "Library", "Classroom", "Office", "Corridor"}
OUTSIDE_VIEW = {"Sky", "Tree", "Cloud", "Outdoors", "Nature", "Garden", "Plant", "Vegetation", "Building",
                "City", "Daylight", "Sunlight", "Balcony", "Grass", "Scenery"}
OPENING_LABELS = {"Window", "Door", "French Door", "Skylight", "Balcony", "Doorway", "Windowsill"}
TINY_ROOMS = {"Bathroom", "Toilet", "Shower", "Closet", "Elevator", "Car", "Vehicle", "Tent", "Shack", "Hut",
              "Cubicle", "Pantry", "Storage Room", "Bathtub", "Wardrobe"}
SMALL_ROOMS = {"Kitchen", "Dorm Room", "Corridor", "Hallway", "Alcove", "Cabin", "Bunk Bed", "Staircase",
               "Basement", "Attic", "Shed", "Garage"}
LARGE_ROOMS = {"Hall", "Lobby", "Library", "Classroom", "Auditorium", "Restaurant", "Gym", "Cafeteria",
               "Warehouse", "Factory", "Indoor Court", "Banquet Hall", "Conference Room", "Church", "Temple",
               "Theater", "Stadium", "Shopping Mall", "Airport"}

MG_PER_PPM = 1.145      # 1 ppm CO = 1.145 mg/m3 at 25 C
WARN, DANGER = 35, 50   # ppm  (50 ppm = where home CO alarms start sounding)

CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "Content-Type",
        "Access-Control-Allow-Methods": "POST,OPTIONS", "Content-Type": "application/json"}

VOICE = {
    "HIGH": ("सावधान! इस कमरे में कार्बन मोनोऑक्साइड का बड़ा खतरा है। "
             "सोने से पहले अंगीठी बुझाइए और खिड़की खोलिए। "
             "Warning. High carbon monoxide risk. Put out the fire and open a window before you sleep."),
    "MEDIUM": ("ध्यान दीजिए। अंगीठी या हीटर जलते समय खिड़की खुली रखिए। "
               "Caution. Keep a window open while the fire or heater is on."),
}


def reply(code, body):
    return {"statusCode": code, "headers": CORS, "body": json.dumps(body, ensure_ascii=False)}


# ---------------- CO physics model ----------------
def co_ppm(t_h, g_mg_h, v_m3, ach):
    """CO concentration (ppm) after t_h hours: C(t) = Css * (1 - e^(-ach*t)), Css = G / (ach*V)."""
    if g_mg_h <= 0 or t_h <= 0:
        return 0.0
    css = g_mg_h / (ach * v_m3)
    return css * (1 - math.exp(-ach * t_h)) / MG_PER_PPM


def minutes_to(ppm, g_mg_h, v_m3, ach):
    """Minutes until the room reaches `ppm` (None if it never does)."""
    if g_mg_h <= 0:
        return None
    css_ppm = g_mg_h / (ach * v_m3) / MG_PER_PPM
    if ppm >= css_ppm:
        return None
    return round(-math.log(1 - ppm / css_ppm) / ach * 60, 1)


def symptoms(ppm):
    if ppm < 9:
        return "Normal indoor level"
    if ppm < 35:
        return "Raised - ventilate the room"
    if ppm < 100:
        return "Headache possible after a few hours"
    if ppm < 400:
        return "Headache, nausea within 1-2 hours"
    if ppm < 800:
        return "Dizziness, vomiting; life-threatening after ~3 hours"
    return "Unconsciousness and death possible within 1-2 hours"


# ---------------- helpers ----------------
def get_weather(lat, lon):
    try:
        url = ("https://api.open-meteo.com/v1/forecast?latitude=%.3f&longitude=%.3f"
               "&current=temperature_2m,relative_humidity_2m&timezone=auto" % (float(lat), float(lon)))
        with urllib.request.urlopen(url, timeout=3) as r:
            cur = json.loads(r.read().decode()).get("current", {})
        return {"tempC": cur.get("temperature_2m"), "humidity": cur.get("relative_humidity_2m")}
    except Exception:
        return None


def speak(level):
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


def run_vision(img, img_w=0, img_h=0):
    """Rekognition labels + boxes, plus derived signals (keys starting with '_')."""
    res = rek.detect_labels(Image={"Bytes": img}, MaxLabels=60, MinConfidence=55)
    labels, boxes = {}, []
    for l in res["Labels"]:
        name, conf = l["Name"], round(l["Confidence"], 1)
        labels[name] = conf
        inst = [i for i in l.get("Instances", []) if i.get("BoundingBox")]
        if name == "Person":
            labels["_people"] = float(len(inst))
            if img_w and img_h:
                # lying down: box clearly wider than tall AND not a huge close-up of a face/torso
                lying = [i for i in inst
                         if i["BoundingBox"]["Width"] * img_w >= 1.5 * i["BoundingBox"]["Height"] * img_h
                         and i["BoundingBox"]["Height"] <= 0.6]
                if lying:
                    labels["_lying"] = float(len(lying))
        if name == "Bed" and inst:
            labels["_bedArea"] = round(max(i["BoundingBox"]["Width"] * i["BoundingBox"]["Height"] for i in inst), 3)
        if name in BOX_LABELS:
            for i in inst:
                bb = i["BoundingBox"]
                boxes.append({"label": name, "confidence": round(i.get("Confidence", conf), 1),
                              "hazard": bool(LABEL_FUEL.get(name)),
                              "box": {k: round(bb[k], 4) for k in ("Left", "Top", "Width", "Height")}})
    if labels.get("_people"):
        try:   # closed eyes (high confidence) = asleep
            faces = rek.detect_faces(Image={"Bytes": img}, Attributes=["ALL"]).get("FaceDetails", [])
            labels["_faces"] = float(len(faces))
            closed = [f for f in faces if f.get("EyesOpen", {}).get("Value") is False
                      and f["EyesOpen"].get("Confidence", 0) >= 90]
            if closed:
                labels["_eyesClosed"] = float(len(closed))
                labels["_eyesClosedConf"] = round(max(f["EyesOpen"]["Confidence"] for f in closed), 1)
        except Exception as e:
            print("detect_faces failed", e)
    return labels, boxes


def detect(labels, weather, hour_ist):
    """What the AI concludes from the labels (before any user correction)."""
    order = ["coal", "wood", "kerosene", "gas", "heater", "candle"]
    fuel, ev = "none", None
    for name, conf in sorted(labels.items(), key=lambda kv: -kv[1]):
        f = LABEL_FUEL.get(name)
        if f and (fuel == "none" or order.index(f) < order.index(fuel)):
            fuel, ev = f, f"{name} {conf}%"
    det = {"fuel": {"value": fuel, "source": "ai",
                    "evidence": ev or "No flame, coal or heater visible"}}

    asleep_lbl = [n for n in ("Sleeping", "Nap", "Asleep", "Resting", "Lying Down") if labels.get(n, 0) >= 70]
    bed_hits = sorted((n for n in labels if n in SLEEP_LABELS and n not in ("Sleeping", "Nap", "Asleep", "Resting", "Lying Down")),
                      key=lambda n: -labels[n])
    if labels.get("_eyesClosed"):
        det["sleeping"] = {"value": "asleep", "source": "ai",
                           "evidence": f"Eyes closed ({labels.get('_eyesClosedConf', 90)}%)"}
    elif asleep_lbl:
        det["sleeping"] = {"value": "asleep", "source": "ai", "evidence": f"{asleep_lbl[0]} {labels[asleep_lbl[0]]}%"}
    elif labels.get("_lying") and bed_hits:
        det["sleeping"] = {"value": "asleep", "source": "ai", "evidence": f"Person lying on {bed_hits[0].lower()}"}
    elif labels.get("_lying"):
        det["sleeping"] = {"value": "asleep", "source": "ai", "evidence": "Person lying down"}
    elif bed_hits:
        det["sleeping"] = {"value": "bed", "source": "ai",
                           "evidence": f"{bed_hits[0]} {labels[bed_hits[0]]}% - no one asleep in the photo"}
    else:
        det["sleeping"] = {"value": "none", "source": "ai", "evidence": "No bed and no sleeping person"}

    c = lambda n: labels.get(n, 0)
    best = lambda names: max(((n, labels[n]) for n in names if n in labels), key=lambda x: x[1], default=(None, 0))

    # 1) Indoors or outdoors?
    out_n, out_c = best(OUTDOOR_STRONG)
    in_n, in_c = best(INDOOR_HINTS)
    strong_out = [n for n in OUTDOOR_STRONG if c(n) >= 65]
    outdoor = (c("Outdoors") >= 70 and c("Indoors") < 60) or (len(strong_out) >= 2 and in_c < 60) \
        or (out_c >= 80 and in_c < 50)
    if outdoor:
        det["ventilation"] = {"value": "outdoor", "source": "ai", "evidence": f"Open air: {out_n} {out_c}%"}
        det["roomSize"] = {"value": "outdoor", "source": "ai", "evidence": f"{out_n} {out_c}%"}
        if det["sleeping"]["value"] == "bed":
            det["sleeping"] = {"value": "none", "source": "ai", "evidence": "Outdoor scene"}
        return det

    # 2) Window / door: can we see outside through it?
    open_n, open_c = best(OPENING_LABELS)
    view = [n for n in OUTSIDE_VIEW if c(n) >= 60]
    strong_view = [n for n in view if c(n) >= 75 and n in {"Sky", "Tree", "Cloud", "Outdoors", "Nature", "Garden", "Scenery", "Daylight", "Sunlight"}]
    if open_n and view:
        vn = max(view, key=c)
        det["ventilation"] = {"value": "open", "source": "ai",
                              "evidence": f"{open_n} {open_c}% with outside view ({vn} {c(vn)}%)"}
    elif strong_view:                    # we can see outside from inside -> there is an opening
        vn = max(strong_view, key=c)
        det["ventilation"] = {"value": "open", "source": "ai",
                              "evidence": f"Outside visible from inside ({vn} {c(vn)}%) - window/door open"}
    elif open_n:
        det["ventilation"] = {"value": "closed", "source": "assumed",
                              "evidence": f"{open_n} seen but no outside view - looks shut. Tap if it's open"}
    else:
        cold = weather and weather.get("tempC") is not None and weather["tempC"] < 18
        night = hour_ist >= 19 or hour_ist < 7
        why = "cold night" if (cold and night) else "cold weather" if cold else "night time" if night else "safe default"
        det["ventilation"] = {"value": "closed", "source": "assumed",
                              "evidence": f"No open window seen ({why}). Tap if a window is open"}

    # 3) Room size from the kind of room + how many people are in it
    tn_n, tn_c = best(TINY_ROOMS)
    sm_n, sm_c = best(SMALL_ROOMS)
    lg_n, lg_c = best(LARGE_ROOMS)
    if c("_people") >= 8 and not sm_n and not tn_n:
        lg_n, lg_c = f"{int(c('_people'))} people", 90
    if tn_n and tn_c >= max(sm_c, lg_c):
        det["roomSize"] = {"value": "tiny", "source": "ai", "evidence": f"{tn_n} {tn_c}%"}
    elif lg_n and lg_c >= sm_c:
        det["roomSize"] = {"value": "large", "source": "ai", "evidence": f"{lg_n} {lg_c}%"}
    elif c("_bedArea") >= 0.45:
        det["roomSize"] = {"value": "small", "source": "ai", "evidence": "Bed fills most of the room"}
    elif sm_n:
        det["roomSize"] = {"value": "small", "source": "ai", "evidence": f"{sm_n} {sm_c}%"}
    elif c("Bed") >= 60 or c("Bedroom") >= 60:
        det["roomSize"] = {"value": "medium", "source": "ai", "evidence": "Bedroom-sized (bed seen)"}
    else:
        det["roomSize"] = {"value": "medium", "source": "assumed", "evidence": "Typical room"}
    return det


def mark_confirm(det):
    """Things a single photo can't prove (window glass open? room volume?) -> ask for a one-tap confirm."""
    for k in ("ventilation", "roomSize"):
        v = det[k]
        v["confirm"] = v["source"] != "you" and v["value"] != "outdoor"
    return det


def apply_overrides(det, ov):
    ov = ov or {}
    if ov.get("fuel") in FUELS:
        det["fuel"] = {"value": ov["fuel"], "source": "you", "evidence": "Set by you"}
    sl = ov.get("sleeping")
    if isinstance(sl, bool):
        sl = "asleep" if sl else "none"
    if sl in ("asleep", "bed", "none"):
        det["sleeping"] = {"value": sl, "source": "you", "evidence": "Set by you"}
    if ov.get("ventilation") in VENT:
        det["ventilation"] = {"value": ov["ventilation"], "source": "you", "evidence": "Set by you"}
    if ov.get("roomSize") in ROOMS:
        det["roomSize"] = {"value": ov["roomSize"], "source": "you", "evidence": "Set by you"}
    return det


def lambda_handler(event, context):
    method = (event.get("requestContext", {}).get("http", {}).get("method") or event.get("httpMethod"))
    if method == "OPTIONS":
        return reply(200, {})
    t0 = time.time()
    try:
        raw = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw).decode()
        body = json.loads(raw)
    except Exception as e:
        return reply(400, {"error": f"Bad request: {e}"})

    boxes = []
    if body.get("image"):
        try:
            labels, boxes = run_vision(base64.b64decode(body["image"].split(",")[-1]),
                                       int(body.get("imgW") or 0), int(body.get("imgH") or 0))
        except Exception as e:
            return reply(502, {"error": f"Rekognition failed: {e}"})
    elif isinstance(body.get("labels"), dict):
        labels = {str(k): float(v) for k, v in body["labels"].items()}
    else:
        return reply(400, {"error": "Send an image (or labels from a previous scan)"})

    weather = get_weather(body["lat"], body["lon"]) if body.get("lat") is not None and body.get("lon") is not None else None
    hour_ist = time.gmtime(time.time() + 19800).tm_hour

    det = mark_confirm(apply_overrides(detect(labels, weather, hour_ist), body.get("overrides")))
    fuel = FUELS[det["fuel"]["value"]]
    vent = VENT[det["ventilation"]["value"]]
    room = ROOMS[det["roomSize"]["value"]]
    sleeping = det["sleeping"]["value"] in ("asleep", "bed")   # someone will sleep in this room

    # ---- CO forecast (physics model) ----
    g = fuel["g_per_h"] * 1000.0  # mg/h
    forecast = [{"h": h, "ppm": round(co_ppm(h, g, room["m3"], vent["ach"]), 1)}
                for h in (0, 0.25, 0.5, 1, 1.5, 2, 3, 4, 5, 6, 7, 8)]
    peak = forecast[-1]["ppm"]
    co = {"forecast": forecast, "ppm1h": round(co_ppm(1, g, room["m3"], vent["ach"]), 1), "ppm8h": peak,
          "minutesToWarn": minutes_to(WARN, g, room["m3"], vent["ach"]),
          "minutesToDanger": minutes_to(DANGER, g, room["m3"], vent["ach"]),
          "symptoms8h": symptoms(peak), "warnPpm": WARN, "dangerPpm": DANGER,
          "model": {"fuel": det["fuel"]["value"], "gMgPerHour": g, "volumeM3": room["m3"],
                    "ach": vent["ach"], "plugControllable": fuel["plug"]},
          "note": "Estimate from a room ventilation model - not a measurement. Use a CO alarm or the SafeSigri sensor."}

    # ---- explainable score ----
    tag = {"ai": "AI", "you": "you", "assumed": "assumed"}
    breakdown = []

    def add(factor, pts, detail, src):
        if pts:
            breakdown.append({"factor": factor, "points": pts, "detail": detail, "source": src})

    has_fuel = fuel["g_per_h"] > 0
    outdoor = det["ventilation"]["value"] == "outdoor"
    if not has_fuel:
        breakdown.append({"factor": "No fire or fuel burning", "points": 0,
                          "detail": det["fuel"]["evidence"] + " - carbon monoxide can't build up", "source": tag[det["fuel"]["source"]]})
    else:
        pts = fuel["points"]
        m = re.search(r"([0-9.]+)%", det["fuel"]["evidence"]) if det["fuel"]["source"] == "ai" else None
        if m:                                   # less sure AI -> fewer points
            pts = round(pts * (0.7 + 0.3 * float(m.group(1)) / 100))
        add(fuel["name"], pts, det["fuel"]["evidence"], tag[det["fuel"]["source"]])
    if outdoor:
        breakdown.append({"factor": "Open air", "points": 0, "detail": det["ventilation"]["evidence"] + " - CO spreads out",
                          "source": tag[det["ventilation"]["source"]]})
    elif has_fuel:
        add(vent["name"], vent["points"], det["ventilation"]["evidence"], tag[det["ventilation"]["source"]])
        add(room["name"], room["points"], "Less air - CO builds up faster", tag[det["roomSize"]["source"]])
    if has_fuel and not outdoor:
        if det["sleeping"]["value"] == "asleep":
            add("Person sleeping now", 20, det["sleeping"]["evidence"], tag[det["sleeping"]["source"]])
        elif det["sleeping"]["value"] == "bed":
            add("Bed in this room - someone may sleep here", 12, det["sleeping"]["evidence"], tag[det["sleeping"]["source"]])
    if has_fuel and not outdoor and weather and weather.get("tempC") is not None:
        t = weather["tempC"]
        if t < 12:
            add("Cold night outside", 10, f"{t} °C - people keep windows shut", "weather")
        elif t < 18:
            add("Cool night outside", 5, f"{t} °C", "weather")
    if has_fuel and not outdoor and (hour_ist >= 20 or hour_ist < 6):
        add("Night time", 5, "Most CO deaths happen during sleep", "clock")

    score = min(100, sum(b["points"] for b in breakdown))
    if peak >= 200 and sleeping:
        score = max(score, 85)
    elif peak >= DANGER and sleeping:
        score = max(score, 70)
    if peak < 9:                       # model says CO stays normal -> never above LOW
        score = min(score, 30)
    if not has_fuel or outdoor:
        score = min(score, 5 if outdoor else 10)
    level = "HIGH" if score >= 70 else "MEDIUM" if score >= 40 else "LOW"

    if level == "HIGH":
        actions = ["Put out the angithi / coal fire before sleeping - never sleep next to it",
                   "Open a window or door - cross-ventilation clears CO fastest",
                   "Turn on Night Guard: the alarm and family alert are your backup",
                   "Headache, dizziness or vomiting? Go outside now and call 112"]
        timer = 30
    elif level == "MEDIUM":
        actions = ["Keep a window open while the fire or heater is on",
                   "Don't leave it burning overnight",
                   "Turn on Night Guard so family is alerted if you don't check in"]
        timer = 60
    else:
        if det["ventilation"]["value"] == "outdoor":
            actions = ["Open air - carbon monoxide spreads out and can't build up",
                       "Never bring a burning angithi or grill inside to sleep",
                       "Scan the room where you'll actually sleep tonight"]
        elif fuel["g_per_h"] <= 0:
            actions = ["No fire or fuel burning - no CO risk right now",
                       "If you light an angithi, heater or stove later, scan again",
                       "A CO alarm is the best protection for every home"]
        else:
            actions = ["Risk is low - keep the window open while it burns",
                       "Put the fire out before you sleep",
                       "A CO alarm is the best protection for every home"]
        timer = 0

    found = sorted((n for n in labels if not n.startswith("_") and (n in ROOM_LABELS or n in SLEEP_LABELS or LABEL_FUEL.get(n)
                    or n in OPENING_LABELS or n in OUTDOOR_STRONG or n in SMALL_ROOMS or n in LARGE_ROOMS or n in TINY_ROOMS)),
                   key=lambda n: -labels[n])
    out = {"riskLevel": level, "score": score, "breakdown": breakdown, "actions": actions,
           "timerSuggestionMinutes": timer, "detected": det, "co": co, "boxes": boxes,
           "labels": labels, "seen": found[:8], "weather": weather,
           "note": "SafeSigri estimates risk. It is not a CO detector."}
    if body.get("voice", True) and level in VOICE and body.get("image"):
        audio = speak(level)
        if audio:
            out["audio"] = audio
    out["ms"] = int((time.time() - t0) * 1000)
    return reply(200, out)
