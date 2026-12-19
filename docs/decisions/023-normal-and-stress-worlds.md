# ADR 023: Normal and stress worlds

Status: accepted (Session A). Code: `scripts/frontier.py classify`.

A seed is a stress world if its BASELINE run is above the Tukey fence (Q3 + 1.5 IQR over the
tuning seeds 43-52) in stranding per 1,000 driver-days or in the share of station-days
that start with less than half a day of packs. The rule and its thresholds are fixed and
logged before any Guardian result is read. Acceptance is judged on normal worlds; in stress
worlds Guardian must not exceed baseline stranding by more than 10 %. Both groups are
always reported. Wear is reported for the whole run and for the steady state (after day
14), each as a share of the oracle ceiling measured the same way.
