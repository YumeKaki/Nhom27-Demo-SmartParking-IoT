#include "../firmware/wokwi_mqtt/PresenceFilter.h"

constexpr bool slot_hysteresis_and_noise() {
  PresenceFilter slot;
  slot.sample(150, 45, 65);
  if (slot.initialized()) return false;
  slot.sample(150, 45, 65);
  if (slot.level() != PresenceFilter::Free) return false;
  slot.sample(20, 45, 65);
  slot.sample(55, 45, 65);
  slot.sample(45, 45, 65);
  if (slot.level() != PresenceFilter::Free) return false;
  slot.sample(45, 45, 65);
  if (slot.level() != PresenceFilter::Occupied) return false;
  slot.sample(64, 45, 65);
  if (slot.level() != PresenceFilter::Occupied) return false;
  slot.sample(65, 45, 65);
  slot.sample(65, 45, 65);
  return slot.level() == PresenceFilter::Free;
}

constexpr bool timeout_preserves_occupancy_then_marks_unknown() {
  PresenceFilter gate;
  gate.sample(35, 35, 55);
  gate.sample(35, 35, 55);
  gate.sample(0, 35, 55);
  gate.sample(401, 35, 55);
  if (gate.level() != PresenceFilter::Occupied) return false;
  gate.sample(1, 35, 55);
  if (gate.level() != PresenceFilter::Unknown || !gate.initialized()) return false;
  gate.sample(55, 35, 55);
  if (gate.level() != PresenceFilter::Unknown) return false;
  gate.sample(55, 35, 55);
  return gate.level() == PresenceFilter::Free;
}

constexpr bool boot_can_finish_in_dead_band_without_guessing() {
  PresenceFilter sensor;
  for (int i=0; i<4; ++i) sensor.sample(55, 45, 65);
  return sensor.initialized() && sensor.level() == PresenceFilter::Unknown;
}

static_assert(slot_hysteresis_and_noise(), "Slot hysteresis and noise filtering");
static_assert(timeout_preserves_occupancy_then_marks_unknown(), "Echo timeout and recovery");
static_assert(boot_can_finish_in_dead_band_without_guessing(), "Unknown startup state");
