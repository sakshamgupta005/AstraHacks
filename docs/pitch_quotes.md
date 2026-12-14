# Pitch quotes

Quotes we may use on slides, verbatim, with exact source. Add only what we have read in
the source ourselves.

## Schimpe et al. 2018: the paper our ageing model comes from

> "The model can also serve to develop operational strategies for the energy management
> system, in order to reduce cell degradation by avoiding high-stress factor conditions,
> i.e. high SOC for long storage durations and high current rates at a high state of
> charge."

M. Schimpe, M. E. von Kuepach, M. Naumann, H. C. Hesse, K. Smith, A. Jossen,
"Comprehensive Modeling of Temperature-Dependent Degradation Mechanisms in Lithium Iron
Phosphate Batteries", *J. Electrochem. Soc.* 165(2) A181–A193 (2018),
doi:10.1149/2.1181714jes. Outlook section, **p. A192**. Open access, CC BY 4.0.

How we use it: this is what our scheduler does. It keeps packs out of "high SOC for long
storage durations" by charging just in time, overnight and during the day
(`src/bg/sim/policies/scheduler.py`; numbers in `docs/savings.md`).
