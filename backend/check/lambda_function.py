"""SafeSigri checkMissed (v3) - runs every minute (EventBridge rule rate(1 minute)).
1) Autopilot: if a room's CO (live sensor, or the physics estimate) crosses 50 ppm -> heater plug OFF,
   exhaust fan ON, phone alarm, family DANGER email.  2) Missed check-in -> family email (EN/HI/TE).
Runtime Python 3.12, ap-southeast-2, timeout 30 s.
Env: SESSIONS_TABLE, TOPIC_ARN, STATUS_URL, GRACE_SECONDS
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


# ===== checkMissed handler (SafeSigri v3) - EventBridge rate(1 minute) =====
from boto3.dynamodb.conditions import Attr

GRACE = int(os.environ.get("GRACE_SECONDS", "30"))


def lambda_handler(event, context):
    t = now()
    items = SESSIONS.scan(FilterExpression=Attr("status").eq("ACTIVE")).get("Items", [])
    autopilot, alerted = [], []
    for s in items:
        sid = s["sessionId"]
        # 1) Autopilot: CO (sensor or estimate) crossed the danger line
        try:
            if evaluate(s, t).get("autopilotJustFired"):
                autopilot.append(sid)
        except Exception as e:
            print("evaluate failed", sid, e)
        # 2) Missed check-in -> family alert (once)
        if int(s["deadline"]) >= t - GRACE:
            continue
        try:
            SESSIONS.update_item(
                Key={"sessionId": sid},
                UpdateExpression="SET #s = :a, alertedAt = :t, timeline = list_append(timeline, :ev)",
                ConditionExpression="#s = :active",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":a": "ALERTED", ":t": t, ":active": "ACTIVE",
                                           ":ev": [{"t": t, "event": "Missed check-in - family alerted (EN/HI/TE email)"}]})
        except Exception as e:
            print("skip", sid, e)
            continue
        en, hi, te = missed_texts(s)
        publish(s, f"SafeSigri ALERT: {s.get('name', 'Family member')} missed safety check-in", en, hi, te)
        alerted.append(sid)
    print(f"active={len(items)} autopilot={autopilot} alerted={alerted}")
    return {"active": len(items), "autopilot": autopilot, "alerted": alerted}
