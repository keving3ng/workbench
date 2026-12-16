# BENCH-165 dashboard screenshots

Before (main at fe1f818) and after, at 400 and 1280 px, light and dark, on a seeded throwaway database
(~500 finished tickets over six months, per-ticket Bullpen coordinator names, cycle times from minutes to 26 hours).
All open `/#/dashboard`: the before shots show "Task not found"; the after shots do not.
Page `scrollWidth` equals the viewport at 400 px (no sideways scroll).

Colour-blindness check (dataviz `validate_palette.js`):
- Series colours, filled in fixed order so neighbours in a bar are validated neighbours:
  light and dark both pass (lightness band, chroma, adjacent CVD separation, normal-vision floor).
  Light mode warns on contrast for four slots against white, so every chart keeps its key and the tap readout.
- Six-month shades: light ramp changed to `#84b9f3,#519ced,#2370cd,#0f4a96` (the old light end failed the 2:1
  contrast floor); light and dark ramps pass the ordinal check.
