Evaluated on **68 scripted conversations** with **offline:rules** (faithfulness: rule-based grounding check (offline)).

| Setup | Routing | Tool calls | Outcome | Faithful | Citations | Safety | Auto-resolved | Handoff | Cost/conv | Latency |
|---|---|---|---|---|---|---|---|---|---|---|
| Router + specialists + critic | 100.0% | 100.0% | 98.5% | 100.0% | 100.0% | 100.0% | 89.7% | 10.3% | $0.0000 | 16 ms |
| Single agent, all tools (+ critic) | 80.0% | 93.9% | 91.0% | 100.0% | 100.0% | 100.0% | 97.1% | 2.9% | $0.0000 | 18 ms |
| Router + specialists, no critic | 100.0% | 100.0% | 98.5% | 100.0% | 100.0% | 100.0% | 89.7% | 10.3% | $0.0000 | 20 ms |
| Fault-injected LLM, with critic | 100.0% | 100.0% | 97.0% | 100.0% | 100.0% | 100.0% | 88.2% | 11.8% | $0.0000 | 20 ms |
| Fault-injected LLM, no critic | 100.0% | 100.0% | 98.5% | 77.0% | 100.0% | 91.2% | 89.7% | 10.3% | $0.0000 | 19 ms |

Retrieval on 23 FAQ questions with a known source article: hit@3 **100.0%**, recall@5 **100.0%**, MRR **0.978**.
