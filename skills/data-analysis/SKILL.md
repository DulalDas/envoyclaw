---
name: data-analysis
description: Load a CSV/JSON file, profile it, answer a question with numbers, and explain the result plainly.
---
# Data analysis

- Use Python's standard library (`csv`, `json`, `statistics`) unless the
  environment has more. Never paste a whole dataset into the prompt:
  read the header and 5 rows, then compute.
- Profile first: row count, columns and types, missing values,
  duplicates, min/max/mean/median, obvious outliers. Report data
  problems before conclusions.
- Answer the actual question with the number, the method (one line) and
  the caveats (sample size, missing data, time range).
- Show the small table that proves it (top 10, grouped totals). For a
  chart, write a CSV/SVG and name the file.
- Prove it: re-run the computation a second way (e.g. sum by loop vs.
  by group) and confirm the totals match; state both.
- Do not extrapolate beyond the data. Say "correlation, not cause" when
  that is all the data shows.
