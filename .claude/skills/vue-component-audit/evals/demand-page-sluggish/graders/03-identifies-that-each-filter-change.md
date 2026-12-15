---
type: llm
focus: trace
weight: 1
---

Identifies that each filter change sets loading to true, which removes the whole page content via the v-if at Demand.vue line 8 and remounts it, and proposes keeping content visible during refetch
