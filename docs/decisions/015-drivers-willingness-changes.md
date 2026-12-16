# ADR 015: Drivers' willingness changes (simulator realism, hidden from Guardian)

Status: accepted (Session 8). Applies to every policy that sends offers. Values are
assumptions in `config/sources.yaml` (`willingness.*`).

A driver's price (coins per minute of inconvenience) was fixed for the whole run. Real
people change. Now his price today = his base price (value of time x hidden rigidity) x:
- **drift:** a slow random walk on the log price that pulls back to his own average
  (persistence 0.9 per day, long-run spread 0.3);
- **novelty:** his first 3 offers are about 25 % cheaper, then he settles;
- **disappointment:** when an accepted nudge goes badly (the promised packs are not ready,
  or the detour is more than 1.5x what we said + 3 min) his price rises ~65 % and the rise
  fades (70 % kept per day);
- **bad days:** on a busy day (20 %+ more trips than normal, ADR 014) detours (redirect,
  look-ahead) cost him ~50 % more.
A best-time message ("your station is quiet now") is worth INR 15 to him, scaled down when
he is less willing. The harness keeps his price each day (`truth_price_daily.npy`) to score
Guardian's learning; Guardian never reads it.
