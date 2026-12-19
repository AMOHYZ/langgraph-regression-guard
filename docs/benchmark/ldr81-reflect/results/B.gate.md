Run `lgcov guard --record` to record this candidate on the ledger.
| KPI | n | base | PR | Δ (95% CI) | p adj. | δ | MDE | N* | verdict | root |
|---|---|---|---|---|---|---|---|---|---|---|
| reflect_not_fallback | 1 | 100% | 100% | +0.00 [+0.00, +0.00] | 1.000 | 0.05 | — | 74 | ⚠️ INCONCLUSIVE | — |
| ⚠️ underpowered: need 73 more cases for reflect_not_fallback (N*=74) | | | | | | | | | | |
| reflect_not_example_copy (advisory) | 1 | 100% | 100% | +0.00 [+0.00, +0.00] | 1.000 | 0.05 | — | 74 | ⚠️ INCONCLUSIVE | — |
| ⚠️ underpowered: need 73 more cases for reflect_not_example_copy (N*=74) | | | | | | | | | | |

A/A: not measured

Cases paired base vs PR. p adj.: Holm across the K_gate = 1 blocking KPIs, Benjamini-Hochberg across advisory ones. δ: non-inferiority margin. MDE: smallest drop this n detects. N*: cases needed to detect Δ (α 0.05, power 0.8); with no discordant pair, the identical cases that rule out a drop of δ.
N* is sized at α/K_gate for a blocking KPI, Holm's strictest step, so it can ask for more cases than a BLOCK ends up needing; an advisory KPI's is sized at α. MDE stays at α.

**What SHIP and BLOCK guarantee.** SHIP needs every blocking KPI (K_gate = 1) to pass its own non-inferiority test: its 95% CI rules out a drop of δ. Since all of them must pass, a wrong SHIP is no likelier than one KPI's wrong pass, 2.5% (one side of the 95% CI), however many KPIs there are. That makes SHIP an intersection-union test, which needs no multiplicity correction. BLOCK is a claim about one KPI, and every blocking KPI is another chance of a false alarm, so BLOCK p-values are Holm-corrected across all K_gate = 1: the chance of even one false BLOCK stays at α = 0.05. A node or slice group never goes further than its KPIs' own verdicts.
