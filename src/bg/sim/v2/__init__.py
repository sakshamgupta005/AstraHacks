"""Simulation v2: rule-based driver and shop bots on OpenStreetMap cities.

Everything in this package is hidden truth (personalities, trust, shop traits, fraud key,
story logs). Code outside `src/bg/sim/` must not import it (tests/test_hidden_truth.py).
Bots are plain Python rules with seeded RNGs: no AI, no LLM, no API keys.
"""
