/*
  SafeSigri Sensor Kit (ESP32 + MQ-7 CO sensor + DHT22 + relay)          ~Rs 700
  ------------------------------------------------------------------------------
  Every 10 s: reads carbon monoxide (ppm), room temperature and humidity, posts them to the
  SafeSigri /session API ("reading" action). The reply says whether Autopilot fired:
    {"relay":"OFF","fan":"ON"}  -> cut the heater plug, start the exhaust fan.
  The kit ALSO cuts the heater on its own at 50 ppm, even if Wi-Fi is down (local failsafe).

  Wiring
    MQ-7  AOUT -> GPIO34 (through a 2:3 divider to keep it under 3.3 V), VCC 5 V, GND
    DHT22 DATA -> GPIO4 (10k pull-up), VCC 3.3 V, GND
    Relay IN   -> GPIO26  (heater plug, normally-closed contact: power flows until we cut it)
    Fan relay  -> GPIO27  (exhaust fan, normally-open contact)
    Buzzer     -> GPIO25

  NOTE: MQ-7 needs calibration (R0 in clean air) and its heater cycle for accurate ppm.
  This sketch uses a simple curve that is good enough for a prototype - not a certified alarm.
  Libraries: WiFi, HTTPClient (ESP32 core), DHT sensor library (Adafruit).
*/
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <DHT.h>

const char* WIFI_SSID   = "YOUR_WIFI";
const char* WIFI_PASS   = "YOUR_PASSWORD";
const char* SESSION_URL = "https://fe2fj4ha0f.execute-api.ap-southeast-2.amazonaws.com/default/safesigri-session";
const char* DEVICE_CODE = "PASTE_DEVICE_CODE_FROM_APP";   // Device tab in the SafeSigri app

const int PIN_MQ7 = 34, PIN_DHT = 4, PIN_HEATER = 26, PIN_FAN = 27, PIN_BUZZ = 25;
const float DANGER_PPM = 50.0;
const float R0 = 10.0;          // kOhm, MQ-7 resistance in clean air (calibrate!)
const float RL = 10.0;          // kOhm load resistor on the module

DHT dht(PIN_DHT, DHT22);

float readCOppm() {
  long sum = 0;
  for (int i = 0; i < 32; i++) { sum += analogRead(PIN_MQ7); delay(5); }
  float v = (sum / 32.0) / 4095.0 * 3.3 * 1.5;          // undo the 2:3 divider -> sensor volts (0..5 V)
  if (v < 0.01) return 0;
  float rs = RL * (5.0 - v) / v;                          // sensor resistance
  float ratio = rs / R0;
  return 99.042 * pow(ratio, -1.518);                     // MQ-7 datasheet CO curve (approx.)
}

void setHeater(bool on) { digitalWrite(PIN_HEATER, on ? LOW : HIGH); }   // HIGH energises relay -> cuts power
void setFan(bool on)    { digitalWrite(PIN_FAN, on ? HIGH : LOW); }
void beep(int n)        { for (int i = 0; i < n; i++) { digitalWrite(PIN_BUZZ, HIGH); delay(200); digitalWrite(PIN_BUZZ, LOW); delay(150); } }

void setup() {
  Serial.begin(115200);
  pinMode(PIN_HEATER, OUTPUT); pinMode(PIN_FAN, OUTPUT); pinMode(PIN_BUZZ, OUTPUT);
  setHeater(true); setFan(false);
  dht.begin();
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) delay(250);
  Serial.println(WiFi.status() == WL_CONNECTED ? "WiFi OK" : "WiFi failed - local failsafe only");
}

void loop() {
  float ppm = readCOppm();
  float t = dht.readTemperature(), h = dht.readHumidity();
  bool danger = ppm >= DANGER_PPM;

  if (danger) { setHeater(false); setFan(true); beep(3); }          // local failsafe, no internet needed

  if (WiFi.status() == WL_CONNECTED) {
    WiFiClientSecure client; client.setInsecure();                   // prototype: skip cert pinning
    HTTPClient http;
    http.begin(client, SESSION_URL);
    http.addHeader("Content-Type", "text/plain");
    String body = String("{\"action\":\"reading\",\"deviceCode\":\"") + DEVICE_CODE +
                  "\",\"ppm\":" + String(ppm, 1) +
                  (isnan(t) ? "" : ",\"tempC\":" + String(t, 1)) +
                  (isnan(h) ? "" : ",\"humidity\":" + String(h, 0)) + "}";
    int code = http.POST(body);
    if (code == 200) {
      String r = http.getString();
      if (r.indexOf("\"relay\": \"OFF\"") >= 0 || r.indexOf("\"relay\":\"OFF\"") >= 0) { setHeater(false); setFan(true); }
      else if (!danger) { setHeater(true); setFan(false); }
    }
    http.end();
    Serial.printf("CO %.1f ppm, %.1f C, %.0f %%  -> HTTP %d\n", ppm, t, h, code);
  }
  delay(10000);
}
