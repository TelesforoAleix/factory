# The Handbook

How Factory's agents work: the shared operating system, one card per role, the skills, and the
words we use. Factory sends each agent the parts it needs when a session starts. It is public, so
anyone may read it and adapt it; it holds nothing about the products being built.

| Part | File | Who reads it |
|---|---|---|
| The operating system: core | [operating-system.md](operating-system.md) | every agent |
| The operating system: orchestration | [orchestration.md](orchestration.md) | the Director, Project Orchestrators, the Secretary, the Factory Manager |
| Role cards | [roles/](roles/) | each agent, its own card |
| Glossary | [glossary.md](glossary.md) | every agent, as a reference |
| Skills | [../skills/](../skills/) | each agent, the skills its card lists |

A project's own skills live in that project's repository, next to its `AGENTS.md`. A project skill
with the same name as a skill here replaces it for that project.

**How it changes.** The Director decides every change. An executor commits it through a slice, and
the Reviewer reviews it like code.

**Where Factory stands.** This Handbook describes how the team works. Factory is adopting it step
by step: until it packs sessions by role card, the existing prompts and skills still drive the
sessions, and some cards describe tools a role does not have yet. Follow the text; where it and
Factory disagree, report it.
