// Reads one analog pressure sensor (0.5-4.5 V, 0-12 bar) and prints the pressure in bar.
// The sensor output can reach 4.5 V: connect it only through the voltage divider.
// Wiring: sensor -> R_TOP -> GPIO34, and GPIO34 -> R_BOTTOM -> GND

const int PRESSURE_PIN = 34;

// Voltage divider resistors in kilo-ohms. Update them if the circuit changes.
const float R_TOP_KOHM = 10.0;
const float R_BOTTOM_KOHM = 22.0;

// Sensor output range. Adjust SENSOR_MIN_VOLTAGE if the reading is not 0 bar without pressure.
const float SENSOR_MIN_VOLTAGE = 0.5;   // output at 0 bar
const float SENSOR_MAX_VOLTAGE = 4.5;   // output at full pressure
const float SENSOR_MAX_BAR = 12.0;

// A working sensor gives about 0.5 V or more. Below this limit we report a fault.
const float FAULT_VOLTAGE = 0.3;

// The ESP32 ADC is less accurate above this pin voltage (about 9 bar here)
const float ADC_ACCURATE_LIMIT = 2.45;

const int SAMPLE_COUNT = 20;
const unsigned long MEASURE_INTERVAL_MS = 1000;

unsigned long lastMeasureTime = 0;

// Averages several readings to reduce noise. Returns the voltage at the ESP32 pin.
float readPinVoltage() {
  uint32_t totalMillivolts = 0;
  for (int i = 0; i < SAMPLE_COUNT; i++) {
    totalMillivolts += analogReadMilliVolts(PRESSURE_PIN);
    delay(2);
  }
  return totalMillivolts / (float)SAMPLE_COUNT / 1000.0;
}

// Reverses the voltage divider to find the voltage at the sensor output
float pinToSensorVoltage(float pinVoltage) {
  return pinVoltage * (R_TOP_KOHM + R_BOTTOM_KOHM) / R_BOTTOM_KOHM;
}

float voltageToBar(float sensorVoltage) {
  float bar = (sensorVoltage - SENSOR_MIN_VOLTAGE) * SENSOR_MAX_BAR
              / (SENSOR_MAX_VOLTAGE - SENSOR_MIN_VOLTAGE);

  // Noise around zero can give a small negative value
  if (bar < 0) {
    bar = 0;
  }
  return bar;
}

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("Pressure sensor test started.");

  // 11 dB attenuation gives the widest input range of the ESP32 ADC
  analogSetPinAttenuation(PRESSURE_PIN, ADC_11db);
}

void loop() {
  if (millis() - lastMeasureTime >= MEASURE_INTERVAL_MS) {
    lastMeasureTime = millis();

    float pinVoltage = readPinVoltage();
    float sensorVoltage = pinToSensorVoltage(pinVoltage);

    Serial.printf("Pin: %.2f V | Sensor: %.2f V | ", pinVoltage, sensorVoltage);

    if (sensorVoltage < FAULT_VOLTAGE) {
      Serial.println("SENSOR FAULT: check the sensor connection");
    } else {
      Serial.printf("Pressure: %.2f bar", voltageToBar(sensorVoltage));
      if (pinVoltage > ADC_ACCURATE_LIMIT) {
        Serial.print(" (less accurate above this range)");
      }
      Serial.println();
    }
  }
}
