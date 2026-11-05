---
description: Selects the one active design mode and the one active plan, and ranks them above other style rules
alwaysApply: true
---

# Mode controller

Two axes. Name one to change it. Say both in the first reply of a chat.

**Design mode** (how code is written). Default: design runtime.

- design runtime → read `.agents/skills/design-runtime/SKILL.md`
- professional design → read `.agents/skills/professional-design/SKILL.md`
- development → read `.agents/skills/development/SKILL.md`

**Plan** (no application code). Default: none.

- plan-literature, plan-litrature → read `.agents/skills/plan-literature-review/SKILL.md`
- plan-architecture → read `.agents/skills/plan-architecture/SKILL.md`
- plan-implementation, plan-implimentation → read `.agents/skills/plan-implementation/SKILL.md`

**Tests.** One level, matching the phase. Do not load the other two.

- unit test, or a test written in professional design → read `.agents/skills/test-core/SKILL.md`
- advanced logic, vectorize, parallel → read `.agents/skills/test-advanced/SKILL.md`
- system test, api test, or a check written in development → read `.agents/skills/test-application/SKILL.md`

Design runtime writes no tests. The core-logic function stays the oracle for the advanced tests. The route tests do not re-prove the geometry.

**Pipeline.** "orchestrate" or `/orchestrator` → read `.agents/skills/orchestrator/SKILL.md`. That runs plan-implementation, then one implementation slice, then a review. It is not a third design mode.

