"""Guardian's brain rules (Session 10 side work): a propose -> shield -> act pipeline that
wraps any proposer (today's planner, later a learned model). Every rule sits behind its own
flag, default OFF, and reads observable data only. Status of every rule: Proposed.
See docs/brain/rules_catalogue.md."""
