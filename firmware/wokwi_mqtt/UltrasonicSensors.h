#pragma once

#include <Arduino.h>
#include <driver/gpio.h>
#include "PresenceFilter.h"

class UltrasonicSensors {
 public:
  static constexpr int Count = 10;
  static constexpr int SlotCount = 6;
  static constexpr int TriggerData = 16;
  static constexpr int TriggerClock = 17;
  static constexpr int TriggerLatch = 4;
  static constexpr int EchoPins[Count] = {13, 14, 18, 19, 23, 27, 32, 33, 34, 35};

  void begin() {
    const int outputs[] = {TriggerData, TriggerClock, TriggerLatch};
    for (int pin : outputs) {
      pinMode(pin, OUTPUT);
      digitalWrite(pin, LOW);
    }
    writeTriggers(0);
    for (int i = 0; i < Count; ++i) {
      interrupts_[i] = {this, i, static_cast<gpio_num_t>(EchoPins[i])};
      pinMode(EchoPins[i], INPUT);
      attachInterruptArg(EchoPins[i], onEcho, &interrupts_[i], CHANGE);
    }
  }

  // Call from loop(). Only the 12 us trigger is synchronous. Echo capture runs
  // in an interrupt, including when MQTT or I2C takes longer than an echo pulse.
  int tick() {
    const uint32_t now = micros();
    if (!waiting_) {
      if (started_ && now - sentAt_ < PingIntervalUs) return -1;
      portENTER_CRITICAL(&lock_);
      active_ = channel_;
      riseSeen_ = false;
      complete_ = false;
      portEXIT_CRITICAL(&lock_);
      writeTriggers(uint16_t{1} << channel_);
      delayMicroseconds(12);
      writeTriggers(0);
      sentAt_ = micros();
      started_ = waiting_ = true;
      return -1;
    }

    portENTER_CRITICAL(&lock_);
    const bool complete = complete_;
    const uint32_t width = complete ? widthUs_ : 0;
    const bool finished = complete || now - sentAt_ >= EchoTimeoutUs;
    if (finished) active_ = -1;
    portEXIT_CRITICAL(&lock_);
    if (!finished) return -1;

    const int measured = channel_;
    const uint16_t cm = width <= EchoTimeoutUs ? (width + 29) / 58 : 0;
    distances_[measured] = cm;
    if (measured < SlotCount) readings_[measured].sample(cm, 45, 65);
    else readings_[measured].sample(cm, 35, 55);
    channel_ = (channel_ + 1) % Count;
    waiting_ = false;
    return measured;
  }

  int level(int channel) const { return readings_[channel].level(); }
  uint16_t distance(int channel) const { return distances_[channel]; }
  bool initialized() const {
    for (const auto &reading : readings_) if (!reading.initialized()) return false;
    return true;
  }

 private:
  static constexpr uint32_t PingIntervalUs = 60000;
  static constexpr uint32_t EchoTimeoutUs = 26000;

  struct InterruptContext {
    UltrasonicSensors *driver;
    int index;
    gpio_num_t pin;
  };

  static void onEcho(void *arg);

  static void writeTriggers(uint16_t mask) {
    digitalWrite(TriggerLatch, LOW);
    shiftOut(TriggerData, TriggerClock, MSBFIRST, mask >> 8);
    shiftOut(TriggerData, TriggerClock, MSBFIRST, mask & 0xff);
    digitalWrite(TriggerLatch, HIGH);
  }

  PresenceFilter readings_[Count];
  uint16_t distances_[Count] = {};
  InterruptContext interrupts_[Count];
  portMUX_TYPE lock_ = portMUX_INITIALIZER_UNLOCKED;
  int channel_ = 0;
  int active_ = -1;
  bool waiting_ = false;
  bool started_ = false;
  bool riseSeen_ = false;
  bool complete_ = false;
  uint32_t sentAt_ = 0;
  uint32_t riseUs_ = 0;
  uint32_t widthUs_ = 0;
};
