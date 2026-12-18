"""SafeSigri /session - contacts, safety timer, "I'm safe", family status.

AWS services: Amazon DynamoDB (users, sessions), Amazon SNS (family email alerts).
Runtime: Python 3.12, region ap-southeast-2. Timeout: 10 s.

Environment variables:
  USERS_TABLE     = safesigri-users
  SESSIONS_TABLE  = safesigri-sessions
  TOPIC_ARN       = arn:aws:sns:ap-southeast-2:<account>:safesigri-alerts

POST body {"action": ...}:
  saveUser   {name, city, lat, lon, contacts:[email,...], userId?}  -> {userId}
  startTimer {userId, minutes, riskLevel, score}                    -> {sessionId, deadline}
  imSafe     {sessionId}                                            -> {status:"SAFE"}
  getStatus  {sessionId}                                            -> session + timeline
GET ?sessionId=...  -> same as getStatus (used by the family status page)
"""
import base64
import json
import os
import time
import uuid
from decimal import Decimal

import boto3

REGION = "ap-southeast-2"
ddb = boto3.resource("dynamodb", region_name=REGION)
sns = boto3.client("sns", region_name=REGION)
USERS = ddb.Table(os.environ.get("USERS_TABLE", "safesigri-users"))
SESSIONS = ddb.Table(os.environ.get("SESSIONS_TABLE", "safesigri-sessions"))
TOPIC_ARN = os.environ.get("TOPIC_ARN", "")

CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
    "Content-Type": "application/json",
}


def clean(o):
    """Convert DynamoDB Decimals to int/float for JSON."""
    if isinstance(o, list):
        return [clean(x) for x in o]
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, Decimal):
        return int(o) if o % 1 == 0 else float(o)
    return o


def reply(code, body):
    return {"statusCode": code, "headers": CORS, "body": json.dumps(clean(body), ensure_ascii=False)}


def now():
    return int(time.time())


def save_user(b):
    contacts = [c.strip().lower() for c in b.get("contacts", []) if "@" in str(c)][:5]
    if not contacts:
        return reply(400, {"error": "Add at least one family email"})
    user_id = b.get("userId") or uuid.uuid4().hex[:12]
    item = {"userId": user_id, "name": str(b.get("name", "Friend"))[:60],
            "city": str(b.get("city", ""))[:60], "contacts": contacts, "createdAt": now()}
    if b.get("lat") is not None and b.get("lon") is not None:
        item["lat"] = Decimal(str(b["lat"]))
        item["lon"] = Decimal(str(b["lon"]))
    USERS.put_item(Item=item)

    # Subscribe each family email to the alert topic, filtered to THIS user only.
    subscribed = []
    if TOPIC_ARN:
        for email in contacts:
            try:
                sns.subscribe(TopicArn=TOPIC_ARN, Protocol="email", Endpoint=email,
                              Attributes={"FilterPolicy": json.dumps({"userId": [user_id]})},
                              ReturnSubscriptionArn=True)
                subscribed.append(email)
            except Exception as e:
                print("subscribe failed", email, e)
    return reply(200, {"userId": user_id, "subscribed": subscribed,
                       "note": "Each family member must click 'Confirm subscription' in the AWS email once."})


def start_timer(b):
    user_id = b.get("userId")
    if not user_id:
        return reply(400, {"error": "userId required - save contacts first"})
    user = USERS.get_item(Key={"userId": user_id}).get("Item")
    if not user:
        return reply(404, {"error": "Unknown user - save contacts again"})
    minutes = max(1, min(int(b.get("minutes", 30)), 720))
    sid = uuid.uuid4().hex[:12]
    t = now()
    item = {"sessionId": sid, "userId": user_id, "name": user.get("name", "Friend"),
            "city": user.get("city", ""), "status": "ACTIVE", "startedAt": t,
            "deadline": t + minutes * 60, "minutes": minutes,
            "riskLevel": str(b.get("riskLevel", "UNKNOWN")), "score": int(b.get("score", 0)),
            "timeline": [{"t": t, "event": f"Safety timer started ({minutes} min), risk {b.get('riskLevel', '?')}"}]}
    SESSIONS.put_item(Item=item)
    return reply(200, {"sessionId": sid, "deadline": item["deadline"], "status": "ACTIVE"})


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
    item = SESSIONS.get_item(Key={"sessionId": sid}).get("Item")
    if not item:
        return reply(404, {"error": "Session not found"})
    item.pop("userId", None)
    item["now"] = now()
    return reply(200, item)


def lambda_handler(event, context):
    method = (event.get("requestContext", {}).get("http", {}).get("method")
              or event.get("httpMethod") or "POST")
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
        if action == "startTimer":
            return start_timer(b)
        if action == "imSafe":
            return im_safe(b)
        if action == "getStatus":
            return get_status(b.get("sessionId"))
        return reply(400, {"error": "Unknown action"})
    except Exception as e:
        print("ERROR", action, e)
        return reply(500, {"error": str(e)})
