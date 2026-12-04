# Glossary

The words Factory's agents use, in records and in messages. One line per term: what it is, what
not to confuse it with, and older names it replaces. When you meet an older name, read it as the
current one.

## The team

| Term | What it is | Not to be confused with | Older names |
|---|---|---|---|
| **Owner** | The person who owns Home Lab; defines and tests user stories and decides risk class 4. | — | "the user", in agent text |
| **Role** | A job in the team with its purpose, authority and skills, defined once on its **role card** in the Handbook. | an agent | — |
| **Agent** | A role at work: one role, run by one harness and model, in one session. | the role | — |
| **Director** | Holds strategy, direction and engineering; decides what starts next; the owner's counterpart. | the Factory Manager | Development Orchestrator, main orchestrator, strategy orchestrator, Factory's chat kind `orchestrator` |
| **Project Orchestrator** | Runs one project: designs its work, cuts slices, writes briefs, accepts or returns work, pushes its work through. | the Director | planner, project chat, "the chat" |
| **Secretary** | The entrance: takes in ideas and reports, triages ideas, answers status questions from the records, sends the daily digest. | — | — |
| **Executor** | Implements one slice in one repository and returns a handover. | the harness that runs it | worker |
| **Reviewer** | Checks that work is correct: the diff before the merge, the UI and services after the install, architecture when triggered. | the owner's test of a story | acceptance tester, review run, slice-review |
| **Factory Manager** | The later background role: watches operations, detects, logs reports, opens bugs, proposes; does not fix. | the Director | — |
| **Harness** | The program that runs an agent: Claude Code, Codex, later Pi. | the model | executor (meaning the tool) |
| **Chat** | A lasting Workshop thread for one role and scope; the owner sees the Director's and the Project Orchestrators'. | a session | — |
| **Work chat** | A chat a Project Orchestrator opens for one larger piece of work that needs several executors and reviewers coordinated; hidden from the owner; small work needs none. | the Project Orchestrator's own chat | feature chat |
| **Session** | One continuous stretch of an agent's work inside a chat, from start to close; it ends with a closing note. | the chat | conversation, turn |
| **Closing note** | What a session writes into the records when it closes: what it was doing, what is open, what it promised. | an executor's handover | handover note |

## The units of work

| Term | What it is | Not to be confused with | Older names |
|---|---|---|---|
| **Project** | One product with its own repository: the Platform, Factory, med-ask, … | an area of Workshop | — |
| **Idea** | Something logged that might become work; not placed yet. | a report | inbox entry (once triaged) |
| **Report** | One thing someone saw go wrong; evidence, not work. | a bug | issue |
| **Work item** | The top-level unit of work, with a **kind**: user story, bug or maintenance; one project, except a story that spans projects. | a feature | milestone |
| **User story** | A work item: what a user can do when it is done; holds features; the owner tests it. | a feature | milestone |
| **Bug** | A work item: one cause to fix; reports attach to it; holds slices directly. | a report | issue |
| **Maintenance item** | A work item: background work that keeps a project in shape; holds slices directly. | a bug | chore |
| **Feature** | One new capability in one repository, under a user story, with acceptance criteria and checks. | a user story | — |
| **Slice** | One step of a feature, bug or maintenance item: one executor session, one branch, one PR, one done-criterion; after it the product still works. | a ticket | — |
| **Ticket** | A part of a slice, cut by the cutter. Not in use yet. | a slice | task (the Platform's tables) |
| **Run** | One execution of a slice, ticket, review or cut by one agent, with its record. | a session | — |
| **Step** | One action the Platform takes inside a run: a clone, a checkout, a tool call. | a slice | task |

## The places

| Term | What it is | Not to be confused with | Older names |
|---|---|---|---|
| **Home Lab** | **The whole system**: the Platform, Factory and Workshop, the node and the Mac, the apps; what the owner built and shows. | the Platform | — |
| **The Platform** | The base that applications build on: the gateway, the runs service, the launcher, the deployer, the node's services. | Home Lab, the whole | "Home Lab" for the platform |
| **Factory** | The development process as software: Workshop, the runner, its database, the chats, the Handbook. | Factory.ai | control plane (the `cplane` command keeps its name) |
| **Workshop** | Factory's web app, where the owner sees work items, chats and digests; also the console for the Platform's pages. | Factory as a whole | — |
| **The node** | The always-on server ; hosts the Platform, Factory and the apps. | the Mac | the server |
| **The Mac** | The owner's MacBook: local inference later, and the owner's terminal. | the node | — |
| **Repository** | One git repository on GitHub, usually one per project. | a project | repo |
| **Handbook** | The space for how we work: operating system, role cards, generic skills; in the factory repository, public. | Product documents | AGENTS.md as a rule book, memory |
| **Direction** | The space for where we go and why: strategy, portfolio, project one-pagers, research; in a private planning repository. Also Workshop's area for it. | Work records | Strategy (the Workshop area) |
| **Work records** | The space for what we are doing now: ideas, reports, work items, features, slices, runs, reviews, decisions on work; in Factory's database, seen in Workshop. | Direction | — |
| **Product** | The space for what exists today: code, its documents, project skills, contracts; in each project's repository. | Direction | — |
| **Runner** | The part of Factory that starts ready slices, takes their commits, opens and merges PRs, and records attention. | an executor | scheduler |
| **Fence** | The sandbox each executor runs in on the node. | the runner | — |
| **Gateway** | LiteLLM on the node; every API-key model call goes through it, by purpose. | Vercel AI Gateway, a provider behind it | router |
| **Deployer** | The node's installer: installs, health checks, rollbacks. | the runner | — |

## Checks and gates

| Term | What it is | Not to be confused with | Older names |
|---|---|---|---|
| **Check** | Any verification of work; the **check menu** lists the kinds. | a gate | — |
| **CI** | The automatic tests on every PR. | the review | — |
| **Review** | The Reviewer's check of a slice's diff against its brief, before the merge; ends with a **verdict**, pass or fix. | guard approval; sign-off | slice review, review run, PR review |
| **Architecture review** | A wider review, triggered by a module many others use, many files, a dependency upgrade, two corrections in one item, or any rollback. | the review | wider review |
| **Cross review** | For risk class 2: the review by a model of the other vendor (Claude for Codex's work, and the other way round). | — | other-vendor review |
| **UI walk-through** | The Reviewer uses the website as a user: clicks, forms, results, console, network, data. | the owner test | live test |
| **Service check** | After an install: health and one real request, compared with what was expected. | a probe | — |
| **Probe** | A real request through a run path or harness, to prove it works before relying on it. | a service check | — |
| **Sign-off** | The Project Orchestrator's decision on a slice after its handover and review; the result is **accepted** or **returned** (with a correction). | the review's verdict | — |
| **Acceptance check** | The Reviewer's check of a finished feature, bug or maintenance item against its acceptance criteria; the **checking** stage. | the owner test | acceptance test, acceptance tester |
| **Owner test** | The owner's test of a user story, following its **test guide**. | the acceptance check | testing review, milestone test |
| **Gate** | A check that stops progress until it passes: the **merge gate** (CI and the review), an evidence gate between two slices. | a check that only informs | — |
| **Guard file** | A file only the owner may approve changes to (code owners). | an ordinary file | protected file |
| **Guard approval** | The owner's approval on GitHub of a change to a guard file; risk class 4. | the review | GitHub review |
| **Risk class** | The risk of a change, 1 to 4; decides who must approve. | complexity | class |
| **Complexity** | How hard a piece of work is: **simple · standard · complex**; the executor configuration maps it to a model and an effort. | risk class; effort | level; light · standard · strong |
| **Effort** | A model's own reasoning setting (low, medium, high, …). | complexity | — |
| **Escalation** | A question or decision above an agent's authority, sent up the chain. | a report | — |
| **Notice** | A message that reaches the owner's phone. | the daily digest | alert, ping |

## Documents

| Term | What it is | Not to be confused with | Older names |
|---|---|---|---|
| **Brief** | The exact, self-contained prompt an executor receives for one slice: done-criterion, allowed files, checks, merge order. | an assignment | slice brief, task prompt |
| **Assignment** | What the Director gives a Project Orchestrator: a work item, what it serves, its limits. | a brief | story brief |
| **Project one-pager** | One page per project in Direction: purpose, target, the reasons behind its standing choices. | the repository's README | project brief, project charter |
| **Design** | A work item's or feature's agreed design; on its record while the item is open; at close, what became true moves to the repository and the design retires. | a one-pager | design in the plan |
| **Handover** | The executor's final report: what was done, what ran, what is open. The final message's kind is handover, question, escalation or waiting. | a closing note | — |
| **Closing note** | What a session writes when it closes. | a handover | handover note |
| **Test guide** | How the owner tests a user story: short steps and what to expect. | acceptance criteria | — |
| **Daily digest** | The Secretary's one message a day: discarded, parked, attached, each with one-tap undo. | a notice | — |
| **Weekly direction note** | The Director's note to the owner: on course, drifted, corrected, needs the owner. | the daily digest | status update |
| **Operations report** | What the Factory Manager writes after a pass: costs and consumption, repeated failures, what looks wrong, its proposals. | a report (one fault seen) | findings |
| **Role card**, **skill**, **operating system**, **glossary** | The Handbook's parts: a card per role; a file per procedure; the shared base every agent loads; this ontology. | — | rules kept in memory or in `AGENTS.md` |
| **`AGENTS.md`** | A repository's guide for agents working in it: what exists and how to work there; Product only. | the Handbook | — |
| **`DECISIONS.md`** | A repository's standing constraints, one line each; the reasons live in the project one-pager. | a design | — |
| **Contract** | The committed schema between two repositories, and its **pin** on the user side. | `DECISIONS.md` | — |
| **Run record** | Factory's record of one run: what ran, its outcome, tokens and time; its logs belong to it. | a handover | run files (as records) |
