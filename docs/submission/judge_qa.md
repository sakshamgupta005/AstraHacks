# Battery Guardian judge rehearsal

Internal draft. The [numbers sheet](../numbers_sheet.md) and [claims register](../claims.md) currently clear no headline result. Use the evidence links to check each answer. Refresh after the blind verdict.

## What changes for a station?

1. **What does Guardian decide?** It decides which waiting packs to start charging and when to offer a driver a different swap option. [Readiness](../readiness.md)
2. **Why would a shop ever wait to charge?** If full stock already covers the next rush, starting a pack later could shorten its time sitting full. The risk is running short if demand arrives early. [Charging policy](../../src/bg/sim/policies/scheduler.py)
3. **What would you show an operator at opening time?** I would show ready stock, expected handouts and the charge starts needed before the next peak. That screen is proposed. [Planner](../../src/bg/brain/pipeline.py)
4. **How does a forecast become an action?** The planner compares expected arrivals with stock and charging completions, then decides which packs to plug in. [MPC planner](../../src/bg/brain/mpc/planner.py)
5. **Can you guarantee a full pack?** A forecast can be wrong. We would check current stock and commitments before making an offer and measure how often drivers still leave without service. [Service rules](../acceptance_log.md)
6. **What if a driver declines?** Guardian records the reply. A driver can still follow their own route. We need field observations to estimate actual uptake. [Offer logic](../../src/bg/learn/nudge.py)
7. **Why move a driver instead of moving batteries?** A nearby shop might already have spare stock. We need to include the driver's detour and any incentive when comparing that choice with moving inventory. [Fleet decision](../decisions/027-fleet-right-sizing.md)
8. **What would make you cancel a redirect?** I would cancel if the destination lacks spare stock, the trip exceeds available range or the shop closes before arrival. These checks need integration review. [Routing prototype](../../src/bg/learn/nudge.py)
9. **Who pays for incentives?** The operator would fund them. We would deduct the incentive bill when estimating value and check what drivers actually redeem. [Mentor questions](../questions_for_mentors.md)
10. **Why would a shop accept fewer visits?** It might lose income. We need shop-level earnings before and after redirects and a funded compensation rule before a pilot. [Readiness](../readiness.md)

## Evidence and evaluation

11. **What result can I quote today?** We can demonstrate the decision process. The claims register has no approved headline saving. [Claims](../claims.md)
12. **What happened to the earlier pitch figures?** A review found that Guardian could see hidden shop availability. We withdrew the affected results. [Readiness correction](../readiness.md)
13. **How do you stop that happening again?** A restricted view controls what the policy sees. Tests check source access and exercise policies against the restricted view. [Wall tests](../../tests/test_hidden_truth.py)
14. **Can the model read tomorrow's demand?** The forecast uses prior observations. Future demand comes from scenarios. A replay must cut off inputs at the forecast time. [Forecast tests](../../tests/learn/test_station_forecast.py)
15. **What does the baseline do?** It represents the simulator's usual charging practice. We need an operator's charging logs to establish whether it matches a particular shop. [Baseline assumptions](../questions_for_mentors.md)
16. **What makes a comparison fair?** Run both policies under matched random conditions, then compare outcomes within each seed. Report the uncertainty across seeds. [Run register](../acceptance_log.md)
17. **Can a great battery result outweigh worse service?** Both registered service limits must pass. A wear benefit alone cannot qualify a policy. [Service rules](../acceptance_log.md)
18. **How do you count a driver who tries several shops?** Group linked attempts into a visit chain and report retries separately. This lets judges see both the final outcome and the extra travel. [Visit accounting](../acceptance_log.md)
19. **What if the result depends on dropping a bad seed?** The verdict includes every registered seed. A difficult case can motivate a diagnostic run while its original result stays in the record. [Run register](../acceptance_log.md)
20. **What if the test is too small to tell?** Report uncertainty and joint power. A result that cannot establish the required service limits leaves the decision open. [Service rules](../acceptance_log.md)

## Forecasting and control

21. **What information does the current station forecast use?** It estimates handouts from recent observations at the same local hour. [Station forecast](../../src/bg/brain/forecast.py)
22. **Why might completed swaps understate demand?** A driver who encounters an empty shelf may leave without a handout. We need failed visits alongside swap counts. [Demand handling](../../src/bg/brain/pipeline.py)
23. **Did you keep the learned forecaster?** We retained the existing predictor. The challenger reduced rush-hour error on a training replay and missed the coverage requirement. [Development report](../reviews/PART_7_forecast.md)
24. **How do you define a rush?** Each station has its own pattern. We compare demand at a local hour with that station's average during active hours using completed days. [Forecast backtest](../../src/bg/learn/station_forecast.py)
25. **Why should I care about prediction intervals?** A narrow range that misses real peaks can make a shop hold too few ready packs. We score how often actual handouts fall inside it. [Forecast backtest](../../src/bg/learn/station_forecast.py)
26. **Why use model predictive control?** Starting a charge ties up a plug. The planner considers how that choice changes the stock available for later arrivals across several demand scenarios. [Model](../../src/bg/brain/mpc/model.py)
27. **What happens if the solver fails?** The planner signals failure so the caller can fall back. We count failed solves separately in the replay. [Planner](../../src/bg/brain/mpc/planner.py)
28. **What does the fast student learn?** It predicts how many waiting packs of each charging duration the planner would start. The implementation caps starts by free chargers and eligible packs. [Student](../../src/bg/learn/mpc_student.py)
29. **Does copying planner actions prove equivalent service?** Small differences can compound. We need full runs that let today's decisions change tomorrow's stock. [Part 6 backtest](../../scripts/learn/mpc_student_backtest.py)
30. **What if telemetry stops?** The optional fallback can start charging waiting packs up to free plug capacity. A pilot must test when it activates and when control returns. [Fallback](../../src/bg/brain/pipeline.py)

## Battery life and fleet economics

31. **Why measure how long packs sit full?** The ageing model assigns a cost to time at high charge. The practical question is whether packs actually wait full long enough for a scheduling change to matter. [Validation plan](../degradation_validation.md)
32. **How do you separate ageing while parked from ageing through use?** We account for storage conditions and cycling separately. A fleet change can move them in opposite directions. [Fleet study](../decisions/027-fleet-right-sizing.md)
33. **Have you proved that storage charge has the same effect on our packs?** Independent validation remains open. We need ageing observations across storage charge and temperature for the operator's cells. [Validation plan](../degradation_validation.md)
34. **What if the operator uses another chemistry?** We would check its storage and cycling response before applying the model. Chemistry is a field question for the operator. [Mentor questions](../questions_for_mentors.md)
35. **Could you win by leaving batteries empty at the finish?** The comparison accounts for restoring end stock so postponed work still has a cost. [Terminal correction](../readiness.md)
36. **Could you protect one pack by wearing out another?** Yes. We dropped age-based routing after it moved wear between packs. The reported comparison must cover the whole fleet. [Readiness](../readiness.md)
37. **What does the ceiling mean?** It estimates the room to improve under the benchmark's assumptions. The unlimited-charger case relaxes a constraint real shops face. [Oracle limits](../readiness.md)
38. **How would you turn wear into rupees?** Start with the operator's pack cost and replacement threshold. Show how the result changes across price assumptions, then deduct incentives and driver costs. [Cost questions](../questions_for_mentors.md)
39. **What would invalidate the business case quickly?** If telemetry shows most ready packs leave soon after charging, there may be little full-shelf time left to remove. [Mentor questions](../questions_for_mentors.md)
40. **Will the operator need fewer packs?** That is a separate registered question. We would search for the smallest fleet that meets the same service rules under each policy. [Fleet protocol](../decisions/027-fleet-right-sizing.md)
41. **Why keep fleet savings separate from wear savings?** Removing spare packs changes charging opportunities and cycling per pack. Each fleet size needs its own measured cost. [Fleet protocol](../decisions/027-fleet-right-sizing.md)
42. **Can the current stock serve more drivers?** We would hold stock fixed and increase driver demand until service fails. That capacity estimate is still proposed. [Fleet protocol](../decisions/027-fleet-right-sizing.md)

## Data and simulation

43. **Where did the shop locations come from?** The team supplied a station list. The geography report describes duplicate removal, boundary filtering and site selection. [Site report](../reports/world_v3.md)
44. **Are the drivers actual customers?** They are simulated drivers with rule-based behaviour. Their habits and response assumptions require operator checks. [Readiness](../readiness.md)
45. **How do you distinguish assumptions from external evidence?** Check the source entry for each parameter. The geography notes explain how the map inputs were prepared. [Sources](../../config/sources.yaml) · [Map provenance](../data-sources.md)
46. **What if the traffic pattern differs by city?** We would replace the travel-time profile and recheck arrival times and service before extending the result. [Travel model](../reports/world_v3.md)
47. **Why do you need a warm-up period?** At startup, the forecaster has little history. We inspect daily wear, failed visits and station stock to see when the starting conditions stop dominating. [Warm-up report](../acceptance_log.md)
48. **Can a snapshot give a challenger a head start?** Each arm inherits the same baseline history. The handover changes policy settings and keeps prior observations. [Branch code](../../src/bg/sim/branch.py)
49. **How do you know a restored run is reproducible?** The snapshot tests compare the continued state with an uninterrupted run. That checks replay fidelity under the tested configurations. [Snapshot tests](../../tests/test_snapshot.py)
50. **Why spend compute on a full run after screening?** Earlier policy choices change future demand and inventory. The full run captures those effects from the start. [Run register](../acceptance_log.md)
51. **How do you protect the blind test?** Register the seeds, policy and decision rule before running. Keep tuning on development data and record every attempt. [Run register](../acceptance_log.md)
52. **What would you do if calibration changes the verdict?** Keep the old result with its assumptions and label it superseded. Report the new configuration separately with the reason for the change. [Claims history](../claims.md)

## Pilot and failure cases

53. **What information would you ask for first?** Timestamped swap records, charger start and finish times, charge readings and shop hours would let us check how long ready packs wait. [Field questions](../questions_for_mentors.md)
54. **Would the first pilot control chargers?** I would begin with a read-only replay. Operators could inspect proposed charge starts against the shifts they actually worked. [Pilot status](../readiness.md)
55. **How would you respond to missing charger timestamps?** Withhold the saving estimate for affected stations and explain which records are missing. [Proposed audit](../readiness.md)
56. **What if a station appears to be cheating?** Send the evidence for human review. The radar can flag a suspicious record, and a telemetry fault could explain it. [Radar](../../src/bg/learn/fraud.py)
57. **How would you measure harm to honest shops?** Count distinct honest shops flagged over a fixed observation period. Also count repeat reviews since each consumes staff time. [Evaluation proposal](../readiness.md)
58. **How do you know a driver followed a redirect?** Look for a completed swap at the offered station within the observation window. A driver could arrive and leave empty, which the swap log alone cannot establish. [Offer outcomes](../../src/bg/learn/follow_through.py)
59. **Can a shop override the recommendation?** In a pilot I would give staff a manual override and log the reason. We would review repeated overrides for missing local information. [Operator questions](../questions_for_mentors.md)
60. **What would make you stop a pilot?** I would pause if service deteriorates, data quality prevents reliable decisions or shops bear uncompensated losses. We would agree on stop rules with the operator before deployment. [Service protocol](../acceptance_log.md) · [Shop income](../readiness.md)
