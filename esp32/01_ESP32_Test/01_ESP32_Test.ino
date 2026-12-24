void setup() {
  Serial.begin(115200);
  delay(1000);

  Serial.println("Smart Water Conservation System");
  Serial.println("ESP32 initialized successfully.");
}

void loop() {
  Serial.println("ESP32 is running...");
  delay(1000);
}
