#include <WiFi.h>
#include <HTTPClient.h>

const char* ssid = "YOUR_WIFI_NAME";
const char* password = "YOUR_WIFI_PASSWORD";

// Address of the PC that runs the backend (py app.py)
const char* serverUrl = "http://192.168.1.110:5001/api/v1/telemetry";
const char* deviceId = "ESP32_01";

const unsigned long SEND_INTERVAL_MS = 2000;

// Sample values only: no sensor is read in this test
const float sampleFlow[] = {6.0, 6.5, 7.0, 7.5};
const float samplePressure[] = {2.0, 2.1, 2.2, 2.3};
const int SAMPLE_COUNT = 4;

int sampleIndex = 0;
unsigned long lastSendTime = 0;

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
  Serial.print("ESP32 IP address: ");
  Serial.println(WiFi.localIP());
}

void sendSample() {
  char json[128];
  snprintf(json, sizeof(json),
           "{\"device_id\":\"%s\",\"flow_rate_lpm\":%.1f,\"pressure_bar\":%.2f}",
           deviceId, sampleFlow[sampleIndex], samplePressure[sampleIndex]);
  sampleIndex = (sampleIndex + 1) % SAMPLE_COUNT;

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

  if (responseCode > 0) {
    Serial.println(http.getString());
  } else {
    Serial.print("Could not reach the server: ");
    Serial.println(http.errorToString(responseCode));
  }

  http.end();
}

void loop() {
  if (millis() - lastSendTime >= SEND_INTERVAL_MS) {
    lastSendTime = millis();

    if (WiFi.status() == WL_CONNECTED) {
      sendSample();
    } else {
      Serial.println("Wi-Fi disconnected.");
    }
  }
}
