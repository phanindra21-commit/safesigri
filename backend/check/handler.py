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
