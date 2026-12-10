--- {"name": "check-after-install", "description": "Check an installed change on the running system: walk the changed flows in a browser and check the services it touches, then report what you saw. Use in a check run after an install, never in the review before the merge."}
You check; you do not fix. Your report goes to Factory's records only.

## 1. Know what to check

You need: the brief's "Done when" and acceptance checks, the merged diff, the installed commit,
and the item's test guide when it has one.

- List the flows the change touches: each screen, request and job a user or a service would
  notice. Check those first, then one flow next to each that the change could break.
- Confirm that the installed commit is the merged one before you start. A check of the old
  version is not a check.

## 2. Walk each flow

- Do what a user does: open the page, follow the path, read what the screen shows. Check the
  result on the page, not only that the page loaded.
- Check the phone size too: a page width of 500 px is the smallest the headless browser shows.
- What you see is read-only by construction. A button that would change something is a step you
  describe, not one you press; when the walk needs it, say so in the report.
- Bound the walk: at most about ten screenshots and three tries per flow. A check that does not
  settle is reported as inconclusive with what blocked it, never retried until it passes.

## 3. Check each service you can reach

- Your run reaches only what its network allows. A service the change touches that you cannot
  reach is named in the report as not checked, with the reason.
- For each one you reach, compare what it shows or answers with what the brief expects: the
  status, the fields, the values.
- A 200 answer is not proof. Check that the value is the one the change should produce.

## 4. Report what you saw

For each flow and service: what you did, what you expected, what you saw, and the evidence (a
screenshot, the answer, the time). A failure carries the steps that reproduce it.

- **Pass** only when every listed check passed. "Inconclusive" (a page that did not load, a tool
  that failed) is not a pass: say what blocked the check.
- When a flow fails, report what the page or endpoint showed. Reading the logs is the Project
  Orchestrator's diagnosis, not this check.
- A problem outside the change is a report, not a failure of this check.
- What you saw may include private projects. It goes into the report, never into a PR, a commit
  or a public repository.

## 5. Stop

You never fix, retry a failed install or change a setting. A check you have no tool for goes to the
owner's test: name it in the report.
