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

A project's own skills live in `.factory/skills/<name>.md` in the format of [`skills/`](../skills/). A project skill
with the same name as a skill here replaces it for that project.

**How it changes.** The Director decides every change. An executor commits it through a slice, and
the Reviewer reviews it like code.

**Where Factory stands.** This Handbook describes how the team works. Factory now packs sessions by role card; runs receive their pack as skill files. Some cards describe tools a role does not have yet. Follow the text; where it and
Factory disagree, report it.
