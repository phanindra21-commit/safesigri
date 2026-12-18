"""SafeSigri checkMissed - runs every minute (EventBridge rule rate(1 minute)).

Finds ACTIVE safety timers past their deadline (+ grace), marks them ALERTED and
emails the family via Amazon SNS in English + Hindi + Telugu (Amazon Translate).

AWS services: DynamoDB, SNS, Translate, EventBridge, Lambda.
Runtime: Python 3.12, region ap-southeast-2. Timeout: 30 s.

Environment variables:
  SESSIONS_TABLE  = safesigri-sessions
  TOPIC_ARN       = arn:aws:sns:ap-southeast-2:<account>:safesigri-alerts
  STATUS_URL      = https://<your-amplify-domain>/status.html   (family live status page)
  GRACE_SECONDS   = 30
"""
import os
import time

import boto3
from boto3.dynamodb.conditions import Attr

REGION = "ap-southeast-2"
ddb = boto3.resource("dynamodb", region_name=REGION)
sns = boto3.client("sns", region_name=REGION)
translate = boto3.client("translate", region_name=REGION)

SESSIONS = ddb.Table(os.environ.get("SESSIONS_TABLE", "safesigri-sessions"))
TOPIC_ARN = os.environ.get("TOPIC_ARN", "")
STATUS_URL = os.environ.get("STATUS_URL", "")
GRACE = int(os.environ.get("GRACE_SECONDS", "30"))


def ist(ts):
    return time.strftime("%I:%M %p", time.gmtime(int(ts) + 19800)) + " IST"


def tr(text, lang):
    try:
        return translate.translate_text(Text=text, SourceLanguageCode="en",
                                        TargetLanguageCode=lang)["TranslatedText"]
    except Exception as e:
        print("Translate failed", lang, e)
        return None


RISK_WORDS = {"hi": {"HIGH": "उच्च", "MEDIUM": "मध्यम", "LOW": "कम"},
              "te": {"HIGH": "అధికం", "MEDIUM": "మధ్యస్థం", "LOW": "తక్కువ"}}


def local_message(s, lang):
    """Hand-written Hindi / Telugu alert, used when Amazon Translate is unavailable."""
    name = s.get("name", "")
    city = f" ({s['city']})" if s.get("city") else ""
    risk = RISK_WORDS[lang].get(str(s.get("riskLevel", "")), str(s.get("riskLevel", "?")))
    score = s.get("score", "?")
    start, end = ist(s["startedAt"]), ist(s["deadline"])
    if lang == "hi":
        return (f"तत्काल: {name}{city} ने {start} पर SafeSigri सुरक्षा टाइमर शुरू किया "
                f"(कमरे का जोखिम: {risk}, स्कोर {score}/100), लेकिन {end} तक चेक-इन नहीं किया। "
                f"कृपया अभी उन्हें फ़ोन करें। जवाब न मिले तो खुद जाकर देखें और खिड़कियाँ खोलें। "
                f"कार्बन मोनोऑक्साइड से सिरदर्द, चक्कर और बेहोशी हो सकती है। आपातकाल: 112 पर कॉल करें।")
    return (f"అత్యవసరం: {name}{city} {start} కు SafeSigri భద్రతా టైమర్‌ను ప్రారంభించారు "
            f"(గది ప్రమాదం: {risk}, స్కోర్ {score}/100), కానీ {end} లోపు చెక్-ఇన్ చేయలేదు. "
            f"దయచేసి వెంటనే వారికి ఫోన్ చేయండి. సమాధానం లేకపోతే, స్వయంగా వెళ్లి చూసి కిటికీలు తెరవండి. "
            f"కార్బన్ మోనాక్సైడ్ వల్ల తలనొప్పి, తల తిరగడం, స్పృహ కోల్పోవడం జరగవచ్చు. అత్యవసరం: 112 కు కాల్ చేయండి.")


def build_message(s):
    name = s.get("name", "Your family member")
    city = f" in {s['city']}" if s.get("city") else ""
    en = (f"URGENT: {name}{city} started a SafeSigri safety timer at {ist(s['startedAt'])} "
          f"(room risk: {s.get('riskLevel', '?')}, score {s.get('score', '?')}/100) "
          f"but did not check in by {ist(s['deadline'])}. "
          f"Please call them now. If there is no answer, check on them in person and open the "
          f"windows. Carbon monoxide can cause headache, dizziness and unconsciousness. "
          f"Emergency: call 112.")
    parts = ["English:\n" + en]
    for code, label in (("hi", "हिन्दी"), ("te", "తెలుగు")):
        # Amazon Translate first; if the account blocks it, use the built-in reviewed template
        t = tr(en, code) or local_message(s, code)
        parts.append(f"{label}:\n{t}")
    if STATUS_URL:
        parts.append(f"Live status: {STATUS_URL}?id={s['sessionId']}")
    parts.append("SafeSigri is not a CO detector. Sent automatically by SafeSigri.")
    return "\n\n".join(parts)


def lambda_handler(event, context):
    t = int(time.time())
    resp = SESSIONS.scan(FilterExpression=Attr("status").eq("ACTIVE") & Attr("deadline").lt(t - GRACE))
    overdue = resp.get("Items", [])
    alerted = []
    for s in overdue:
        sid = s["sessionId"]
        try:  # flip ACTIVE -> ALERTED once (no duplicate emails)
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
        if TOPIC_ARN:
            sns.publish(TopicArn=TOPIC_ARN,
                        Subject=f"SafeSigri ALERT: {s.get('name', 'Family member')} missed safety check-in",
                        Message=build_message(s),
                        MessageAttributes={"userId": {"DataType": "String", "StringValue": s["userId"]}})
        alerted.append(sid)
    print(f"checked={len(overdue)} alerted={alerted}")
    return {"checked": len(overdue), "alerted": alerted}
