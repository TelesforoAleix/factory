# Functional tests

2026-11-08: the owner's Accept on Home merged this file, proving the approval path.

The normal-path tests drive a synthetic slice from ready through review, green CI, merge, a node-step answer and acceptance, and cover a failed CI job followed by a successful rerun. They use the GitHub client with simulated replies and a platform fake checked against the pinned run API schema; they do not exercise real GitHub or the real platform. A repeatable slice against those services remains future work.
