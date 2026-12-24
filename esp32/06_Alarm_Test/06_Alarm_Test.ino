#include <WiFi.h>
#include <HTTPClient.h>

const char* ssid = "YOUR_WIFI_NAME";
const char* password = "YOUR_WIFI_PASSWORD";

// Address of the PC that runs the backend (py app.py)
const char* serverUrl = "http://192.168.1.110:5001/api/v1/alerts";
const char* deviceId = "ESP32_01";

// TEST ONLY: this is a fake alert with made-up values. No sensor is read.
// WARNING is used because CRITICAL makes the dashboard say the valve is closed,
// and this project has no automatic valve.
const char* alertType = "WARNING";
const char* severity = "warning";
const char* message = "TEST: fake leak alert from ESP32 (no real leak)";
const float fakePressure = 2.0;
const float fakeFlow = 1.0;

void setup() {
  Serial.begin(115200);
  delay(500);

  WiFi.mode(WIFI_STA);
  WiFi.begin(ssid, password);

  Serial.println("Connecting to Wi-Fi...");

  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }

  Serial.println("\nWi-Fi connected!");
  Serial.println("Type t and press Enter to send ONE fake leak alert.");
}

void sendFakeAlert() {
  char json[256];
  snprintf(json, sizeof(json),
           "{\"device_id\":\"%s\",\"alert_type\":\"%s\",\"severity\":\"%s\","
           "\"message\":\"%s\",\"pressure_bar\":%.2f,\"flow_rate_lpm\":%.1f}",
           deviceId, alertType, severity, message, fakePressure, fakeFlow);

  HTTPClient http;
  http.begin(serverUrl);
  http.setConnectTimeout(5000);
  http.setTimeout(5000);
  http.addHeader("Content-Type", "application/json");

  int responseCode = http.POST(String(json));

  Serial.print("Sent: ");
  Serial.println(json);
  Serial.print("HTTP Response Code: ");
  Serial.println(responseCode);

  if (responseCode == 201) {
    Serial.println("OK: the server saved the alert.");
  } else if (responseCode > 0) {
    Serial.println(http.getString());
  } else {
    Serial.print("No valid reply from the server: ");
    Serial.println(http.errorToString(responseCode));
  }

  http.end();
}

void loop() {
  // One "t" sends one alert, so a restart never creates extra records
  if (Serial.available() > 0 && Serial.read() == 't') {
    if (WiFi.status() == WL_CONNECTED) {
      sendFakeAlert();
    } else {
      Serial.println("Wi-Fi disconnected.");
    }
  }
}