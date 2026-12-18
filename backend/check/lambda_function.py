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
        t = tr(en, code)
        if t:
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
