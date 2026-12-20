#include "UltrasonicSensors.h"
#include <soc/gpio_struct.h>

constexpr int UltrasonicSensors::EchoPins[UltrasonicSensors::Count];

void IRAM_ATTR UltrasonicSensors::onEcho(void *arg) {
  auto &context = *static_cast<InterruptContext *>(arg);
  auto &driver = *context.driver;
  const int pin = context.pin;
  const bool high = pin < 32 ? ((GPIO.in >> pin) & 1) : ((GPIO.in1.val >> (pin - 32)) & 1);
  const uint32_t now = micros();
  portENTER_CRITICAL_ISR(&driver.lock_);
  if (driver.active_ == context.index && !driver.complete_) {
    if (high && !driver.riseSeen_) {
      driver.riseUs_ = now;
      driver.riseSeen_ = true;
    } else if (!high && driver.riseSeen_) {
      driver.widthUs_ = now - driver.riseUs_;
      driver.complete_ = true;
    }
  }
  portEXIT_CRITICAL_ISR(&driver.lock_);
}
