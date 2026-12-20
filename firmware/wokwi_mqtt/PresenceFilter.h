#pragma once

#include <stdint.h>

class PresenceFilter {
 public:
  static constexpr int Unknown = -1;
  static constexpr int Free = 0;
  static constexpr int Occupied = 1;

  constexpr void sample(uint16_t cm, uint16_t occupiedAt, uint16_t freeAt) {
    if (samples_ < 4) ++samples_;
    if (cm < 2 || cm > 400) {
      resetCandidate();
      if (misses_ < 3) ++misses_;
      if (misses_ == 3) level_ = Unknown;
      return;
    }
    misses_ = 0;
    const int next = cm <= occupiedAt ? Occupied : cm >= freeAt ? Free : Unknown;
    if (next == Unknown || next == level_) {
      resetCandidate();
    } else if (next != candidate_) {
      candidate_ = next;
    } else {
      level_ = next;
      resetCandidate();
    }
  }

  constexpr int level() const { return level_; }
  constexpr bool initialized() const { return level_ != Unknown || samples_ == 4; }

 private:
  constexpr void resetCandidate() { candidate_ = Unknown; }

  int level_ = Unknown;
  int candidate_ = Unknown;
  uint8_t misses_ = 0;
  uint8_t samples_ = 0;
};
