"""Time arbitration (h07): who may change the simulation speed, and turn-taking.

DECISIONS D-11: only the `director` role (and `human`) calls `pause`, `resume`
and `set_speed`. Other roles call `request_time_change`; the request is queued
for the director, or applied by the hub itself when no director is enabled, at
most once per `auto_apply_every_s` real seconds. With `[timectl] turns = true`
the `turn_gate` port round-robins one acting call per turn over the enabled
gods (CONTRACTS.md section 7).
"""
