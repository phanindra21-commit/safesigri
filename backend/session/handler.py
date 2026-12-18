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
