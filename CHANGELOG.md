# Changelog

Versions up to 3.7.3 are klipper_estimator's, the Rust program that this
began as. MinutesLeft counts from 0.1.0.

## 0.1.0 (not released)

- The Rust program is replaced by a Python library.
- Core: named and counted steps, a table of the moves, robust learning
  between prints, a countdown, and three levels of input.
- Klipper reader: the time of the moves (after klipper_estimator), tool
  changes, the steps before the first layer, the points of a bed mesh, M73
  marks and the slicer's estimate to fall back on.
- Events from the Snapmaker U1's klippy.log.

Different from klipper_estimator in the time of the moves: it follows G91,
M220 and MINIMUM_CRUISE_RATIO; the filament's own limits also hold for wipes;
each tool has its extruder's limits; `G4` without a time is none; heating and
homing have no made-up time.
