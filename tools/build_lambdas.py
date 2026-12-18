"""Builds the single-file Lambda sources (paste-ready for the console) from the shared core."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "backend"
core = (ROOT / "common" / "core.py").read_text(encoding="utf-8")
HEAD = {
    "session": '''"""SafeSigri /session (v3) - family contacts, Night Guard, I'm safe, live status, sensor readings, Autopilot.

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
''',
    "check": '''"""SafeSigri checkMissed (v3) - runs every minute (EventBridge rule rate(1 minute)).
1) Autopilot: if a room's CO (live sensor, or the physics estimate) crosses 50 ppm -> heater plug OFF,
   exhaust fan ON, phone alarm, family DANGER email.  2) Missed check-in -> family email (EN/HI/TE).
Runtime Python 3.12, ap-southeast-2, timeout 30 s.
Env: SESSIONS_TABLE, TOPIC_ARN, STATUS_URL, GRACE_SECONDS
"""
''',
}
for name, head in HEAD.items():
    handler = (ROOT / name / "handler.py").read_text(encoding="utf-8")
    (ROOT / name / "lambda_function.py").write_text(head + core + "\n\n" + handler, encoding="utf-8")
    print("built", name)
