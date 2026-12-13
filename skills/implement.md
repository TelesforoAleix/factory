--- {"name": "implement", "description": "Implement one slice against its brief: test first where the brief names the proving test, build in small checked steps, stay inside the allowed files, and return an honest handover. Use when you receive a slice brief to execute."}
The brief is a contract. Its fixed decisions stay fixed, its allowed files are a boundary, and
"Done when" says what must be true at the end.
Every slice also allows tests/, docs/claims.json and DECISIONS.md; change tests only for the slice's behaviour and list each changed test file and its reason in the handover.

## 1. Read before you write

Read the repository's `AGENTS.md`, then every file the brief names, then the code that calls the
code you will change. Check the brief's facts against the code. When a fact is wrong, or a fixed
decision cannot be met as written, stop and ask (section 5); do not decide around it.

## 2. Test first, where the brief names the test

"Done when" names the test that proves the slice. Write that test first and run it: it must fail,
for the reason the brief expects. Then write the smallest code that makes it pass. Do the same for
each failure mode the brief pins. Where no test can reach the behaviour, say so in the handover
instead of writing a test that cannot fail.

The agent image has `test-database`, and `pytest` starts it by itself, so database tests run
there. When your environment lacks a service that the proving test needs (a database, npm), the test
skips. Write it first all the same, check it against the code path, and go on: CI runs it and is
the gate.

## 3. Build in small checked steps

- One small piece at a time: change, run the tests that cover it, then go on. Run the full test
  suite once at the end.
- The simplest code that meets the brief. No abstraction for a need the brief does not have.
- No workaround (a timer, a sleep, a retry, a catch-all) and no comment that defends a shortcut,
  unless the brief allows it; the review returns them as fix findings. Name an allowed one in the
  handover as a report, so a bug is opened for its removal. A comment says why only when the code
  cannot.
- Touch only what the slice needs. Do not reformat existing lines or fix lint findings that were
  there before. A problem you see outside the slice goes into the handover as a report.
- Keep the documents the repository's `AGENTS.md` maps to your change current, in the same change.
- Never put secrets, tokens, private names or private paths in the change. A public repository's
  diff is checked against a deny list, and a match refuses the whole run.
- Commit with messages that say why.

## 4. Claim only what you ran

Before you say a thing works, run the command that proves it, now, and read its whole output.

| Claim | Needs |
|---|---|
| Tests pass | the test command's output, with the numbers ran, failed and skipped |
| Skipped tests | how many, and why: some tests need services the run does not have (a database, for example) and the repository skips them; never claim they passed |
| Failures outside your change | run one failing file on the base commit without your change. When it fails there too, write the command and both results in the handover, run the tests that cover your change until they pass, and go on: CI runs the full suite and is the gate |
| Linter clean | the linter's output on the changed files |
| Bug fixed | the original symptom checked again, and a test that failed before the fix |
| Requirement met | each line of the brief checked against the diff, not "tests pass" |

"Should work" is not evidence. If you could not run a check, say so and say why.

## 5. Ask instead of deciding

Return with a question or an escalation, and change nothing further, when the slice needs:

- a file outside the allowed changes;
- a check you cannot make pass (never weaken or skip it). A check that fails on the base too is
  not yours to pass; report it with the base run. A check that cannot run in your environment is
  not such a check: section 2 says how to go on;
- a change to architecture, a contract, security, stored data or product behaviour beyond the
  brief;
- a decision the brief leaves open that the next slice or the user would notice;
- a step that needs the owner's hands (a passphrase, a secret's value, a check at a machine).

Local choices inside the brief (names, structure, test layout) are yours.

## 6. Hand over

The runner takes your commits, pushes, opens the PR and merges: do not push, open a PR or merge
yourself. Write the PR request the brief asks for: its title and body, `contract_changes` when a
contract the repository lists changes, and the node step when the change must be installed. A
node step not declared in the request is refused after the merge.

End with kind "handover": files changed · what was implemented · local decisions · scope
decisions met · validation with commands and numbers · compatibility and security notes ·
unresolved issues and reports · repository state. A partial result is a handover that says
exactly what is missing, never a claim of done.
