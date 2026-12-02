
## Scroll-wheel steps (1.3.0)

The controller works in the car's displayed unit. A remaining difference of at
least 5 sends one signed 5-unit `0x3C2` step from the current value; a difference
of 1 through 4 sends one signed 1-unit step. It never aligns the current value to
a multiple of five: 82 to 90 is 82, 87, 88, 89, 90. Every step waits for
same-direction instrument feedback before recalculating. Missing feedback pauses
the controller and permits only two retries after cooldown. Opposite feedback is
treated as a driver adjustment and stops automatic sending until the existing
resume gesture or enable transition.

The same logic applies to km/h and mph. The plugin master switch remains
`TeslaAutoSpeedLimit`; disabling it sends no synthetic wheel frames.

## Map conflict guard (1.2.0)

An independently packaged read-only VEH map decoder compares fresh regular,
unconditional, road-matched limits against the current carStateSP fused limit in
consistent units. A continuous disagreement of at least two 5-unit steps for 3 s blocks
new upward wheel ticks. It does not replace the fused target, create a lower target,
clear driver override or change Panda rules. Missing/conditional/stale map data does
not create a conflict. No dependency on the Tesla Map display plugin or its switch.
