// Reads two YF-S201 water flow sensors and prints the flow rate in L/min.
// The sensor signal is 5 V: connect it only through a voltage divider.

const int FLOW1_PIN = 27;
const int FLOW2_PIN = 26;

// Nominal YF-S201 value. Calibrate each sensor with real water:
// pulses per liter = total pulses / measured liters
const float FLOW1_PULSES_PER_LITER = 450.0;
const float FLOW2_PULSES_PER_LITER = 450.0;

const unsigned long MEASURE_INTERVAL_MS = 1000;

// Total pulses since start, increased by the interrupts
volatile uint32_t flow1Pulses = 0;
volatile uint32_t flow2Pulses = 0;

// Totals at the previous measurement
uint32_t lastFlow1Pulses = 0;
uint32_t lastFlow2Pulses = 0;
unsigned long lastMeasureTime = 0;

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

void printFlow(const char* name, float flowRate, uint32_t totalPulses) {
  Serial.printf("%s: %.2f L/min (total pulses: %lu)\n",
                name, flowRate, (unsigned long)totalPulses);
}

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("Flow sensor test started.");

  // No internal pull-up: it would change the voltage divider output
  pinMode(FLOW1_PIN, INPUT);
  pinMode(FLOW2_PIN, INPUT);

  attachInterrupt(digitalPinToInterrupt(FLOW1_PIN), onFlow1Pulse, RISING);
  attachInterrupt(digitalPinToInterrupt(FLOW2_PIN), onFlow2Pulse, RISING);

  lastMeasureTime = millis();
}

void loop() {
  unsigned long now = millis();
  unsigned long elapsedMs = now - lastMeasureTime;

  if (elapsedMs >= MEASURE_INTERVAL_MS) {
    uint32_t total1 = flow1Pulses;
    uint32_t total2 = flow2Pulses;

    float flow1 = calculateFlowRate(total1 - lastFlow1Pulses, FLOW1_PULSES_PER_LITER, elapsedMs);
    float flow2 = calculateFlowRate(total2 - lastFlow2Pulses, FLOW2_PULSES_PER_LITER, elapsedMs);

    lastFlow1Pulses = total1;
    lastFlow2Pulses = total2;
    lastMeasureTime = now;

    printFlow("Flow 1", flow1, total1);
    printFlow("Flow 2", flow2, total2);
  }
}
