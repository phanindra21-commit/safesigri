"""SafeSigri /session (v3) - family contacts, Night Guard, I'm safe, live status, sensor readings, Autopilot.

AWS: Lambda, DynamoDB (users, sessions), SNS (family email alerts), Translate (falls back to built-in HI/TE text).
Runtime Python 3.12, ap-southeast-2, timeout 15 s.
Env: USERS_TABLE, SESSIONS_TABLE, TOPIC_ARN, STATUS_URL (optional)

POST {"action": ...}
  saveUser   {name, city, lat, lon, contacts:[email], webhooks:{heaterOff, fanOn}, userId?} -> {userId, contacts:[{email,status}]}
  startGuard {userId, minutes, riskLevel, score, model:{gMgPerHour, volumeM3, ach, plugControllable, fuel}, demo} -> {sessionId}
  imSafe     {sessionId}
  getStatus  {sessionId}            (also GET ?id=...)  -> session + live CO + devices + timeline
  reading    {deviceCode, ppm, tempC, humidity}      -> {relay, fan}   (ESP32 sensor kit)
"""
# ===== SafeSigri core (shared by /session and checkMissed) =====
# Generated into both Lambdas by tools/build_lambdas.py - edit this file, then rebuild.
import json
import math
import os
import time
import urllib.request
from decimal import Decimal

import boto3

REGION = "ap-southeast-2"
ddb = boto3.resource("dynamodb", region_name=REGION)
sns = boto3.client("sns", region_name=REGION)
translate = boto3.client("translate", region_name=REGION)
SESSIONS = ddb.Table(os.environ.get("SESSIONS_TABLE", "safesigri-sessions"))
TOPIC_ARN = os.environ.get("TOPIC_ARN", "")
STATUS_URL = os.environ.get("STATUS_URL", "")

MG_PER_PPM = 1.145          # 1 ppm CO = 1.145 mg/m3
WARN_PPM, DANGER_PPM = 35, 50
FAN_EXTRA_ACH = 6.0         # an exhaust fan adds ~6 air changes per hour
SENSOR_FRESH_S = 180        # a sensor reading older than 3 min is ignored


def now():
    return int(time.time())


def ist(ts):
    return time.strftime("%I:%M %p", time.gmtime(int(ts) + 19800)) + " IST"


def dec(o):
    """Python floats -> Decimal for DynamoDB."""
    if isinstance(o, float):
        return Decimal(str(round(o, 4)))
    if isinstance(o, dict):
        return {k: dec(v) for k, v in o.items()}
    if isinstance(o, list):
        return [dec(x) for x in o]
    return o


def clean(o):
    """DynamoDB Decimals -> int/float for JSON."""
    if isinstance(o, list):
        return [clean(x) for x in o]
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, Decimal):
        return int(o) if o % 1 == 0 else float(o)
    return o


# ---------- CO model ----------
def _ppm(t_h, g, v, ach):
    if g <= 0 or t_h <= 0:
        return 0.0
    return g / (ach * v) * (1 - math.exp(-ach * t_h)) / MG_PER_PPM


def estimate_ppm(s, t_now):
    """Estimated CO in the room now. After Autopilot: fan adds ventilation, a plug-controlled heater stops."""
    m = s.get("model") or {}
    g, v, ach = float(m.get("g", 0)), float(m.get("v", 35)), float(m.get("ach", 0.3))
    speed = float(s.get("speed", 1))
    start = int(s["startedAt"])
    ap = s.get("autopilotAt")
    if not ap or t_now <= int(ap):
        return _ppm((t_now - start) / 3600 * speed, g, v, ach)
    ap = int(ap)
    c0 = _ppm((ap - start) / 3600 * speed, g, v, ach)
    g2 = 0.0 if m.get("plug") else g
    ach2 = ach + FAN_EXTRA_ACH
    css2 = g2 / (ach2 * v) / MG_PER_PPM
    return css2 + (c0 - css2) * math.exp(-ach2 * (t_now - ap) / 3600 * speed)


def level_of(ppm):
    return "SAFE" if ppm < 10 else "WARNING" if ppm < WARN_PPM else "DANGER"


def current_co(s, t_now):
    sen = s.get("sensor")
    if sen and t_now - int(sen.get("t", 0)) <= SENSOR_FRESH_S:
        ppm, src = float(sen.get("ppm", 0)), "sensor"
    else:
        ppm, src = estimate_ppm(s, t_now), "estimate"
    return {"ppm": round(ppm, 1), "source": src, "level": level_of(ppm)}


# ---------- alert text (EN + HI + TE) ----------
def tr(text, lang):
    try:
        return translate.translate_text(Text=text, SourceLanguageCode="en",
                                        TargetLanguageCode=lang)["TranslatedText"]
    except Exception as e:
        print("Translate failed", lang, e)
        return None


def _who(s):
    return s.get("name", "Your family member"), s.get("city", "")


def missed_texts(s):
    name, city = _who(s)
    c_en = f" in {city}" if city else ""
    c_x = f" ({city})" if city else ""
    lvl, sc = s.get("riskLevel", "?"), s.get("score", "?")
    a, b = ist(s["startedAt"]), ist(s["deadline"])
    risk_hi = {"HIGH": "उच्च", "MEDIUM": "मध्यम", "LOW": "कम"}.get(str(lvl), str(lvl))
    risk_te = {"HIGH": "అధికం", "MEDIUM": "మధ్యస్థం", "LOW": "తక్కువ"}.get(str(lvl), str(lvl))
    en = (f"URGENT: {name}{c_en} started a SafeSigri Night Guard at {a} (room risk: {lvl}, score {sc}/100) "
          f"but did not check in by {b}. Please call them now. If there is no answer, check on them in person "
          f"and open the windows. Carbon monoxide can cause headache, dizziness and unconsciousness. Emergency: call 112.")
    hi = (f"तत्काल: {name}{c_x} ने {a} पर SafeSigri नाइट गार्ड शुरू किया (कमरे का जोखिम: {risk_hi}, स्कोर {sc}/100), "
          f"लेकिन {b} तक चेक-इन नहीं किया। कृपया अभी उन्हें फ़ोन करें। जवाब न मिले तो खुद जाकर देखें और खिड़कियाँ खोलें। "
          f"कार्बन मोनोऑक्साइड से सिरदर्द, चक्कर और बेहोशी हो सकती है। आपातकाल: 112 पर कॉल करें।")
    te = (f"అత్యవసరం: {name}{c_x} {a} కు SafeSigri నైట్ గార్డ్‌ను ప్రారంభించారు (గది ప్రమాదం: {risk_te}, స్కోర్ {sc}/100), "
          f"కానీ {b} లోపు చెక్-ఇన్ చేయలేదు. దయచేసి వెంటనే వారికి ఫోన్ చేయండి. సమాధానం లేకపోతే, స్వయంగా వెళ్లి చూసి కిటికీలు తెరవండి. "
          f"కార్బన్ మోనాక్సైడ్ వల్ల తలనొప్పి, తల తిరగడం, స్పృహ కోల్పోవడం జరగవచ్చు. అత్యవసరం: 112 కు కాల్ చేయండి.")
    return en, hi, te


def danger_texts(s, ppm, src):
    name, city = _who(s)
    c_en = f" in {city}" if city else ""
    c_x = f" ({city})" if city else ""
    p = int(round(ppm))
    how_en = "measured by the SafeSigri sensor" if src == "sensor" else "estimated by SafeSigri"
    how_hi = "SafeSigri सेंसर द्वारा मापा गया" if src == "sensor" else "SafeSigri का अनुमान"
    how_te = "SafeSigri సెన్సార్ కొలిచింది" if src == "sensor" else "SafeSigri అంచనా"
    en = (f"DANGER: Carbon monoxide near {name}{c_en} has reached about {p} ppm ({how_en}). "
          f"SafeSigri Autopilot has switched OFF the heater plug, switched ON the exhaust fan and sounded the alarm on their phone. "
          f"Call them NOW. If there is no answer, go there, open all windows and doors and get everyone outside. "
          f"A coal or wood fire cannot be switched off remotely - it must be removed. Emergency: call 112.")
    hi = (f"खतरा: {name}{c_x} के पास कार्बन मोनोऑक्साइड लगभग {p} ppm तक पहुँच गया है ({how_hi})। "
          f"SafeSigri ऑटोपायलट ने हीटर प्लग बंद किया, एग्ज़ॉस्ट फ़ैन चालू किया और उनके फ़ोन पर अलार्म बजाया। "
          f"उन्हें अभी फ़ोन करें। जवाब न मिले तो वहाँ जाइए, सभी खिड़की-दरवाज़े खोलिए और सबको बाहर निकालिए। "
          f"कोयले या लकड़ी की आग दूर से बंद नहीं हो सकती, उसे हटाना ज़रूरी है। आपातकाल: 112 पर कॉल करें।")
    te = (f"ప్రమాదం: {name}{c_x} దగ్గర కార్బన్ మోనాక్సైడ్ సుమారు {p} ppm కు చేరింది ({how_te}). "
          f"SafeSigri ఆటోపైలట్ హీటర్ ప్లగ్‌ను ఆపింది, ఎగ్జాస్ట్ ఫ్యాన్‌ను ఆన్ చేసింది, వారి ఫోన్‌లో అలారం మోగించింది. "
          f"వెంటనే వారికి ఫోన్ చేయండి. సమాధానం లేకపోతే అక్కడికి వెళ్లి అన్ని కిటికీలు, తలుపులు తెరిచి అందరినీ బయటకు తీసుకురండి. "
          f"బొగ్గు లేదా కట్టెల మంటను దూరం నుంచి ఆపలేము - దాన్ని తీసివేయాలి. అత్యవసరం: 112 కు కాల్ చేయండి.")
    return en, hi, te


def publish(s, subject, en, hi, te):
    if not TOPIC_ARN:
        return
    parts = ["English:\n" + en,
             "हिन्दी:\n" + (tr(en, "hi") or hi),
             "తెలుగు:\n" + (tr(en, "te") or te)]
    if STATUS_URL:
        parts.append(f"Live status: {STATUS_URL}?id={s['sessionId']}")
    parts.append("SafeSigri estimates risk and is not a certified CO detector. Sent automatically by SafeSigri.")
    sns.publish(TopicArn=TOPIC_ARN, Subject=subject[:99], Message="\n\n".join(parts),
                MessageAttributes={"userId": {"DataType": "String", "StringValue": s["userId"]}})


# ---------- Autopilot ----------
def _webhook(url, action, ppm, sid):
    if not url or not str(url).startswith("https://"):
        return None
    try:
        data = json.dumps({"event": "safesigri_autopilot", "action": action,
                           "ppm": round(ppm, 1), "sessionId": sid}).encode()
        req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status
    except Exception as e:
        print("webhook failed", action, e)
        return 0


def trigger_autopilot(s, ppm, src):
    """CO crossed the danger line: cut the heater, start the fan, alarm, alert family. Runs once per session."""
    t = now()
    sid = s["sessionId"]
    ev = [{"t": t, "event": f"CO {int(round(ppm))} ppm ({src}) crossed {DANGER_PPM} ppm - Autopilot ON"},
          {"t": t, "event": "Phone alarm + voice warning sounded"}]
    try:
        SESSIONS.update_item(
            Key={"sessionId": sid},
            UpdateExpression=("SET autopilotAt = :t, autopilotPpm = :p, devices = :d, "
                              "timeline = list_append(timeline, :ev)"),
            ConditionExpression="attribute_not_exists(autopilotAt) AND #s = :active",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":t": t, ":p": dec(float(ppm)), ":active": "ACTIVE",
                                       ":d": {"heater": "OFF", "fan": "ON", "alarm": "ON"}, ":ev": ev})
    except Exception as e:
        print("autopilot already done or session closed", sid, e)
        return False
    hooks = s.get("webhooks") or {}
    results = []
    for action, key, label in (("heater_off", "heaterOff", "Heater plug -> OFF"),
                               ("fan_on", "fanOn", "Exhaust fan -> ON")):
        code = _webhook(hooks.get(key), action, ppm, sid)
        how = "simulated - no smart plug linked" if code is None else ("smart plug confirmed" if code and code < 400 else "smart plug did not respond")
        results.append({"t": now(), "event": f"{label} ({how})"})
    results.append({"t": now(), "event": "Family alerted: CO DANGER email (EN/HI/TE)"})
    SESSIONS.update_item(Key={"sessionId": sid}, UpdateExpression="SET timeline = list_append(timeline, :ev)",
                         ExpressionAttributeValues={":ev": results})
    try:
        en, hi, te = danger_texts(s, ppm, src)
        publish(s, f"SafeSigri DANGER: CO rising near {s.get('name', 'family member')} - Autopilot acted", en, hi, te)
    except Exception as e:
        print("danger publish failed", e)
    return True


def evaluate(s, t_now=None):
    """Check one ACTIVE session: fire Autopilot if CO is dangerous. Returns current CO info."""
    t_now = t_now or now()
    co = current_co(s, t_now)
    if s.get("status") == "ACTIVE" and not s.get("autopilotAt") and co["ppm"] >= DANGER_PPM:
        if trigger_autopilot(s, co["ppm"], co["source"]):
            co["autopilotJustFired"] = True
    return co
# ===== end core =====


# ===== /session handler (SafeSigri v3) =====
import base64
import uuid

USERS = ddb.Table(os.environ.get("USERS_TABLE", "safesigri-users"))

CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "Content-Type",
        "Access-Control-Allow-Methods": "GET,POST,OPTIONS", "Content-Type": "application/json"}


def reply(code, body):
    return {"statusCode": code, "headers": CORS, "body": json.dumps(clean(body), ensure_ascii=False)}


def ensure_subscription(email, user_id):
    """One email can follow many SafeSigri users / devices: merge user ids into the existing filter."""
    try:
        pages = sns.get_paginator("list_subscriptions_by_topic").paginate(TopicArn=TOPIC_ARN)
        for page in pages:
            for sub in page.get("Subscriptions", []):
                if sub.get("Protocol") != "email" or sub.get("Endpoint", "").lower() != email:
                    continue
                arn = sub.get("SubscriptionArn", "")
                if not arn.startswith("arn:"):          # PendingConfirmation
                    return "pending"
                attrs = sns.get_subscription_attributes(SubscriptionArn=arn).get("Attributes", {})
                fp_raw = attrs.get("FilterPolicy")
                if not fp_raw:                           # no filter -> already receives every alert
                    return "confirmed"
                fp = json.loads(fp_raw)
                ids = fp.get("userId", [])
                if user_id not in ids:
                    fp["userId"] = (ids + [user_id])[-100:]
                    sns.set_subscription_attributes(SubscriptionArn=arn, AttributeName="FilterPolicy",
                                                    AttributeValue=json.dumps(fp))
                return "confirmed"
        sns.subscribe(TopicArn=TOPIC_ARN, Protocol="email", Endpoint=email,
                      Attributes={"FilterPolicy": json.dumps({"userId": [user_id]})})
        return "pending"
    except Exception as e:
        print("subscription problem", email, e)
        return "error"


def save_user(b):
    contacts = [c.strip().lower() for c in b.get("contacts", []) if "@" in str(c)][:5]
    if not contacts:
        return reply(400, {"error": "Add at least one family email"})
    user_id = b.get("userId") or uuid.uuid4().hex[:12]
    hooks = {k: str(v)[:400] for k, v in (b.get("webhooks") or {}).items()
             if k in ("heaterOff", "fanOn") and str(v).startswith("https://")}
    item = {"userId": user_id, "name": str(b.get("name", "Friend"))[:60],
            "city": str(b.get("city", ""))[:60], "contacts": contacts, "webhooks": hooks, "createdAt": now()}
    if b.get("lat") is not None and b.get("lon") is not None:
        item["lat"] = Decimal(str(b["lat"]))
        item["lon"] = Decimal(str(b["lon"]))
    old = USERS.get_item(Key={"userId": user_id}).get("Item") or {}
    for k in ("activeSessionId", "sensor"):
        if k in old:
            item[k] = old[k]
    USERS.put_item(Item=item)
    status = [{"email": e, "status": ensure_subscription(e, user_id) if TOPIC_ARN else "error"} for e in contacts]
    return reply(200, {"userId": user_id, "contacts": status,
                       "note": "Pending emails must click 'Confirm subscription' in the AWS email once."})


def start_guard(b):
    user_id = b.get("userId")
    user = USERS.get_item(Key={"userId": user_id}).get("Item") if user_id else None
    if not user:
        return reply(404, {"error": "Add your family contacts first"})
    minutes = max(1, min(int(b.get("minutes", 30)), 720))
    m = b.get("model") or {}
    model = {"g": float(m.get("gMgPerHour", 0)), "v": float(m.get("volumeM3", 35)),
             "ach": max(0.1, float(m.get("ach", 0.3))), "plug": bool(m.get("plugControllable", False)),
             "fuel": str(m.get("fuel", "none"))}
    speed = 60 if b.get("demo") else 1
    sid = uuid.uuid4().hex[:12]
    t = now()
    item = {"sessionId": sid, "userId": user_id, "name": user.get("name", "Friend"), "city": user.get("city", ""),
            "status": "ACTIVE", "startedAt": t, "deadline": t + minutes * 60, "minutes": minutes,
            "riskLevel": str(b.get("riskLevel", "UNKNOWN")), "score": int(b.get("score", 0)),
            "model": dec(model), "speed": speed, "webhooks": user.get("webhooks", {}),
            "devices": {"heater": "ON", "fan": "OFF", "alarm": "OFF"},
            "timeline": [{"t": t, "event": f"Night Guard started ({minutes} min check-in)"
                                           + (" - demo mode, 1 min = 1 hour" if speed > 1 else "")
                                           + f", risk {b.get('riskLevel', '?')}"}]}
    SESSIONS.put_item(Item=item)
    USERS.update_item(Key={"userId": user_id}, UpdateExpression="SET activeSessionId = :s",
                      ExpressionAttributeValues={":s": sid})
    return reply(200, {"sessionId": sid, "deadline": item["deadline"], "status": "ACTIVE", "speed": speed})


def im_safe(b):
    sid = b.get("sessionId")
    if not sid:
        return reply(400, {"error": "sessionId required"})
    t = now()
    try:
        SESSIONS.update_item(
            Key={"sessionId": sid},
            UpdateExpression="SET #s = :safe, safeAt = :t, timeline = list_append(timeline, :ev)",
            ConditionExpression="attribute_exists(sessionId)",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":safe": "SAFE", ":t": t,
                                       ":ev": [{"t": t, "event": "Checked in: I'm safe"}]})
    except Exception as e:
        return reply(404, {"error": f"Session not found: {e}"})
    return reply(200, {"sessionId": sid, "status": "SAFE"})


def get_status(sid):
    if not sid:
        return reply(400, {"error": "sessionId required"})
    s = SESSIONS.get_item(Key={"sessionId": sid}).get("Item")
    if not s:
        return reply(404, {"error": "Session not found"})
    t = now()
    co = evaluate(s, t)
    if co.get("autopilotJustFired"):
        s = SESSIONS.get_item(Key={"sessionId": sid}).get("Item")
    for k in ("userId", "webhooks"):
        s.pop(k, None)
    s["co"] = co
    s["now"] = t
    s["thresholds"] = {"warn": WARN_PPM, "danger": DANGER_PPM}
    return reply(200, s)


def reading(b):
    """Readings from the optional SafeSigri sensor (ESP32 + MQ-7 + DHT22 + relay)."""
    user_id = b.get("deviceCode") or b.get("userId")
    user = USERS.get_item(Key={"userId": user_id}).get("Item") if user_id else None
    if not user:
        return reply(404, {"error": "Unknown device code"})
    t = now()
    sen = {"ppm": dec(float(b.get("ppm", 0))), "t": t}
    for k in ("tempC", "humidity"):
        if b.get(k) is not None:
            sen[k] = dec(float(b[k]))
    USERS.update_item(Key={"userId": user_id}, UpdateExpression="SET sensor = :s",
                      ExpressionAttributeValues={":s": sen})
    relay, fan = "ON", "OFF"
    sid = user.get("activeSessionId")
    if sid:
        SESSIONS.update_item(Key={"sessionId": sid}, UpdateExpression="SET sensor = :s",
                             ExpressionAttributeValues={":s": sen})
        s = SESSIONS.get_item(Key={"sessionId": sid}).get("Item")
        if s:
            evaluate(s, t)
            s = SESSIONS.get_item(Key={"sessionId": sid}).get("Item")
            if s.get("autopilotAt") and s.get("status") != "SAFE":
                relay, fan = "OFF", "ON"
    return reply(200, {"relay": relay, "fan": fan, "dangerPpm": DANGER_PPM, "warnPpm": WARN_PPM})


def lambda_handler(event, context):
    method = (event.get("requestContext", {}).get("http", {}).get("method") or event.get("httpMethod") or "POST")
    if method == "OPTIONS":
        return reply(200, {})
    if method == "GET":
        qs = event.get("queryStringParameters") or {}
        return get_status(qs.get("sessionId") or qs.get("id"))
    try:
        raw = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw).decode()
        b = json.loads(raw)
    except Exception as e:
        return reply(400, {"error": f"Bad JSON: {e}"})
    action = b.get("action")
    try:
        if action == "saveUser":
            return save_user(b)
        if action in ("startGuard", "startTimer"):
            return start_guard(b)
        if action == "imSafe":
            return im_safe(b)
        if action == "getStatus":
            return get_status(b.get("sessionId"))
        if action == "reading":
            return reading(b)
        return reply(400, {"error": "Unknown action"})
    except Exception as e:
        print("ERROR", action, e)
        return reply(500, {"error": str(e)})
