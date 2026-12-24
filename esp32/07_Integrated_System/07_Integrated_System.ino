// Integrated system: reads two flow sensors and one pressure sensor, sends the
// readings to the backend every 2 seconds and stops the pump through a relay when
// the backend answers valve_status CLOSED. Leak detection runs in the backend, not here.
// Flow and pressure signals are above 3.3 V: connect them only through voltage dividers.

#include <WiFi.h>
#include <HTTPClient.h>
#include <driver/gpio.h>

// ---------- Settings ----------

// Fill these in before uploading. Do not publish this file with the real values.
const char* WIFI_SSID = "YOUR_WIFI_NAME";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";

// Address of the PC that runs the backend (py app.py)
const char* SERVER_URL = "http://172.20.10.3:5001";
const char* DEVICE_ID = "ESP32_01";

// Which flow sensor is sent as flow_rate_lpm, the value used for leak detection:
// 1 = user faucet (GPIO27), 2 = main line after the pump (GPIO26)
const int MAIN_FLOW_SENSOR = 2;

const int FLOW1_PIN = 27;
const int FLOW2_PIN = 26;
const int PRESSURE_PIN = 34;

// Relay that stops the pump. The pump is wired through COM and NC, so it runs while
// the relay is released and stops when the relay is energised.
const int RELAY_PIN = 25;
// Signal level that energises the relay. NOT VERIFIED on the real module:
// if the relay clicks on at startup or works the wrong way round, change LOW to HIGH.
const int RELAY_ON_LEVEL = LOW;
const int RELAY_OFF_LEVEL = (RELAY_ON_LEVEL == LOW) ? HIGH : LOW;

// Nominal YF-S201 value. Calibrate each sensor with real water.
const float FLOW1_PULSES_PER_LITER = 450.0;
const float FLOW2_PULSES_PER_LITER = 450.0;

// Pressure voltage divider resistors in kilo-ohms
const float R_TOP_KOHM = 10.0;
const float R_BOTTOM_KOHM = 22.0;

// Pressure sensor output range: 0.5-4.5 V for 0-12 bar
const float SENSOR_MIN_VOLTAGE = 0.5;
const float SENSOR_MAX_VOLTAGE = 4.5;
const float SENSOR_MAX_BAR = 12.0;

// Below this voltage the pressure sensor is reported as faulty
const float FAULT_VOLTAGE = 0.3;
const int PRESSURE_SAMPLE_COUNT = 20;

const unsigned long SEND_INTERVAL_MS = 2000;
const unsigned long WIFI_RETRY_MS = 10000;
const int HTTP_TIMEOUT_MS = 3000;

// ---------- State ----------

// Total pulses since start, increased by the interrupts
volatile uint32_t flow1Pulses = 0;
volatile uint32_t flow2Pulses = 0;

uint32_t lastFlow1Pulses = 0;
uint32_t lastFlow2Pulses = 0;
unsigned long lastMeasureTime = 0;

unsigned long lastWifiAttempt = 0;
bool wifiWasConnected = false;

bool pumpStopped = false;

// ---------- Flow sensors ----------

void IRAM_ATTR onFlow1Pulse() {
  flow1Pulses = flow1Pulses + 1;
}

void IRAM_ATTR onFlow2Pulse() {
  flow2Pulses = flow2Pulses + 1;
}

float calculateFlowRate(uint32_t pulses, float pulsesPerLiter, unsigned long elapsedMs) {
  float liters = pulses / pulsesPerLiter;
  float minutes = elapsedMs / 60000.0;
  return liters / minutes;
}

// ---------- Pressure sensor ----------

// Returns the voltage at the sensor output, before the voltage divider
float readSensorVoltage() {
  uint32_t totalMillivolts = 0;
  for (int i = 0; i < PRESSURE_SAMPLE_COUNT; i++) {
    totalMillivolts += analogReadMilliVolts(PRESSURE_PIN);
    delay(2);
  }
  float pinVoltage = totalMillivolts / (float)PRESSURE_SAMPLE_COUNT / 1000.0;
  return pinVoltage * (R_TOP_KOHM + R_BOTTOM_KOHM) / R_BOTTOM_KOHM;
}

float voltageToBar(float sensorVoltage) {
  float bar = (sensorVoltage - SENSOR_MIN_VOLTAGE) * SENSOR_MAX_BAR
              / (SENSOR_MAX_VOLTAGE - SENSOR_MIN_VOLTAGE);

  // Noise around zero can give a small negative value, which the backend rejects
  if (bar < 0) {
    bar = 0;
  }
  return bar;
}

// ---------- Wi-Fi ----------

void startWifi() {
  Serial.println("Connecting to Wi-Fi...");
  WiFi.disconnect();
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  lastWifiAttempt = millis();
}

// Never blocks: sensor readings continue while Wi-Fi is down
void checkWifi() {
  bool connected = WiFi.status() == WL_CONNECTED;

  if (connected && !wifiWasConnected) {
    Serial.print("Wi-Fi connected. ESP32 IP address: ");
    Serial.println(WiFi.localIP());
  } else if (!connected && wifiWasConnected) {
    Serial.println("Wi-Fi connection lost.");
  }
  wifiWasConnected = connected;

  if (!connected && millis() - lastWifiAttempt >= WIFI_RETRY_MS) {
    startWifi();
  }
}

// ---------- Pump relay ----------

void setupRelay() {
  // Set the level first, so the relay does not switch when the pin becomes an output.
  // digitalWrite() is ignored before pinMode(), so the driver function is used here.
  gpio_set_level((gpio_num_t)RELAY_PIN, RELAY_OFF_LEVEL);
  pinMode(RELAY_PIN, OUTPUT);
}

// CLOSED stops the pump, OPEN lets it run. Anything else keeps the last command.
void applyValveStatus(const String& status) {
  bool stop;
  if (status == "CLOSED") {
    stop = true;
  } else if (status == "OPEN") {
    stop = false;
  } else {
    Serial.println("Unknown valve status, pump command not changed.");
    return;
  }

  if (stop != pumpStopped) {
    pumpStopped = stop;
    digitalWrite(RELAY_PIN, stop ? RELAY_ON_LEVEL : RELAY_OFF_LEVEL);
    Serial.println(stop ? "PUMP STOPPED" : "PUMP ALLOWED TO RUN");
  }
}

// ---------- Backend ----------

// Finds "valve_status":"..." in the reply. Returns "UNKNOWN" if it is missing.
String readValveStatus(const String& reply) {
  int key = reply.indexOf("\"valve_status\"");
  if (key < 0) {
    return "UNKNOWN";
  }
  int colon = reply.indexOf(':', key);
  int start = reply.indexOf('"', colon + 1);
  int end = reply.indexOf('"', start + 1);
  if (colon < 0 || start < 0 || end < 0) {
    return "UNKNOWN";
  }
  return reply.substring(start + 1, end);
}

void sendTelemetry(float flow1, float flow2, float pressureBar) {
  float mainFlow = (MAIN_FLOW_SENSOR == 1) ? flow1 : flow2;

  // The backend uses flow_rate_lpm and ignores flow1_lpm and flow2_lpm for now
  char json[192];
  snprintf(json, sizeof(json),
           "{\"device_id\":\"%s\",\"flow_rate_lpm\":%.2f,\"pressure_bar\":%.2f,"
           "\"flow1_lpm\":%.2f,\"flow2_lpm\":%.2f}",
           DEVICE_ID, mainFlow, pressureBar, flow1, flow2);

  HTTPClient http;
  http.begin(String(SERVER_URL) + "/api/v1/telemetry");
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.addHeader("Content-Type", "application/json");

  int responseCode = http.POST(String(json));

  if (responseCode == 201) {
    String status = readValveStatus(http.getString());
    Serial.println("Sent (201). Valve status: " + status);
    applyValveStatus(status);
  } else if (responseCode > 0) {
    Serial.printf("Server refused the reading (%d): ", responseCode);
    Serial.println(http.getString());
  } else {
    Serial.println("Could not reach the server: " + http.errorToString(responseCode));
  }

  http.end();
}

// Used when no reading can be sent, so a reset on the dashboard still reaches the pump
void fetchValveStatus() {
  HTTPClient http;
  http.begin(String(SERVER_URL) + "/api/v1/valve/" + DEVICE_ID);
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);

  int responseCode = http.GET();

  if (responseCode == 200) {
    String status = readValveStatus(http.getString());
    Serial.println("Valve status: " + status);
    applyValveStatus(status);
  } else {
    Serial.printf("Could not read the valve status (%d).\n", responseCode);
  }

  http.end();
}

// ---------- Main program ----------

void setup() {
  setupRelay();

  Serial.begin(115200);
  delay(1000);
  Serial.println("Integrated system started.");

  // No internal pull-up: it would change the voltage divider output
  pinMode(FLOW1_PIN, INPUT);
  pinMode(FLOW2_PIN, INPUT);
  attachInterrupt(digitalPinToInterrupt(FLOW1_PIN), onFlow1Pulse, RISING);
  attachInterrupt(digitalPinToInterrupt(FLOW2_PIN), onFlow2Pulse, RISING);

  // 11 dB attenuation gives the widest input range of the ESP32 ADC
  analogSetPinAttenuation(PRESSURE_PIN, ADC_11db);

  WiFi.mode(WIFI_STA);
  startWifi();

  lastMeasureTime = millis();
}

void loop() {
  checkWifi();

  unsigned long now = millis();
  unsigned long elapsedMs = now - lastMeasureTime;
  if (elapsedMs < SEND_INTERVAL_MS) {
    return;
  }

  uint32_t total1 = flow1Pulses;
  uint32_t total2 = flow2Pulses;
  float flow1 = calculateFlowRate(total1 - lastFlow1Pulses, FLOW1_PULSES_PER_LITER, elapsedMs);
  float flow2 = calculateFlowRate(total2 - lastFlow2Pulses, FLOW2_PULSES_PER_LITER, elapsedMs);
  lastFlow1Pulses = total1;
  lastFlow2Pulses = total2;
  lastMeasureTime = now;

  Serial.printf("Flow 1: %.2f L/min | Flow 2: %.2f L/min | ", flow1, flow2);

  float sensorVoltage = readSensorVoltage();
  if (sensorVoltage < FAULT_VOLTAGE) {
    Serial.println("PRESSURE SENSOR FAULT: reading not sent, check the connection");
    if (WiFi.status() == WL_CONNECTED) {
      fetchValveStatus();
    }
    return;
  }

  float pressureBar = voltageToBar(sensorVoltage);
  Serial.printf("Pressure: %.2f bar\n", pressureBar);

  if (WiFi.status() == WL_CONNECTED) {
    sendTelemetry(flow1, flow2, pressureBar);
  } else {
    Serial.println("Reading not sent: no Wi-Fi.");
  }
}
