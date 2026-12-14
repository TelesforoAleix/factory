"""One locked scheduling pass. Adapters keep external effects fakeable."""

import hashlib
import io
import json
import math
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg

from . import attention as attention_ops
from . import events, faults
from . import cut as cutter
from . import deny, fence, github_app, run_platform, run_records, state
from . import review as reviewer
from .eligibility import eligibility
from .executors import atomic_json
from .orders import Collector
from .planner import set_state
from .planning import ssh_command
from .text_bounds import ATTENTION_LIMIT, LOG_LIMIT, cut
from .times import now

REVIEW_TIMEOUT_SECONDS = 1800
POST_MERGE = ("contract-change", "docs-graph")
# Whole-slice review escalations; `cplane review <id> pass` overrides each of them.
REVIEW_FIX_AGAIN = "Review still asks for fixes after one repair"
REVIEW_MISSING_TWICE = "Review missing twice"
REVIEW_NOT_RESUMABLE = "Review asks for fixes; the slice run is not resumable"
REVIEW_ESCALATIONS = (REVIEW_FIX_AGAIN, REVIEW_MISSING_TWICE, REVIEW_NOT_RESUMABLE)
# A provider's declared contract breaks; the merge gate checks every change to one.
BREAKS_FILE = re.compile(r"contracts/([^/]+)/breaks\.json")
BOT_EVENTS = frozenset(
    {
        "question",
        "escalation",
        "merge",
        "owner-check",
        "contract-change",
        "docs-graph",
        "stuck",
        "unstuck",
        "chat-paused",
        "testing-review",
        "digest",
        "runner-failing",
        "runner-recovered",
    }
)
BOT_ACCEPTED_FIELDS = frozenset(
    {"id", "repo", "title", "state", "pr", "feature", "paused", "attention"}
)


def platform_paths(paths):
    """Translate path scopes into the forms accepted by the platform."""
    if paths is None:
        return None
    translated = []
    for path in paths:
        directory = path
        if path.endswith("/**"):
            directory = path[:-3]
        elif path.endswith("/*"):
            directory = path[:-2]
        if any(char in directory for char in "*?["):
            raise state.StateError("Platform cannot express path: " + path)
        translated.append(directory)
    return translated


def brief_allowed_files(brief):
    """Read exact paths from the first paragraph under Allowed changes."""
    lines = brief.splitlines()
    heading = next((i for i, line in enumerate(lines) if line.strip() == "## Allowed changes"), None)
    if heading is None:
        return None
    paragraph = []
    for line in lines[heading + 1:]:
        if line.startswith("#") or (paragraph and not line.strip()):
            break
        if line.strip():
            paragraph.append(line.strip())
    paths = []
    for entry in " ".join(paragraph).split(","):
        path = entry.strip(" \t`").removesuffix(".").strip(" \t`")
        if not path:
            continue
        if any(char.isspace() for char in path):
            raise state.StateError("allowed changes must be one comma-separated line of exact paths: " + path)
        if any(char in path for char in "*?["):
            raise state.StateError("allowed changes must be exact paths: " + path)
        paths.append(path)
    return paths


def notice_time(since, at):
    from . import digest

    local = since.astimezone(digest.LOCAL)
    notice_local = at.astimezone(digest.LOCAL)
    clock = local.strftime("%H:%M")
    return clock if local.date() == notice_local.date() else f"{local.day} {local:%B} {clock}"


def stuck_text(item, since, at, reason, result, slices):
    title = f'"{item["title"]}"'
    when = notice_time(since, at)
    if reason == "no new log activity":
        return f"{title} has not moved since {when}. The Director checks it."
    if reason == "checks pending":
        return f"{title} has waited for GitHub's tests since {when}. The Director checks it."
    start = f"{title} should have started at {when}"
    result = result or {}
    ids = result.get("ids", [])
    if ids and (result.get("status") == "blocked" or result.get("reason") == "overlapping files"):
        titles = {slice_["id"]: slice_["title"] for slice_ in slices}
        others = ", ".join(f'"{titles.get(id_, id_)}"' for id_ in ids)
        if result.get("status") == "blocked":
            return f"{start}. It waits for {others}. The Director checks it."
        return f"{start}. {others} changes the same files and goes first. The Director checks it."
    return f"{start} and has not ({reason.removeprefix('not started: ')}). The Director checks it."


def stuck_since(item, instant, *, resume_at=None, eligibility_result=None, usage_wait=False):
    """Return the start and reason of a current stalled interval, if any."""
    if usage_wait:
        return None
    attention = item.get("attention") or {}
    if (attention.get("kind") in ("question", "escalation", "node-step")
            and attention.get("answer") is None) or (
            attention.get("kind") == "merge" and not attention.get("approved")):
        return None
    if item["state"] == "ready":
        if item.get("paused") or not item.get("slot") or eligibility_result is None:
            return None
        slot = datetime.fromisoformat(item["slot"])
        if instant - slot < timedelta(hours=1) or eligibility_result.get("reason") in ("provider away", "usage_limit"):
            return None
        status = eligibility_result["status"]
        reason = "not started: " + status
        if eligibility_result.get("reason"):
            reason += ", " + eligibility_result["reason"]
        if eligibility_result.get("ids"):
            reason += " (" + ", ".join(eligibility_result["ids"]) + ")"
        return slot, reason
    if (item["state"] != "issued" and not (
            item["state"] == "escalated" and attention.get("kind") in ("question", "escalation")
            and attention.get("answer") is not None)) or not item["log"]:
        return None
    entries = item["log"]
    last = datetime.fromisoformat(entries[-1]["at"])
    for entry in reversed(entries):
        if entry['kind'] == 'waiting' and entry['data']['reason'] == 'usage_limit':
            try:
                logged_resume = datetime.fromisoformat(entry['data']['until'])
                if logged_resume > instant:
                    return None
                if resume_at is None:
                    resume_at = logged_resume
            except (TypeError, ValueError):
                pass
            break
    if resume_at:
        last = max(last, resume_at)
    candidates = []
    if instant - last >= timedelta(hours=2):
        candidates.append((last, "no new log activity"))
    pending = None
    for entry in reversed(entries):
        if entry['kind'] in ('checks', 'approval-checks') and entry['data']['status'] == 'pending':
            pending = datetime.fromisoformat(entry["at"])
        elif entry['kind'] in ('checks', 'approval-checks'):
            break
    if pending is not None and instant - pending >= timedelta(minutes=30):
        candidates.append((pending, "checks pending"))
    return min(candidates) if candidates else None


def export_bot(path):
    directory = os.environ.get("CPLANE_BOT_EXPORT")
    if not directory:
        return
    try:
        folder = Path(directory)
        if not folder.is_absolute():
            raise ValueError("export directory must be absolute")
        fence.trusted_directory(folder)
        with state.locked(path) as backend:
            data, notices = backend.load(), backend.notices()
            data["slices"] = [
                {
                    key: value
                    for key, value in item.items()
                    if (
                        key in BOT_ACCEPTED_FIELDS
                        if item["state"] in ("accepted", "dropped")
                        else key != "log"
                    )
                }
                for item in data["slices"]
            ]
            payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
            outbox = "".join(
                json.dumps(notice, ensure_ascii=False) + "\n"
                for _, notice in notices
                if notice.get("event") in BOT_EVENTS
            )
            outbox_path = folder / "slices.json.outbox.jsonl"
            if outbox_path.exists() and not outbox.startswith(
                outbox_path.read_text(encoding="utf-8")
            ):
                raise ValueError("notice history changed")
            gid = folder.stat().st_gid
            for destination, content in (
                (outbox_path, outbox),
                (folder / "slices.json", payload),
            ):
                name = None
                try:
                    with tempfile.NamedTemporaryFile(
                        mode="w",
                        encoding="utf-8",
                        dir=folder,
                        prefix=".cplane-bot-",
                        delete=False,
                    ) as stream:
                        name = stream.name
                        os.fchown(stream.fileno(), -1, gid)
                        os.fchmod(stream.fileno(), 0o640)
                        stream.write(content)
                    os.replace(name, destination)
                finally:
                    if name is not None and os.path.exists(name):
                        os.unlink(name)
    except Exception:
        print("cplane: bot export failed", file=sys.stderr)


def daily_export(path, day):
    """Publish the same private state/outbox pair and rotation as factory-export."""
    directory = os.environ.get("CPLANE_EXPORT_DIR")
    if not directory or not Path(directory).is_dir():
        raise state.StateError("Export directory unavailable")
    folder = Path(directory)
    names = []
    try:
        # Finish both private temporary files before publishing either one.
        with state.locked(path) as backend:
            payload = json.dumps(backend.load(), indent=2, ensure_ascii=False) + "\n"
            outbox = "".join(
                json.dumps(notice, ensure_ascii=False) + "\n"
                for _, notice in backend.notices()
            )
        for content in (payload, outbox):
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=folder,
                prefix=".factory-export.",
                delete=False,
            ) as stream:
                names.append(Path(stream.name))
                os.fchmod(stream.fileno(), 0o600)
                stream.write(content)
        destination = folder / f"factory-{day.isoformat()}.json"
        os.replace(names[1], Path(str(destination) + ".outbox.jsonl"))
        os.replace(names[0], destination)
        exports = sorted(
            (
                p
                for p in folder.iterdir()
                if p.is_file()
                and re.fullmatch(r"factory-[0-9]{4}-[0-9]{2}-[0-9]{2}\.json", p.name)
            ),
            reverse=True,
        )
        for old in exports[7:]:
            old.unlink()
            Path(str(old) + ".outbox.jsonl").unlink(missing_ok=True)
    finally:
        for name in names:
            name.unlink(missing_ok=True)


def hourly_export(path):
    from .feature_export import export

    # Match the timer wrapper: neither success output nor private diagnostics.
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        export(state.store(path).feature_export_snapshot())


class _StopLoop(BaseException):
    pass


HEARTBEAT = "/tmp/cplane-last-pass"
ALERT_AFTER = 5


def write_heartbeat(path=None, instant=None):
    """Atomically record the current time for the healthcheck."""
    target = Path(path or HEARTBEAT)
    instant = instant or datetime.now().astimezone()
    with tempfile.NamedTemporaryFile(
        "w", dir=target.parent, prefix=target.name + ".", delete=False
    ) as handle:
        handle.write(instant.isoformat() + "\n")
    os.replace(handle.name, target)


def run_loop(
    path,
    every,
    *,
    clock=None,
    wait=time.sleep,
    pass_once=None,
    daily=daily_export,
    hourly=hourly_export,
    heartbeat=None,
    notify=None,
    export=None,
):
    """Run sequential passes and wall-clock jobs, restoring signal handlers on exit."""
    if not math.isfinite(every) or every <= 0:
        raise state.StateError("--every must be a positive finite number of seconds")
    clock = clock or (lambda: datetime.now().astimezone())
    pass_once = pass_once or (lambda: Runner(path).run())
    heartbeat = heartbeat or write_heartbeat
    notify = notify or (lambda notice: state.store(path).append_notices([notice]))
    export = export or export_bot
    last_day = last_hour = None
    failures = 0
    first_failure = last_error = None
    alerted = False

    def stop(signum, frame):
        # Unwind an active pass so locks/transactions close just as on timer stop.
        raise _StopLoop

    previous = {}
    try:
        for sig in (signal.SIGTERM, signal.SIGINT):
            previous[sig] = signal.signal(sig, stop)
        heartbeat()
        while True:
            try:
                pass_once()
            except Exception as error:
                last_error = type(error).__name__
                if isinstance(error, state.StateError):
                    lines = str(error).splitlines()
                    last_error = f"StateError: {lines[0][:200] if lines else ''}"
                print(f"cplane: run failed: {last_error}", file=sys.stderr)
                failures += 1
                if failures == 1:
                    first_failure = clock().isoformat()
                if failures == ALERT_AFTER:
                    try:
                        notify(
                            {
                                "at": (notice_at := clock()).isoformat(),
                                "id": "runner",
                                "event": "runner-failing",
                                "text": f"Factory's scheduler has not worked since {notice_time(datetime.fromisoformat(first_failure), notice_at)}: "
                                "no slice starts or moves on. It keeps trying by itself. If no message says that it works "
                                f"again within 30 minutes, tell the Director. Error: {last_error}.",
                            }
                        )
                        alerted = True
                        export(path)
                    except Exception as problem:
                        print(
                            f"cplane: runner alert failed: {type(problem).__name__}",
                            file=sys.stderr,
                        )
            else:
                if alerted:
                    try:
                        notify(
                            {
                                "at": (notice_at := clock()).isoformat(),
                                "id": "runner",
                                "event": "runner-recovered",
                                "text": f"Factory's scheduler works again. It had stopped at "
                                f"{notice_time(datetime.fromisoformat(first_failure), notice_at)}. Nothing to do.",
                            }
                        )
                        alerted = False
                    except Exception as problem:
                        print(
                            f"cplane: runner alert failed: {type(problem).__name__}",
                            file=sys.stderr,
                        )
                if not alerted:
                    failures = 0
                heartbeat()
            instant = clock()
            day = instant.date()
            hour = (day, instant.hour)
            if (instant.hour, instant.minute) >= (3, 45) and day != last_day:
                last_day = day
                try:
                    daily(path, day)
                except Exception:
                    print("cplane: daily export failed", file=sys.stderr)
            if hour != last_hour:
                last_hour = hour
                try:
                    hourly(path)
                except Exception:
                    print("Factory feature export failed", file=sys.stderr)
            wait(every)
    except _StopLoop:
        pass
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


PULL_TIMEOUT = 60
GH_TIMEOUT = 60


class Git:
    def tidy(self, path, *, now=None):
        return

    def pull(self, path):
        if (path.parent / ".git").exists():
            fence.trusted_directory(path.parent)
            env = fence.host_environment()
            env["GIT_SSH_COMMAND"] = ssh_command()
            try:
                result = subprocess.run(
                    [
                        "git",
                        "-C",
                        str(path.parent),
                        "-c",
                        "core.hooksPath=/dev/null",
                        "-c",
                        "core.fsmonitor=false",
                        "pull",
                        "--ff-only",
                    ],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=PULL_TIMEOUT,
                )
            except subprocess.TimeoutExpired:
                raise state.StateError("briefs pull timed out") from None
            if result.returncode:
                reason = next((x.strip() for x in result.stderr.splitlines() if x.strip()), "")
                reason = re.sub(r"([A-Za-z][A-Za-z0-9+.-]*://)[^/\s@]*@", r"\1***@", reason)[:200]
                message = f"briefs fast-forward pull failed (exit {result.returncode})"
                raise state.StateError(f"{message}: {reason}" if reason else message)

    def commit(self, path):
        state.commit_state(path, Path(str(path) + ".outbox.jsonl"), "run", "pass")

    def branch(self, path):
        raise state.StateError("host branch read refused in fenced mode")


class BlockedPR(state.StateError):
    pass


class BranchConflict(state.StateError):
    pass


class SkillPackError(state.StateError):
    pass


def pack_attention(item):
    attention = item.get("attention") or {}
    return (attention.get("kind") == "escalation" and any(
        entry['kind'] == 'skill-pack-failure' and entry.get("at") == attention.get("since")
        for entry in item.get("log", [])))


class GitHubReadError(state.StateError):
    pass


def check_merge_info(info, expected=None):
    if expected and info["headRefOid"] != expected:
        raise state.StateError("PR head differs from platform branch tip")
    if info.get("state") != "MERGED" and (
        info.get("isDraft")
        or re.match(
            r"(?:\[blocked\]|blocked:|draft:|\[draft\])",
            info.get("title", ""),
            re.IGNORECASE,
        )
        or re.search(
            r"DO NOT MERGE|MERGE BLOCKER",
            info.get("title", "") + "\n" + (info.get("body") or ""),
            re.IGNORECASE,
        )
    ):
        raise BlockedPR("PR marked not for merging")


OWNER_LOGIN = "TelesforoAleix"


class GitHub:
    def is_public(self, repo):
        value = json.loads(self.call(repo, "api", f"repos/{repo}"))
        return value.get("visibility") != "private"

    def default_tip(self, repo):
        metadata = json.loads(self.call(repo, "api", f"repos/{repo}"))
        return self.branch_tip(repo, metadata["default_branch"])

    def branch_tip(self, repo, branch):
        from urllib.parse import quote

        result = json.loads(
            self.call(repo, "api", f"repos/{repo}/commits/{quote(branch, safe='')}")
        )
        sha = result.get("sha")
        if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{40}", sha):
            raise GitHubReadError("GitHub branch tip unavailable")
        return sha

    def branch_contains_base(self, repo, branch, base):
        from urllib.parse import quote

        ref = quote("heads/" + branch, safe="/")
        refs = json.loads(self.call(repo, "api", f"repos/{repo}/git/matching-refs/{ref}"))
        if not any(entry.get("ref") == "refs/heads/" + branch for entry in refs):
            return None
        head = quote(branch, safe="")
        compared = json.loads(self.call(repo, "api", f"repos/{repo}/compare/{base}...{head}"))
        status = compared.get("status")
        if status not in ("ahead", "identical", "behind", "diverged"):
            raise GitHubReadError("GitHub branch comparison unavailable")
        return status in ("ahead", "identical")

    def close_superseded(self, repo, branch):
        pulls = json.loads(self.call(repo, "pr", "list", "--head", branch,
                                     "--state", "open", "--json", "number"))
        for pull in pulls:
            number = str(pull["number"])
            self.call(repo, "pr", "close", number, "--comment",
                      "Superseded: this slice restarted from the current main on a new branch.")

    def snapshot(self, repo, sha):
        """Read files of one commit through the API; the runner keeps no checkout."""
        import base64

        from .docs_verify import Snapshot

        tree = json.loads(
            self.call(repo, "api", f"repos/{repo}/git/trees/{sha}?recursive=1")
        )
        if tree.get("truncated"):
            raise GitHubReadError("Merged commit tree listing truncated")
        blobs = {e["path"]: e["sha"] for e in tree["tree"] if e.get("type") == "blob"}

        def fetch(path):
            if path not in blobs:
                return None
            value = json.loads(
                self.call(repo, "api", f"repos/{repo}/git/blobs/{blobs[path]}")
            )
            try:
                return base64.b64decode(value["content"]).decode("utf-8")
            except UnicodeError:
                return None

        snapshot = Snapshot(sha, fetch)
        snapshot.paths = tuple(e["path"] for e in tree["tree"])
        snapshot.modes = {e["path"]: e.get("mode") for e in tree["tree"]}
        return snapshot

    def compare_files(self, repo, base, tip):
        compared = json.loads(self.call(repo, "api", f"repos/{repo}/compare/{base}...{tip}"))
        return compared.get("files", [])

    def eval_diff(self, repo, base, tip):
        return self.call(repo, "api", f"repos/{repo}/compare/{base}...{tip}",
                         "-H", "Accept: application/vnd.github.diff", raw=True)

    def delete_eval_branch(self, repo, branch):
        from urllib.parse import quote

        if not re.fullmatch(r"eval/[0-9]+/[0-9]+", branch):
            raise state.StateError("Refusing non-attempt branch deletion")
        ref = quote("heads/" + branch, safe="/")
        # A lost DELETE response is recovered without treating absence as an
        # error. This App read and delete only address this attempt's exact ref.
        refs = json.loads(self.call(repo, "api", f"repos/{repo}/git/matching-refs/{ref}"))
        if any(entry.get("ref") == "refs/heads/" + branch for entry in refs):
            self.call(repo, "api", "--method", "DELETE", f"repos/{repo}/git/refs/{ref}")

    def changes(self, job, number):
        """Read paths and pinned policy with Factory's App, without a checkout."""
        import base64

        from . import classes

        repo = job["repository"]
        # A git tree listing distinguishes an absent policy from a failed read.
        root = json.loads(
            self.call(repo, "api", f"repos/{repo}/git/trees/{job['base']}?recursive=1")
        )
        if root.get("truncated"):
            raise GitHubReadError("Pinned policy tree listing truncated")
        policy = None
        blob = next(
            (
                entry
                for entry in root["tree"]
                if entry["path"] == ".github/change-classes"
            ),
            None,
        )
        if blob:
            value = json.loads(
                self.call(repo, "api", f"repos/{repo}/git/blobs/{blob['sha']}")
            )
            policy = base64.b64decode(value["content"], validate=False).decode("utf-8")
        paths, deleted = [], []
        page = 1
        while True:
            entries = json.loads(
                self.call(
                    repo,
                    "api",
                    f"repos/{repo}/pulls/{number}/files?per_page=100&page={page}",
                )
            )
            for entry in entries:
                paths.append(entry["filename"])
                if entry["status"] == "removed":
                    deleted.append(entry["filename"])
                if entry.get("previous_filename"):
                    paths.append(entry["previous_filename"])
                    deleted.append(entry["previous_filename"])
            if len(entries) < 100:
                break
            page += 1
            if page > 30:
                raise GitHubReadError("PR path listing exceeds GitHub limit")
        level, guards = classes.classify(paths, policy, deleted=deleted)
        job["break_files"] = sorted({p for p in paths if BREAKS_FILE.fullmatch(p)})
        installed = os.environ.get("CPLANE_REVISION")
        if installed and repo == "TelesforoAleix/factory":
            compared = json.loads(
                self.call(
                    repo, "api", f"repos/{repo}/compare/{installed}...{job['tip']}"
                )
            )
            entries = compared.get("files", [])
            # GitHub's compare endpoint returns at most 300 files. Fail closed
            # rather than silently omit an uninstalled guard path.
            if len(entries) >= 300:
                raise GitHubReadError(
                    "Installed revision comparison exceeds GitHub limit"
                )
            drift = [entry["filename"] for entry in entries]
            drift.extend(
                entry["previous_filename"]
                for entry in entries
                if entry.get("previous_filename")
            )
            _, installed_guards = classes.classify(drift, policy)
            guards = sorted(set(guards) | set(installed_guards))
            if guards:
                level = 4
        return level, guards

    def merge_base(self, repo, number, tip):
        """The commit a PR's changes start from: its base branch and head's merge base."""
        pull = json.loads(self.call(repo, "api", f"repos/{repo}/pulls/{number}"))
        if pull["head"]["sha"] != tip:
            raise GitHubReadError("PR head differs from the expected tip")
        compared = json.loads(
            self.call(repo, "api", f"repos/{repo}/compare/{pull['base']['sha']}...{tip}")
        )
        sha = compared["merge_base_commit"]["sha"]
        if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{40}", sha):
            raise GitHubReadError("PR merge base unavailable")
        return sha

    successful_reads = 0

    def repository(self, path):
        raise state.StateError("host origin read refused in fenced mode")

    def call(self, repo, *args, raw=False):
        options = {"env": fence.github_environment([repo]), "cwd": "/"}
        command = (
            ["gh", *args] if args and args[0] == "api" else ["gh", *args, "-R", repo]
        )
        update = (
            args[:3] == ("api", "-X", "PUT")
            and len(args) > 3
            and re.fullmatch(r"repos/[^/]+/[^/]+/pulls/\d+/update-branch", args[3])
        )
        read = args[:2] in (("pr", "view"), ("pr", "list")) or (
            args[:1] == ("api",) and not update
            and not any(option in args for option in ("--method", "-X", "--input", "-f", "-F"))
        )
        attempts = 3 if read else 1
        for attempt in range(attempts):
            fence.record_github_call()
            try:
                result = subprocess.run(
                    command, text=True, capture_output=True, timeout=GH_TIMEOUT, **options
                )
            except subprocess.TimeoutExpired:
                if not read or attempt + 1 == attempts:
                    raise (GitHubReadError if read else faults.GitHubWriteError)("gh operation timed out") from None
                time.sleep(5)
                continue
            if not result.returncode:
                if read:
                    self.successful_reads += 1
                return result.stdout if raw else result.stdout.strip()
            if attempt + 1 < attempts:
                time.sleep(5)
        if (
            update
            and re.search(r"\b422\b", result.stderr)
            and re.search(r"conflict", result.stderr, re.IGNORECASE)
        ):
            raise BranchConflict("PR conflicts with main; needs a new slice from main")
        if read:
            raise GitHubReadError("gh operation failed")
        raise faults.GitHubWriteError("gh operation failed")

    def open(self, repo, request):
        # Recover an already-created PR if a previous pass stopped before saving its number.
        existing = json.loads(
            self.call(
                repo,
                "pr",
                "list",
                "--head",
                request["branch"],
                "--state",
                "open",
                "--json",
                "number",
            )
        )
        if existing:
            number = existing[0]["number"]
            try:
                self.call(
                    repo,
                    "pr",
                    "edit",
                    str(number),
                    "--title",
                    request["title"],
                    "--body",
                    request["body"],
                )
            except (GitHubReadError, faults.GitHubWriteError, github_app.GitHubAppTransientError):
                raise
            except state.StateError as error:
                raise state.StateError("PR edit failed") from error
            return number
        url = self.call(
            repo,
            "pr",
            "create",
            "--head",
            request["branch"],
            "--title",
            request["title"],
            "--body",
            request["body"],
        )
        return int(url.rstrip("/").split("/")[-1])

    def find_pr(self, repo, branch):
        if not branch:
            return None
        prs = json.loads(
            self.call(
                repo,
                "pr",
                "list",
                "--head",
                branch,
                "--state",
                "all",
                "--json",
                "number,createdAt",
            )
        )
        if not prs:
            return None
        newest = max(prs, key=lambda pr: pr.get("createdAt", ""))
        return newest["number"]

    def rerun_failed(self, repo):
        for run_id in dict.fromkeys(job["workflow_run_id"] for job in self.failed_jobs):
            self.call(repo, "api", "-X", "POST",
                      f"repos/{repo}/actions/runs/{run_id}/rerun-failed-jobs")

    def failed_job_logs(self, repo):
        logs = []
        for job in self.failed_jobs:
            try:
                output = self.call(repo, "api", f"repos/{repo}/actions/jobs/{job['id']}/logs", raw=True)
            except (GitHubReadError, github_app.GitHubAppTransientError):
                continue
            logs.append(job["name"] + ":\n" + "\n".join(output.splitlines()[-80:]))
        return "\n\n".join(logs)

    def checks(self, repo, number, expected=None):
        if expected:
            info = json.loads(
                self.call(
                    repo,
                    "pr",
                    "view",
                    str(number),
                    "--json",
                    "headRefOid,state,title,body,isDraft,mergeStateStatus,mergeable",
                )
            )
            self.check_info = info
            if info["headRefOid"] != expected:
                raise state.StateError("PR head differs from platform branch tip")
            if info.get("state") == "MERGED":
                # Let the runner record the final merge without polling old CI.
                return "merged", ""
            info = json.loads(
                self.call(
                    repo,
                    "api",
                    f"repos/{repo}/actions/runs?head_sha={expected}&per_page=100",
                )
            )
            runs = info["workflow_runs"]
            jobs = []
            for run in runs:
                info = json.loads(
                    self.call(
                        repo,
                        "api",
                        f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100",
                    )
                )
                jobs.extend(dict(job, workflow_run_id=run["id"]) for job in info["jobs"])
            passed = {
                job["name"]
                for job in jobs
                if job["status"] == "completed" and job["conclusion"] == "success"
            }
            pending = (
                not runs
                or not passed
                or any(run["status"] != "completed" for run in runs)
            )
            failed = []
            for job in jobs:
                if job["status"] != "completed":
                    pending = True
                    continue
                conclusion = job["conclusion"]
                if conclusion == "cancelled" and job["name"] in passed:
                    continue
                if conclusion in (
                    "failure",
                    "cancelled",
                    "timed_out",
                    "action_required",
                    "startup_failure",
                ):
                    failed.append(job)
                    continue
                if conclusion not in ("success", "neutral", "skipped"):
                    pending = True
            self.failed_jobs = failed
            if failed:
                return "red", ", ".join(dict.fromkeys(job["name"] for job in failed))
            return ("pending" if pending else "green"), ""
        info = json.loads(
            self.call(
                repo,
                "pr",
                "view",
                str(number),
                "--json",
                "statusCheckRollup,headRefOid",
            )
        )
        self.check_sha = info.get("headRefOid")
        pending = False
        rollup = info["statusCheckRollup"]
        # A stalled hosted runner is cancelled on one of two runs; the other run may pass.
        passed = {
            c.get("name")
            for c in rollup
            if c.get("name") and (c.get("conclusion") or c.get("state")) == "SUCCESS"
        }
        for check in rollup:
            conclusion = check.get("conclusion") or check.get("state")
            if conclusion == "CANCELLED" and check.get("name") in passed:
                continue
            if conclusion in (
                "FAILURE",
                "ERROR",
                "CANCELLED",
                "TIMED_OUT",
                "ACTION_REQUIRED",
                "STARTUP_FAILURE",
            ):
                return "red", check.get("name") or check.get("context", "check")
            if conclusion not in ("SUCCESS", "NEUTRAL", "SKIPPED"):
                pending = True
        return ("pending" if pending else "green"), ""

    def is_open(self, repo, number):
        info = json.loads(self.call(repo, "pr", "view", str(number), "--json", "state"))
        return info["state"] == "OPEN"

    def owner_approval(self, repo, number, tip):
        pages = json.loads(
            self.call(
                repo,
                "api",
                f"repos/{repo}/pulls/{number}/reviews?per_page=100",
                "--paginate",
                "--slurp",
            )
        )
        reviews = [
            review
            for page in pages
            for review in page
            if review.get("user", {}).get("login") == OWNER_LOGIN
            and review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")
        ]
        newest = max(reviews, key=lambda review: review["id"], default=None)
        if newest and newest["state"] == "APPROVED" and newest.get("commit_id") == tip:
            return newest["id"]
        return None

    def merge_info(self, repo, number, expected=None):
        info = json.loads(
            self.call(
                repo,
                "pr",
                "view",
                str(number),
                "--json",
                "state,mergeCommit,title,body,isDraft,headRefOid,mergeStateStatus,mergeable",
            )
        )
        check_merge_info(info, expected)
        return info

    def update_branch(self, repo, number, expected):
        self.call(
            repo,
            "api",
            "-X",
            "PUT",
            f"repos/{repo}/pulls/{number}/update-branch",
            "-f",
            f"expected_head_sha={expected}",
        )
        deadline = time.monotonic() + 120
        while True:
            head = self.merge_info(repo, number)["headRefOid"]
            if head != expected:
                return head
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise state.StateError("gh operation failed")
            time.sleep(min(5, remaining))

    def merge(self, repo, number, expected=None):
        info = self.merge_info(repo, number, expected)
        if info["state"] != "MERGED":
            self.call(
                repo,
                "pr",
                "merge",
                str(number),
                "--squash",
                *(["--match-head-commit", expected] if expected else []),
            )
            info = json.loads(
                self.call(
                    repo, "pr", "view", str(number), "--json", "state,mergeCommit"
                )
            )
        return info["mergeCommit"]["oid"]


class Runner:
    def log(self, item, kind, notice=False, *, actor="runner", **data):
        data = events.bounded_data(kind, data, LOG_LIMIT)
        event = events.record(item, kind, actor, self.at, **data)["event"]
        if notice:
            self.notices.append(
                {
                    "at": self.at,
                    "id": item["id"],
                    "event": event.split(":")[0],
                    "text": event,
                }
            )

    def defer(self, item, kind, **data):
        data = events.bounded_data(kind, data, LOG_LIMIT)
        if (not item['log'] or item['log'][-1]['kind'] != kind
                or item['log'][-1]['data'] != data):
            self.log(item, kind, **data)

    def attention(self, item, kind, body):
        run_records.owner_wait(self, item, close=True)
        body = cut(body, ATTENTION_LIMIT)
        attention_ops.open(item, "runner", self.at, kind, body)
        if kind == "escalation":
            set_state(item, "escalated")
        run_records.owner_wait(self, item)
        first_line = body.partition("\n")[0]
        self.log(item, "attention", True, attention_kind=kind, first_line=first_line)

    def pack_failure(self, item, error):
        self.attention(item, "escalation", str(error))
        self.log(item, "skill-pack-failure")

    def github_failure(self, item, error, stage):
        job = self.jobs.get(item["id"])
        if job is None:
            folder = self.runs / (hashlib.sha256(item["id"].encode()).hexdigest()[:24] + "-attempt-0")
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            job = {"id": item["id"], "run": str(folder), "started_ns": time.time_ns(),
                   "requests": {}, "phase": "preflight", "preflight": True}
            self.jobs[item["id"]] = job
        job.setdefault("github_write_failure_since", self.at)
        job["github_write_failure_stage"] = stage
        self.save_job(job)
        if self.instant - datetime.fromisoformat(job["github_write_failure_since"]) >= timedelta(hours=1):
            if not job.get("github_write_failure_expired"):
                job["github_write_failure_expired"] = True
                self.save_job(job)
                self.log(item, "github-wait-expired", error=str(error))
                self.attention(item, "escalation", "GitHub unavailable for an hour: " + str(error))
        else:
            self.defer(item, "github-wait", error=str(error))
            self.defer(item, "deferred", reason="GitHub unavailable")

    def github_success(self, item, stage):
        job = self.jobs.get(item["id"])
        if job and job.get("github_write_failure_stage") == stage and job.pop("github_write_failure_since", None):
            job.pop("github_write_failure_stage", None)
            job.pop("github_write_failure_expired", None)
            self.save_job(job)

    def slice_failure(self, item, stage):
        if faults.classify(sys.exception()) == "github-unavailable":
            self.github_failure(item, sys.exception(), stage)
            return
        if isinstance(sys.exception(), fence.deny.Denied):
            self.attention(item, "escalation", str(sys.exception()))
            return
        lines = traceback.format_exc().strip().splitlines()
        summary = f"{stage} failed: {lines[-1] if lines else 'unknown error'}"
        body = summary + ("\n" + "\n".join(lines[-8:]) if lines else "")
        existing = item.get("attention")
        if (
            not existing
            or existing["kind"] != "escalation"
            or existing["body"] != cut(body, ATTENTION_LIMIT)
        ):
            try:
                self.attention(item, "escalation", body)
            except state.StateError as error:
                # The escalation attention stands; only the state stays where it was.
                print(f"cplane: {stage} failed for {item['id']}: {error}", file=sys.stderr)

    def github_repo(self, item):
        return item["repo"]

    def save_job(self, job):
        atomic_json(Path(job["run"]) / "job.json", job)

    def merge_ready(self, item, job, info=None):
        try:
            if info is None:
                info = self.github.merge_info(
                    self.github_repo(item), item["pr"], expected=job["tip"]
                )
            else:
                check_merge_info(info, job["tip"])
            if info.get("state") == "MERGED":
                self.merge(item, job, ready=True, merged=info)
                return False
            if (
                info.get("mergeStateStatus") == "BEHIND"
                and info.get("mergeable") == "MERGEABLE"
            ):
                job["tip"] = self.github.update_branch(
                    self.github_repo(item), item["pr"], job["tip"]
                )
                if job.get("github_approval_tip") != job["tip"] and job.pop(
                    "github_approval_tip", None
                ):
                    approval = item["attention"]
                    if approval and approval["kind"] == "merge":
                        approval["approved"] = False
                job["updated_head"] = True
                self.save_job(job)
                self.log(item, "checks", status="pending")
                return False
        except BranchConflict:
            self.conflict(item, job)
            return False
        except BlockedPR as error:
            self.attention(item, "escalation", str(error))
            return False
        return True

    def merge(self, item, job, *, ready=False, merged=None):
        if merged is None and not self.cli_review(item, job):
            return
        if merged is None and not self.review_gate(item, job):
            return
        if not ready and not self.merge_ready(item, job):
            return
        change_class, guards = self.github.changes(job, item["pr"])
        job["change_class"] = change_class
        self.save_job(job)
        run_records.class_record(self, job, change_class)
        refusal = merged is None and job.get("break_files") and self.breaks_refusal(item, job)
        if refusal:
            self.attention(item, "escalation", refusal)
            return
        approval = item["attention"]
        if (
            merged is None
            and (guards or item["stop_before_merge"])
            and not (approval and approval["kind"] == "merge" and approval["approved"])
        ):
            body = f"Approve PR #{item['pr']}"
            if guards:
                body += ": class 4 paths\n" + "\n".join(
                    json.dumps(path, ensure_ascii=False) for path in guards[:20]
                )
                if len(guards) > 20:
                    body += f"\n{len(guards) - 20} more class 4 paths"
            self.attention(item, "merge", body)
            return
        options = {"expected": job["tip"]}
        try:
            if merged is not None:
                sha = merged["mergeCommit"]["oid"]
                self.log(item, "merged-outside", True, pr=item["pr"])
            else:
                sha = self.github.merge(self.github_repo(item), item["pr"], **options)
        except BlockedPR as error:
            self.attention(item, "escalation", str(error))
            return
        run_records.owner_wait(self, item, job, close=True)
        job["phase"], job["sha"], job["pr"] = "merged", sha, item["pr"]
        self.save_job(job)
        self.log(item, "merged", True, sha=sha)
        attention_ops.close(item, "runner", self.at, "resolved")
        self.after_merge(item, job)
        if item.get("flow", "cli") == "tickets":
            self.tickets_handover(item, job)
        elif job["request"]["node_steps"] is not None:
            self.attention(item, "node-step", job["request"]["node_steps"])
            job["phase"] = "node-step"
            self.save_job(job)
        else:
            self.release_pending(item, job)

    def breaks_refusal(self, item, job):
        """Why the PR's contracts/<name>/breaks.json changes may not merge, or None.

        Each change must only append entries for this slice, and each entry needs
        an expand step that names the contract in contract_changes, or this
        contract's step with the drain check passing now. Fails closed.
        """
        from contracts import breaks

        paths = job.get("break_files") or []
        if not paths:
            return None
        repo = self.github_repo(item)
        lists = {}
        try:
            base = self.github.snapshot(repo, self.github.merge_base(repo, item["pr"], job["tip"]))
            head = self.github.snapshot(repo, job["tip"])
            for path in paths:
                if path not in head.paths:
                    return f"Contract break file {json.dumps(path)} removed or renamed; it is append-only"
                read = [(s.read(path) if path in s.paths else "[]\n") for s in (base, head)]
                if None in read:
                    raise GitHubReadError("file unreadable")
                lists[path] = [breaks.parse_text(text, path) for text in read]
        except Exception as error:  # noqa: BLE001 - any failed read fails closed.
            reason = str(error) if isinstance(error, breaks.ContractError) else type(error).__name__
            return f"Contract break files unreadable, not merging: {json.dumps(reason)}"
        names = {c["name"] for c in job["request"].get("contract_changes") or []}
        step = item.get("contract_step") or {}
        drained = None
        for path, (old, new) in lists.items():
            name = BREAKS_FILE.fullmatch(path).group(1)
            shown = json.dumps(path)
            if new[: len(old)] != old:
                return f"Contract break file {shown} changes existing entries; it is append-only"
            for entry in new[len(old):]:
                if entry["slice"] != item["id"]:
                    return f"Contract break file {shown} has a new entry for another slice"
                if name in names:
                    continue
                if step.get("contract") != name:
                    return (f"Contract break file {shown} changed, but this slice is neither an "
                            f"expand step naming {json.dumps(name)} in contract_changes "
                            "nor its contract step")
                if drained is None:
                    from .contract_drain import drain

                    drained = drain(item, self.eligibility_data())
                if not drained["passed"]:
                    return f"Contract step for {json.dumps(name)} has not drained: {drained['reason']}"
        return None

    def tickets_handover(self, item, job):
        final = {"request": job["request"], "review_verdict": job.get("review_verdict"),
                 "review_findings": job.get("review_findings")}
        item["final"] = {"kind": "handover", "body": cut(json.dumps(final, ensure_ascii=False), ATTENTION_LIMIT), "at": self.at}
        steps = job["request"].get("node_steps")
        if steps is not None:
            self.attention(item, "node-step", steps)
            job["phase"] = "node-step"
        else:
            self.finished(item, item["final"]["body"])
            job["phase"] = "handed-over"
        self.save_job(job)

    def deliver(self, item):
        job = self.jobs.get(item["id"])
        if job and job.get("preflight"):
            job = None
        if pack_attention(item):
            if item["attention"]["answer"] is None:
                return
            set_state(item, "issued" if job else "ready")
            attention_ops.close(item, "runner", self.at, "answered")
            if not job:
                self.start(item)
            return
        if item["state"] == "ready" and job and self.restartable(job, item):
            return
        run_records.owner_wait(self, item, job)
        if item["paused"]:
            return
        if job and job.get("sha") and not item["attention"]:
            self.release_pending(item, job)
        attention = item["attention"]
        if job and job["phase"] == "review-ready":
            if attention and attention["answer"] is not None:
                attention_ops.close(item, "runner", self.at, "answered")
                attention = None
            if not attention and not item["paused"]:
                self.launch(item, job["brief"], review=True)
            return
        if item["paused"]:
            return
        if job and job["phase"] in (
            "cut-ready",
            "submitting",
            "submit-failed",
            "tickets",
        ):
            return
        if attention and attention["answer"] is not None:
            if (job and job.get("sha") and item.get("flow", "cli") == "tickets"
                    and job["phase"] == "node-step" and attention["kind"] == "node-step"):
                self.finished(item, attention["answer"])
                job["phase"] = "handed-over"
                self.save_job(job)
            elif not item["session"] or not item["session"]["id"] or not job:
                self.defer(item, "deferred", reason="session unavailable")
            else:
                if (attention["kind"] in ("question", "escalation")
                        and item.get("flow", "cli") == "cli"
                        and (job.get("attention_run", job["active"]) == "slice"
                             or job.get("conflict_restart"))):
                    try:
                        prompt = self.read_brief(item)
                    except (OSError, UnicodeError, state.StateError):
                        self.attention(item, "question", "Cannot reread brief to answer; restore the brief source")
                        return
                    try:
                        allowed = self.slice_allowed_files(item, prompt)
                    except state.StateError as error:
                        self.attention(item, "escalation", str(error))
                        return
                    entry = job["requests"][job.get("attention_run", job["active"])]
                    reason = None
                    if not job.get("sha") and job.get("conflict_restart"):
                        reason = "PR conflicts with main"
                    elif allowed != job["requests"]["slice"]["request"]["work"]["allowed_files"]:
                        reason = "allowed files changed"
                    elif (not job.get("sha") and not (entry.get("record") or {}).get("resumable")
                          and not entry.get("message") and entry.get("last_message_id") != self.request_id(
                              item, job, "answer-" + hashlib.sha256(
                                  (attention["since"] + attention["answer"]).encode()
                              ).hexdigest()[:20])):
                        reason = "the old run cannot resume"
                    if reason:
                        self.launch(item, prompt, restart=True, answer=attention["answer"],
                                    restart_reason=reason)
                        return
                purpose = job.get("pr_review")
                if (attention["kind"] in ("question", "escalation") and purpose
                        and job.get("attention_run") != purpose):
                    entry = job["requests"][purpose]
                    record = entry.get("record") or {}
                    if not entry.get("cancelled") and (record.get("status") not in (
                            "done", "failed", "cancelled", "escalated") or (
                            record.get("status") == "escalated" and record.get("resumable"))):
                        entry["cancel_pending"] = True
                        self.cancel_entry(job, entry)
                        if entry.get("cancel_pending"):
                            self.defer(item, "deferred", reason="review cancellation pending")
                            return
                        for key in self.REVIEW_KEYS:
                            job.pop(key, None)
                        self.log(item, "review-cancelled", purpose=purpose)
                        self.save_job(job)
                self.launch(item, attention["answer"], resume=True)
                if job and job.get("sha") and not item["attention"]:
                    self.release_pending(item, job)
            return
        if (
            job
            and attention
            and attention["kind"] == "escalation"
            and attention.get("review")
            and attention["body"].startswith(REVIEW_ESCALATIONS)
        ):
            # The orchestrator's `cplane review <id> pass` stands for a pass on this tip.
            job["review_override"] = {**attention["review"], "tip": job["tip"]}
            self.save_job(job)
            run_records.owner_wait(self, item, close=True)
            set_state(item, "issued")
            attention_ops.close(item, "runner", self.at, "resolved")
            self.log(item, "review-pass-recorded", reviewer=attention["review"]["actor"])
            return
        if attention and attention["kind"] == "merge":
            if job and not (self.cli_review(item, job) and self.review_gate(item, job)):
                return
            if not job or not item["pr"]:
                self.defer(item, "deferred", reason="PR metadata unavailable")
                return
            if not self.merge_ready(item, job):
                return
            if not attention["approved"]:
                if item["stop_before_merge"] and "review" not in attention:
                    return
                review_id = self.github.owner_approval(
                    self.github_repo(item), item["pr"], job["tip"]
                )
                if review_id is None:
                    return
                attention["approved"] = True
                job["github_approval_tip"] = job["tip"]
                self.save_job(job)
                self.log(
                    item,
                    "merge-approved",
                    True,
                    actor="owner",
                    slice_id=item["id"], review_id=review_id, login=OWNER_LOGIN, tip=job["tip"],
                )
            options = {"expected": job["tip"]}
            status, failing = self.github.checks(
                self.github_repo(item), item["pr"], **options
            )
            if status == "merged":
                self.merge_ready(item, job)
                return
            run_records.ci_record(self, item, job, status, failing)
            self.log(item, "approval-checks", status=status)
            if faults.check_status(status) == "check-failed":
                self.check_failed(item, job, failing)
                return
            if status != "green":
                return
            self.merge(item, job)
        if job and job["phase"] == "merged":
            if item.get("flow", "cli") == "tickets":
                self.tickets_handover(item, job)
            elif item["session"]["id"]:
                self.launch(item, "merged as " + job["sha"], resume=True)

    def conflict(self, item, job):
        if item.get("flow", "cli") == "cli":
            job["conflict_restart"] = True
            self.save_job(job)
            body = (f"PR #{item['pr']} conflicts with main. Your answer restarts the slice "
                    "from the current main on a new branch.")
        else:
            body = "PR conflicts with main; needs a new slice from main"
        self.attention(item, "escalation", body)

    def check_failed(self, item, job, failing):
        tip = job["tip"]
        rerun_tips = job.setdefault("checks_rerun", [])
        if tip not in rerun_tips:
            self.github.rerun_failed(self.github_repo(item))
            rerun_tips.append(tip)
            self.save_job(job)
            self.log(item, "checks-rerun", tip=tip)
            return
        repairs = job.get("check_repairs", 0)
        entry = job["requests"][job["active"]]
        if repairs or (not (entry.get("record") or {}).get("resumable") and not entry.get("message")):
            reason = "A repair was already tried." if repairs else "The run could not be resumed."
            self.attention(item, "escalation", "failing check: " + failing + "\n" + reason)
            return
        logs = self.github.failed_job_logs(self.github_repo(item))
        message = (f"CI failed at commit {tip}: {failing}. Reproduce the failure, fix it on this branch, "
                   "commit, and end with the same handover JSON as before.")
        if logs:
            message += "\n\n" + logs
        job["check_repairs"] = repairs + 1
        self.save_job(job)
        self.log(item, "check-repair", repair=repairs + 1, failing=failing)
        self.send_message(item, job, cut(message, ATTENTION_LIMIT), f"check-repair-{repairs + 1}",
                          target=job["active"])

    def pr_checks(self, item, job):
        if job["phase"] != "pr" or item["paused"]:
            return
        if item["attention"] and item["attention"]["kind"] != "merge":
            return
        # Recover PR number if creation succeeded but saving state did not.
        if item["pr"] is None:
            item["pr"] = self.open_pr(self.github_repo(item), job["request"])
        if item["attention"]:
            self.merge_ready(item, job)
            return
        options = {"expected": job["tip"]}
        status, failing = self.github.checks(
            self.github_repo(item), item["pr"], **options
        )
        if status == "merged":
            self.merge_ready(item, job)
            return
        run_records.ci_record(self, item, job, status, failing)
        self.log(item, "checks", status=status)
        # The head read used for CI also carries live merge metadata. Reuse that
        # same observation instead of inserting another read before CI history.
        info = getattr(self.github, "check_info", None)
        if (
            status == "pending"
            and isinstance(info, dict)
            and info.get("mergeable") == "CONFLICTING"
        ):
            self.conflict(item, job)
            return
        if not self.merge_ready(item, job, info if isinstance(info, dict) else None):
            return
        if faults.check_status(status) == "check-failed":
            self.check_failed(item, job, failing)
        elif status == "green":
            self.merge(item, job, ready=True)

    def start(self, item):
        reason = self.room(item)
        if reason:
            self.defer(item, "deferred", reason=reason.removeprefix("deferred: "))
            return
        try:
            if self.launch(item, self.read_brief(item)):
                self.github_success(item, "start")
        except run_platform.Unavailable:
            self.defer(item, "deferred", reason="platform run API unavailable")
        except GitHubReadError:
            self.defer(item, "deferred", reason="GitHub read unavailable")
        except SkillPackError as error:
            self.pack_failure(item, error)
        except (faults.GitHubWriteError, github_app.GitHubAppTransientError) as error:
            self.github_failure(item, error, "start")
        except state.StateError as error:
            self.attention(item, "escalation", str(error))
        except Exception:
            self.slice_failure(item, "start")

    def read_brief(self, item):
        if item.get("brief_id"):
            return state.store(self.path).stored_brief(item["brief_id"])
        if item["brief"] is None:
            raise state.StateError("missing brief")
        brief = Path(item["brief"])
        if not brief.is_absolute():
            brief = self.path.parent / brief
        with brief.open(encoding="utf-8", newline="") as stream:
            prompt = stream.read()
        lines = prompt.splitlines(keepends=True)
        if lines and lines[0].rstrip("\r\n") == "---":
            closing = next(
                (
                    i
                    for i in range(1, len(lines))
                    if lines[i].rstrip("\r\n") == "---"
                ),
                None,
            )
            if closing is not None:
                prompt = "".join(lines[closing + 1 :])
        return prompt

    @staticmethod
    def slice_allowed_files(item, prompt):
        paths = (platform_paths(item["allowed_files"]) if item.get("allowed_files") is not None
                 else brief_allowed_files(prompt))
        if paths is None:
            return None
        return list(dict.fromkeys([*paths, "tests", "docs/claims.json", "DECISIONS.md"]))

    def __init__(
        self,
        path,
        *,
        run_client=None,
        github=None,
        git=None,
        clock=now,
        runs=None,
        orders=None,
        repos=None,
    ):
        self.path = Path(path).expanduser().resolve()
        self.orders = orders or Collector()
        self._client = run_client
        self.github, self.git, self.clock = github or GitHub(), git or Git(), clock
        base = (
            Path(runs or os.environ.get("CPLANE_RUNS", "/srv/factory/runs"))
            .expanduser()
            .resolve()
        )
        self.runs = base / hashlib.sha256(str(self.path).encode()).hexdigest()[:20]
        self.notices = []
        self.repos = (
            Path(repos or os.environ.get("CPLANE_REPOS", "~/Code"))
            .expanduser()
            .resolve()
        )

    @property
    def client(self):
        if self._client is None:
            self._client = run_platform.Client()
        return self._client

    def open_pr(self, repo, request):
        if self.github.is_public(repo):
            deny.Check().request(request)
        return self.github.open(repo, request)

    def execution(self, item):
        return self.execution_policy(item)['level']

    def execution_policy(self, item):
        policy = (
            state.store(self.path).slice_policy(item["id"])
            if state.postgres()
            else None
        )
        return policy or dict(
            vendor=None,
            level=next(
                (
                    entry['data']['level']
                    for entry in reversed(item["log"])
                    if entry['kind'] == 'level'
                ),
                "standard",
            )
        )

    def eligibility_data(self, *, resources_only=False):
        reservations = [job['item'] for job in self.jobs.values()
                        if job.get('eval_attempt') and job['phase'] != 'eval-ended']
        return {
            **self.data,
            "slices": self.data["slices"] + reservations,
            "_eligibility": {"jobs": self.jobs, "resources_only": resources_only,
                             "now": getattr(self, "instant", None), "state_path": self.path,
                             "usage_cache": getattr(self, "usage_cache", None)},
        }

    def room(self, item):
        result = eligibility(item, self.eligibility_data(resources_only=True))
        if result["status"] == "resource busy":
            return (
                "deferred: "
                + result["reason"]
                + " ("
                + ", ".join(result.get("ids", []))
                + ")"
            )
        return None

    @staticmethod
    def restartable(job, item=None):
        # A planner reset retires even a resumable escalation. The existing log
        # carries the intent across cancellation retries without changing v1 state.
        if item and item["state"] == "ready":
            for log in reversed(item["log"]):
                if log['kind'] == 'started':
                    break
                if log['kind'] == 'restart-requested':
                    target = log['data']['session']
                    if any(target in (entry.get("run_id"), entry["request"]["request_id"])
                           for entry in job["requests"].values()):
                        return True
                    break
        entry = job["requests"][job.get("attention_run", job["active"])]
        record = entry.get("record") or {}
        return record.get("status") in (
            "failed",
            "escalated",
            "cancelled",
            "done",
        ) and not record.get("resumable")

    def request_id(self, item, job, purpose):
        # Hash the attempt with the slice identity, keeping IDs <=64 characters.
        # Jobs predating attempts keep their original identity for message retries.
        identity = item["id"]
        if "attempt" in job:
            identity += ":" + str(job["attempt"])
        return (
            "factory-"
            + hashlib.sha256(identity.encode()).hexdigest()[:24]
            + "-"
            + purpose
        )

    def skill_pack(self, item, job, role, checkout):
        from . import handbook, skills

        card = {"slice": "executor", "cut": "project-orchestrator", "review": "reviewer"}[role]
        text, selected = handbook.pack(card)
        revision = text.splitlines()[0][9:]
        commit = self.github.default_tip(item["repo"]) if role == "review" else checkout
        snap = self.github.snapshot(item["repo"], commit)
        entries = {s["name"]: (skills.render(s["name"]), "handbook", revision) for s in selected}
        for path in sorted(snap.paths):
            if not path.startswith('.factory/skills/') or not path.endswith('.md') or '/' in path[len('.factory/skills/'):]:
                continue
            name = path[len('.factory/skills/'):-3]
            raw = snap.read(path)
            try:
                if (not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name) or len(name) > 64
                        or snap.modes.get(path) not in ('100644', '100755') or raw is None):
                    raise ValueError()
                first = raw.splitlines()[0]
                meta = json.loads(first[4:]) if first.startswith('--- ') else None
                if meta['name'] != name or not isinstance(meta['description'], str) or not meta['description'].strip():
                    raise ValueError()
            except (ValueError, KeyError, TypeError, IndexError):
                raise SkillPackError('Invalid project skill: ' + path) from None
            entries[name] = (skills.render(name, text=raw, description=meta['description']), 'project', commit)
        if len(entries) > 32:
            raise SkillPackError(f'Too many skills: {len(entries)}')
        checked = snap if checkout == commit else self.github.snapshot(item["repo"], checkout)
        for name in entries:
            prefix = '.agents/skills/' + name
            if any(path == prefix or path.startswith(prefix + '/') for path in checked.paths):
                raise SkillPackError('Skill name taken by the repository: ' + name)
        assets, records = [], []
        for name, (content, source, version) in entries.items():
            digest = hashlib.sha256(content.encode()).hexdigest()
            assets.append(dict(name=name, type='skill', version=version, sha256=digest, text=content))
            records.append(dict(name=name, sha256=digest, source=source, version=version))
        size = len(json.dumps(assets, ensure_ascii=True).encode())
        if size > 200000:
            raise SkillPackError(f'Skill pack too large: {size} bytes')
        return assets, dict(role=card, handbook=revision, skills=records)

    def new_request(
        self,
        item,
        job,
        purpose,
        role,
        goal,
        *,
        base=None,
        after=(),
        allowed_files=None,
        pinned_paths=(),
        check_command=None,
        persist=True,
        harness=None,
    ):
        if purpose not in job["requests"]:
            assets, pack_record = [], None
            if role in ("slice", "cut", "review"):
                assets, pack_record = self.skill_pack(item, job, role, base or job["base"])
            body = {
                "request_id": self.request_id(item, job, purpose),
                "attribution": {"slice": item["id"][:120]},
                "repository": item["repo"],
                "base_commit": base or job["base"],
                "branch": job["branch"],
                "mode": "read" if role == "review" else "write",
                "role": role,
                "level": job["level"],
                "work": {
                    "goal": goal,
                    "allowed_files": platform_paths(allowed_files),
                    "pinned_paths": platform_paths(pinned_paths),
                    "check_command": check_command,
                },
                "assets": assets,
                "after": list(after),
                "priority": 0,
            }
            context = [dict(kind='skill', name=a['name'], sha256=a['sha256']) for a in assets]
            if pack_record is not None:
                job["pack"] = pack_record
            if role == "review":
                body["work"]["history"] = "full"
            if role == "slice" and job.get("vendor"):
                body["harness"] = job["vendor"]
            elif role == "review" and harness:
                body["harness"] = harness
            job["requests"][purpose] = {
                "request": body,
                "run_id": None,
                "record": None,
                "turn": 0,
                "context": context,
            }
            if persist:
                self.save_job(job)
        return job["requests"][purpose]

    def send_request(self, job, entry):
        if entry["run_id"] is None:
            # Intent and exact body were saved by new_request, before this POST.
            entry["run_id"] = self.client.submit(entry["request"])
            self.save_job(job)
        return entry["run_id"]

    def session(self, item, job):
        entry = job["requests"][job["active"]]
        record = entry.get("record") or {}
        harness = (record.get("executor") or {}).get("harness", "codex")
        # v1's executor/session fields are legacy display metadata, never policy.
        item["session"] = {
            "tool": harness if harness in ("codex", "claude") else "codex",
            "id": entry["run_id"] or entry["request"]["request_id"],
            "folder": str(job["run"]),
        }

    def launch(self, item, prompt, resume=False, review=False, *, restart=False, answer=None, restart_reason=None):
        if item["paused"]:
            return False
        previous = self.jobs.get(item["id"])
        preflight = previous if previous and previous.get("preflight") else None
        if preflight:
            previous = None
        if resume:
            self.send_message(
                item,
                previous,
                prompt,
                "merged"
                if prompt.startswith("merged as ")
                else "answer-"
                + hashlib.sha256(
                    (item["attention"]["since"] + prompt).encode()
                ).hexdigest()[:20],
            )
            return True
        if review:
            self.launch_review(
                item, previous, record_only=item.get("flow", "cli") == "cli"
            )
            return True
        if item.get("flow", "cli") == "cli":
            try:
                self.slice_allowed_files(item, prompt)
            except state.StateError as error:
                self.attention(item, "escalation", str(error))
                return False
        if previous:
            if not restart and not self.restartable(previous, item):
                entry = previous["requests"][
                    previous.get("attention_run", previous["active"])
                ]
                if (entry.get("record") or {}).get("resumable"):
                    self.send_message(
                        item,
                        previous,
                        prompt,
                        "start-" + str(entry["turn"] + 1),
                    )
                else:
                    self.session(item, previous)
                    set_state(item, "issued")
                return True
            # Queued successors and resumable predecessors belong to the old
            # attempt. Release them before requesting work on the same branch.
            self.abandon(previous)
            if any(
                not entry.get("cancelled") for entry in previous["requests"].values()
            ):
                self.defer(item, "deferred", reason="previous attempt cancellation pending")
                return False
        if self.room(item):
            self.defer(item, "deferred", reason=self.room(item).removeprefix("deferred: "))
            return False
        branch = previous["branch"] if previous else "slice/" + item["id"].replace("/", "-")
        base = self.github.default_tip(item["repo"])
        if not re.fullmatch("[0-9a-f]{40}", base):
            raise state.StateError("Default branch tip unavailable")
        attempt = previous.get("attempt", 1) + 1 if previous else 1
        branch_exists = None
        if previous:
            branch_exists = self.github.branch_contains_base(item["repo"], branch, base)
            if branch_exists is False:
                try:
                    self.github.close_superseded(item["repo"], branch)
                except (GitHubReadError, faults.GitHubWriteError, github_app.GitHubAppTransientError):
                    raise
                except state.StateError:
                    self.defer(item, "deferred", reason="could not close superseded PR")
                    return False
                branch = "slice/" + item["id"].replace("/", "-") + "-attempt-" + str(attempt)
                self.log(item, "restart-branch", branch=branch)
        folder = self.runs / (
            hashlib.sha256(item["id"].encode()).hexdigest()[:24]
            + "-attempt-"
            + str(attempt)
        )
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        policy = self.execution_policy(item)
        job = {
            "id": item["id"],
            "attempt": attempt,
            "run": str(folder),
            "repository": item["repo"],
            "branch": branch,
            "base": base,
            "brief": prompt,
            "level": policy['level'],
            "vendor": policy.get('vendor'),
            "started_ns": max(
                time.time_ns(), previous["started_ns"] + 1 if previous else 0
            ),
            "requests": {},
            "active": "cut" if item.get("flow", "cli") == "tickets" else "slice",
            "phase": "running",
            "skills": cutter.skills_version(),
        }
        if preflight:
            for key in ("github_write_failure_since", "github_write_failure_stage", "github_write_failure_expired"):
                if key in preflight:
                    job[key] = preflight[key]
        if previous:
            job["platform_faults"] = previous.get("platform_faults", 0) + int(bool(restart_reason and restart_reason.startswith("platform fault: ")))
        if restart_reason and restart_reason.startswith("platform fault: "):
            job["platform_restart_reason"] = restart_reason.removeprefix("platform fault: ")
        if answer is not None:
            job["restart_answer"] = answer
            job["restart_question"] = item["attention"]["body"]
            job["restart_branch_exists"] = branch_exists is True
            job["answers"] = previous.get("answers", []) + [{
                "at": self.instant.isoformat(),
                "question": item["attention"]["body"],
                "answer": answer,
            }]
            self.log(item, "restart", reason=restart_reason or "allowed files changed")
        return self.launch_work(item, job)

    def launch_work(self, item, job):
        """Submit the initial slice or cut using a durable job ledger."""
        role = job["active"]
        goal = self.work_goal(job, role)
        try:
            entry = self.new_request(
                item, job, role, role, goal,
                allowed_files=(self.slice_allowed_files(item, job["brief"])
                               if role == "slice" else item.get("allowed_files")),
            )
        except SkillPackError as error:
            if not job.get("eval_attempt"):
                raise
            self.attention(item, "escalation", str(error))
            return False
        self.jobs[item["id"]] = job
        if job.get("platform_restart_reason"):
            self.log(item, "platform-restart", reason=job["platform_restart_reason"], attempt=job["attempt"])
        set_state(item, "issued")
        attention_ops.close(item, "runner", self.at, "resolved")
        item["pr"] = None
        item.pop("final", None)
        self.session(item, job)
        self.send_request(job, entry)
        self.session(item, job)
        self.log(item, "started", not bool(job.get("platform_restart_reason")))
        return True

    @staticmethod
    def work_goal(job, role):
        from .handbook import pack
        from .skills import instructions
        text, _ = pack("project-orchestrator" if role == "cut" else "executor")
        goal = job["brief"]
        if role == "slice":
            goal += ("\n\nAlso allowed in every slice: any file under tests/, docs/claims.json and DECISIONS.md. "
                     "Change a test only where this slice's behaviour requires it, and list each changed test file "
                     "with the reason in your handover.")
        goal += Runner.assignment(job, write=True)
        if role == "cut":
            goal = (
                "You cut this slice into tickets. The brief below is what the tickets must build; do not build it yourself.\n"
                + goal
                + '\nCommit the failing tests. End with kind "handover" and the fenced JSON plan.'
            )
        else:
            goal += (
                '\nFor this run, end with kind "handover" (superseding any brief final kind). Begin the body with a fenced JSON object '
                "with branch, title, body (PR description), node_steps (text or null) and contract_changes. "
                "Set contract_changes to null, or, when the PR changes the shape or meaning of a contract listed in "
                "docs/contracts.md, to a non-empty list of {\"name\": contract, \"version\": new version, "
                "\"users\": [\"owner/name\", ...]} with every user repository named. "
                "Factory opens the PR, checks CI, obtains required approval, and merges it. "
            )
            if not job.get("eval_attempt"):
                goal += "If blocked before committing, commit nothing and explain why in the PR body; Factory raises that as a question. "
            goal += 'A message "merged as <sha>" asks you for your final handover.'
        if "restart_answer" in job:
            if job.get("restart_branch_exists"):
                goal += "\n\nThe branch already holds commits from the previous attempt. Keep them and continue."
            goal += "\n\n## What stopped the previous attempt\n\n" + job["restart_question"]
            goal += "\n\n## Answer to your question\n\n" + job["restart_answer"]
        skill = "cut" if role == "cut" else "implement"
        return text + f"# Your skill: {skill}\n\n" + instructions(skill) + "\n" + goal

    @staticmethod
    def review_goal(job):
        from .handbook import pack
        from .skills import instructions
        text, _ = pack("reviewer")
        goal = ("You are the Reviewer of this slice. Change nothing.\n"
                "The brief and the answers below were written for the executor. Check the work against them; do not carry them out.\n\n"
                "# The executor's brief\n\n" + job["brief"])
        if job.get("answers"):
            goal += "\n\n# Answers the executor got during the slice\nThey replace the brief where they differ."
            for answer in job["answers"]:
                goal += f"\n\nQuestion: {answer['question']}\nAnswer: {answer['answer']}"
        goal += "\n\n# Your assignment" + Runner.assignment(job)
        goal += '\nFor this run, end with kind "handover" (superseding the skill final kind). Return the verdict JSON first; prose may follow.'
        goal += "\nYou are the Reviewer: return a verdict, not a handover of the executor's work."
        return text + "# Your skill: slice-review\n\n" + instructions("slice-review") + "\n" + goal

    @staticmethod
    def assignment(job, *, write=False):
        assignment = (
            f"\n\nRunner assignment: use branch {job['branch']}. "
            "This assigned branch overrides any branch named in the brief. "
            f"The pinned base commit is {job['base']}."
        )
        if write:
            assignment += (
                " Commit all of your work on this branch, in one or more commits with plain messages, before you end. "
                "Do not push and do not open a PR: the platform delivers your commits, and Factory opens the PR."
            )
        return assignment

    @staticmethod
    def ticket_assignment():
        return (
            "\n\nTicket assignment: Before you finish, review your diff against this ticket "
            "and its check, and correct anything that does not match. Do not commit or push; "
            "the platform runs the check, commits and pushes."
        )

    def send_message(self, item, job, text, purpose, target=None):
        if item["paused"]:
            return
        target = target or job.get("attention_run", job["active"])
        entry = job["requests"][target]
        message_id = self.request_id(item, job, purpose)
        if entry.get("last_message_id") == message_id:
            set_state(item, "issued")
            if (item["attention"] or {}).get("kind") not in POST_MERGE:
                attention_ops.close(item, "runner", self.at, "resolved")
            return
        if not (entry.get("record") or {}).get("resumable") and not entry.get(
            "message"
        ):
            self.defer(item, "deferred", reason="platform run is not resumable")
            return
        if not entry.get("message"):
            entry.pop("completion_final", None)
            entry["post_merge"] = bool(job.get("sha"))
            entry["turn"] += 1
            entry["message"] = {"message_id": message_id, "text": text}
            if purpose.startswith("answer-"):
                entry["message_answer"] = {
                    "at": self.instant.isoformat(),
                    "question": item["attention"]["body"],
                    "answer": text,
                }
            job["phase"] = "pr" if target == job.get("pr_review") else "running"
            if target == job.get("pr_review"):
                job["review_requested_at"] = self.instant.timestamp()
            self.save_job(job)
        self.retry_message(item, job, entry)

    def retry_message(self, item, job, entry):
        if item["paused"]:
            return
        result = self.client.message(entry["run_id"], entry["message"])
        entry["record"] = result
        entry["last_message_id"] = entry.pop("message")["message_id"]
        if "message_answer" in entry:
            job.setdefault("answers", []).append(entry.pop("message_answer"))
        self.save_job(job)
        attention_entry = job["requests"].get(job.get("attention_run"))
        if (
            entry is job["requests"][job["active"]] or entry is attention_entry
        ) and not entry.get("completion_final"):
            set_state(item, "issued")
            if (item["attention"] or {}).get("kind") not in POST_MERGE:  # a post-merge notice stays for the planner
                run_records.owner_wait(self, item, close=True)
                attention_ops.close(item, "runner", self.at, "answered")
            job.pop("attention_run", None)
            self.save_job(job)
            self.log(item, "resumed", True)

    def collect(self, item, job):
        # Poll all known runs, including queued successors and record-only reviews.
        for entry in job["requests"].values():
            restarting = item["state"] == "ready" and self.restartable(job, item)
            if entry["run_id"] is None:
                if item["paused"] or restarting:
                    continue
                self.send_request(job, entry)
            entry["record"] = self.client.get(entry["run_id"])
            # Observe a finished turn before retrying a saved message: a reset
            # must be able to retire an attempt whose continuation failed too.
            restarting = item["state"] == "ready" and self.restartable(job, item)
            if entry.get("message") and not restarting and not item["paused"]:
                self.retry_message(item, job, entry)
                entry["record"] = self.client.get(entry["run_id"])
            if (
                entry["record"].get("status") == "waiting"
                and entry["record"].get("status_reason") == "usage_limit"
            ):
                self.defer(
                    item,
                    "waiting", reason="usage_limit", until=entry["record"].get("resume_at"),
                )
            if state.postgres() and entry["record"].get("status") not in (
                "queued",
                "running",
            ):
                run_records.platform_record(state.store(self.path), item, job, entry)
        self.save_job(job)
        if item["state"] == "ready" and self.restartable(job, item):
            if not item["paused"]:
                self.abandon(job)
                attention_ops.close(item, "runner", self.at, "resolved")
                job["phase"] = "restart-ready"
                self.save_job(job)
            return
        self.apply_record(item, job)

    def apply_record(self, item, job):
        self.session(item, job)
        if item["state"] == "ready":
            set_state(item, "issued")
        if item["paused"]:
            return
        entry = job["requests"][job["active"]]
        record = entry.get("record") or {}
        status = record.get("status")
        if status == "waiting" and record.get("status_reason") == "usage_limit":
            self.defer(
                item, "waiting", reason="usage_limit", until=record.get("resume_at")
            )
            return
        if status in ("queued", "running"):
            return
        collected_kind = "attempt-collected-turn" if "attempt" in job else "collected-turn"
        collected_data = dict(active=job["active"], turn=entry["turn"])
        if "attempt" in job:
            collected_data["attempt"] = job["attempt"]
        if any(log['kind'] == collected_kind and log['data'] == collected_data for log in item['log']):
            return
        job["final"] = (
            entry.get("completion_final")
            if record.get("status") == "done" and entry.get("completion_final")
            else run_records.run_final(record)
        )
        job["phase"] = "ended"
        job["ended_at"] = self.instant.timestamp()
        self.save_job(job)
        final = job.get("final")
        if (
            isinstance(final, dict)
            and isinstance(final.get("body"), str)
            and isinstance(final.get("kind"), str)
        ):
            item["final"] = {
                **final,
                "body": cut(final["body"], ATTENTION_LIMIT),
                "at": self.at,
            }
        if (not job.get("eval_attempt") and not job.get("record_only")
                and faults.platform_reason(status, record.get("status_reason")) == "platform-fault"
                and not job.get("platform_faults")):
            reason = record["status_reason"]
            self.launch(item, job["brief"], restart=True, restart_reason="platform fault: " + reason)
            return
        if status in ("failed", "cancelled"):
            self.attention(
                item,
                "escalation",
                "Platform run " + status + ": " + str(record.get("status_reason")),
            )
        elif status in ("question", "escalated"):
            final = run_records.run_final(record) or {}
            self.attention(
                item,
                "question" if status == "question" else "escalation",
                final.get("body") or str(record.get("status_reason")),
            )
        else:
            self.apply_final(item, job)
        self.log(item, collected_kind, **collected_data)
        if (
            item["state"] == "in review"
            and (job.get("final") or {}).get("kind") == "handover"
            and state.postgres()
        ):
            state.store(self.path).chat_handover(item, job["final"]["body"])
        if job["phase"] == "ended":
            job["phase"] = "collected"
        self.save_job(job)

    def apply_final(self, item, job):
        entry = job["requests"][job["active"]]
        record = entry["record"]
        final = job.get("final")
        if not isinstance(final, dict) or not isinstance(final.get("body"), str):
            raise state.StateError("Platform run ended without a final message")
        item["final"] = {
            **final,
            "body": cut(final["body"], ATTENTION_LIMIT),
            "at": self.at,
        }
        if record.get("commits") and job["active"] != "slice":
            job["tip"] = record["commits"][-1]
        if not job.get("sha") and record["status"] == "waiting":
            needs_completion = False
            if job["active"] == "cut":
                cutter.parse_plan(final["body"])
                cutter.sections(job["brief"], item["id"])
                needs_completion = True
            elif job["active"].startswith("review-"):
                reviewer.validate(reviewer.parse(final["body"]))
                needs_completion = True
            elif job["active"] == "slice" and final["body"].lstrip().startswith("```"):
                self.pr_request(final["body"], job["branch"])
                needs_completion = True
            if needs_completion:
                self.complete_entry(item, job, entry)
                return
        if job.get("sha") and not entry.get("post_merge"):
            self.restore_merge(item, job)
            job["phase"] = (
                "node-step" if job["request"]["node_steps"] is not None else "merged"
            )
        elif entry.get("post_merge"):
            if final["kind"] == "handover":
                self.finished(item, final["body"])
            else:
                steps = final["body"].strip()
                if steps.startswith(("```", "{")):
                    request = (
                        reviewer.parse(steps)
                        if steps.startswith("```")
                        else json.loads(steps)
                    )
                    steps = request.get("node_steps")
                    if steps is not None and not isinstance(steps, str):
                        raise state.StateError("invalid post-merge node_steps")
                if steps:
                    job["phase"] = "node-step"
                    self.attention(item, "node-step", steps)
                else:
                    self.finished(item, final["body"])
        elif job["active"].startswith("review-"):
            self.apply_review(item, job, final["body"])
        elif "ticket-" in job["active"]:
            if (
                record["status"] == "waiting"
                and record.get("status_reason") == "client_step"
            ):
                self.attention(item, "node-step", final["body"])
            else:
                job["phase"] = "tickets"
        elif job["active"] == "cut":
            plan = cutter.parse_plan(final["body"])
            cutter.sections(job["brief"], item["id"])
            if not job.get("task_file"):
                job["tip"] = self.github.branch_tip(item["repo"], job["branch"])
                job["task_file"] = cutter.build_task_file(
                    item["id"],
                    item["repo"],
                    job["branch"],
                    job["tip"],
                    plan,
                    job["brief"],
                )
            job["phase"] = "cut-ready"
            self.save_job(job)
            self.submit_tickets(item, job)
        elif final["body"].lstrip().startswith("```"):
            if (
                job["active"] == "slice"
                and not job.get("eval_attempt")
                and record.get("commits") == []
            ):
                job["tip"] = job["base"]
            else:
                request = self.pr_request(final["body"], job["branch"])
                self.review_head(item, job, self.github.branch_tip(item["repo"], job["branch"]))
            if job["tip"] == job["base"]:
                self.attention(item, "question", final["body"])
                return
            job["request"], job["phase"] = request, "pr"
            self.save_job(job)
            self.present_pr(item, job)
            self.cli_review(item, job)
        elif final["kind"] == "handover":
            if job["active"] == "slice" and job.get("request") and item.get("pr"):
                info = self.github.merge_info(item["repo"], item["pr"])
                if faults.pr_state(info.get("state")) == "pr-merged":
                    self.merge(item, job, ready=True, merged=info)
                    self.log(item, "pr-merged-recorded", pr=item["pr"], sha=info["mergeCommit"]["oid"])
                    return
                if info.get("state") == "CLOSED":
                    self.attention(item, "escalation", f"PR #{item['pr']} was closed without a merge")
                    return
                if info.get("state") != "OPEN":
                    raise state.StateError("stored PR is not open")
                self.review_head(item, job, self.github.branch_tip(item["repo"], job["branch"]))
                job["phase"] = "pr"
                self.save_job(job)
                self.log(item, "handover-open-pr")
                self.cli_review(item, job)
            elif job["active"] == "slice" and not job.get("request") and record.get("commits"):
                self.attention(item, "question", final["body"])
            else:
                self.finished(item, final["body"])
        else:
            self.attention(item, "node-step", final["body"])

    def present_pr(self, item, job):
        """The boundary between delivered work and PR orchestration."""
        item["pr"] = self.open_pr(item["repo"], job["request"])
        self.log(item, "opened-pr", True, pr=item["pr"])

    @staticmethod
    def pr_request(body, branch):
        request = reviewer.parse(body)
        if (
            not isinstance(request, dict)
            or set(request) != {"branch", "title", "body", "node_steps", "contract_changes"}
            or any(
                not isinstance(request[k], str) or not request[k]
                for k in ("branch", "title", "body")
            )
            or request["node_steps"] is not None
            and not isinstance(request["node_steps"], str)
            or not Runner.contract_changes_valid(request["contract_changes"])
        ):
            raise state.StateError(
                "invalid PR request: expected branch, title, body, node_steps, contract_changes"
            )
        if request["branch"] != branch:
            raise state.StateError("PR branch differs from assigned branch")
        return request

    @staticmethod
    def contract_changes_valid(value):
        return value is None or (
            isinstance(value, list)
            and bool(value)
            and all(
                isinstance(c, dict)
                and set(c) == {"name", "version", "users"}
                and all(isinstance(c[k], str) and c[k] for k in ("name", "version"))
                and isinstance(c["users"], list)
                and bool(c["users"])
                and all(isinstance(u, str) and u for u in c["users"])
                for c in value
            )
        )

    def after_merge(self, item, job):
        """Work out the notices owed after a merge; none of it blocks the merge or install."""
        if "pending_attention" in job:
            return
        job["contract_scan_pending"] = True
        pending = []
        changes = job["request"].get("contract_changes")  # old job files: absent is null
        if changes:
            lines = []
            own_repo = (item.get("repo") or "").casefold()
            for change in changes:
                users = [user for user in change["users"] if user.casefold() != own_repo]
                if users:
                    lines.append(f"- {change['name']} {change['version']}: used by {', '.join(users)}")
            if lines:
                pending.append((
                    "contract-change",
                    "The merge changed shared contracts:\n" + "\n".join(lines)
                    + "\nEach user repository needs an adapting slice in the same Feature.",
                ))
        graph = self.graph_check(item, job)
        if graph:
            pending.append(("docs-graph", graph))
        job["pending_attention"] = pending
        self.save_job(job)

    def graph_check(self, item, job):
        from . import docs_verify

        try:
            snapshot = self.github.snapshot(self.github_repo(item), job["sha"])
            if not isinstance(snapshot.read(docs_verify.CLAIMS_PATH), str):
                return None
            record, code, text = docs_verify.graph_check(snapshot)
        except Exception as error:  # noqa: BLE001
            self.log(item, "docs-graph-error", error=type(error).__name__)
            return f"docs graph check could not run at {job['sha']}: {type(error).__name__}"
        self.log(item, "docs-graph", result="pass" if code == 0 else "fail", sha=job["sha"])
        return None if code == 0 else text

    def release_pending(self, item, job):
        if job and job.get("pending_attention") and not item["attention"]:
            kind, body = job["pending_attention"].pop(0)
            self.save_job(job)
            self.attention(item, kind, body)

    def complete_entry(self, item, job, entry):
        if entry.get("completion_final"):
            raise state.StateError(
                "Platform run did not finish after result acknowledgment"
            )
        entry["completion_final"] = run_records.run_final(entry["record"])
        entry["turn"] += 1
        purpose = (
            "complete-"
            + next(key for key, value in job["requests"].items() if value is entry)
            + "-"
            + str(entry["turn"])
        )
        entry["message"] = {
            "message_id": self.request_id(item, job, purpose),
            "text": (
                'Factory recorded your result. End with kind "handover" now, without changing files. '
                "No further work is requested in this turn."
            ),
        }
        if entry is job["requests"][job["active"]]:
            job["phase"] = "running"
        self.save_job(job)
        self.retry_message(item, job, entry)

    def restore_merge(self, item, job):
        item["pr"] = job.get("pr", item["pr"])
        if not any(e['kind'] == 'merged' and e['data'] == dict(sha=job['sha']) for e in item["log"]):
            self.log(item, "merged", True, sha=job["sha"])
            attention_ops.close(item, "runner", self.at, "resolved")
            self.after_merge(item, job)
            if job["request"]["node_steps"] is not None:
                self.attention(item, "node-step", job["request"]["node_steps"])
            else:
                self.release_pending(item, job)
            job["phase"] = (
                "node-step" if job["request"]["node_steps"] is not None else "merged"
            )

    def finished(self, item, body):
        kept = item["attention"] if (item["attention"] or {}).get("kind") in POST_MERGE else None
        set_state(item, "in review")
        if not kept:
            attention_ops.close(item, "runner", self.at, "resolved")
        self.log(item, "finished", True)
        self.release_pending(item, self.jobs.get(item["id"]))

    def launch_review(self, item, job, *, record_only=False):
        if item["paused"]:
            return
        number = (
            (job.get("review_number", 0) + 1)
            if record_only
            else (2 if job.get("repair") else 1)
        )
        purpose = "review-" + str(number)
        goal = self.review_goal(job)
        previous = job["requests"][job["active"]]["request"]["request_id"]
        after = [job["ticket_purposes"][-1]] if job.get("ticket_purposes") else [previous]
        draft = {**job, "requests": dict(job["requests"])}
        slice_record = (job["requests"].get("slice") or {}).get("record") or {}
        builder = (slice_record.get("executor") or {}).get("harness")
        harness = {"codex": "claude", "claude": "codex"}.get(builder)
        entry = self.new_request(item, draft, purpose, "review", goal,
                                 base=job["tip"], after=after, persist=False, harness=harness)
        job.update(draft)
        job["review_number"] = number
        job["review_tip"] = job["tip"]
        if record_only:
            job["pr_review"] = purpose
        else:
            job["active"], job["phase"] = purpose, "running"
        self.save_job(job)
        self.send_request(job, entry)

    REVIEW_KEYS = ("pr_review", "review_verdict", "review_findings", "review_test_files",
                   "review_requested_at", "review_ended_at")
    TEST_FILE = re.compile(r"(test_.*\.py|.*_test\.py|.*\.test\.(js|jsx|ts|tsx))")

    def tests_only_move(self, item, reviewed, tip):
        """True only when every file changed between the two tips is a test file."""
        try:
            files = self.github.compare_files(item["repo"], reviewed, tip)
            if not isinstance(files, list) or not files or len(files) >= 300:
                return False
            for entry in files:
                name = entry["filename"]
                if entry.get("status") == "renamed" or entry.get("previous_filename"):
                    return False
                if not (name.startswith("tests/") or self.TEST_FILE.fullmatch(name.rsplit("/", 1)[-1])):
                    return False
            return True
        except Exception:
            return False

    def review_head(self, item, job, tip):
        """Retire a PR review when slice work moves, retaining its original run."""
        purpose = job.get("pr_review")
        if tip != job.get("tip") and isinstance(purpose, str):
            entry = job["requests"][purpose]
            # Use the existing log and request ledger for supersession history;
            # the review's request base remains the commit it actually reviewed.
            reviewed = job.get("review_tip", entry["request"]["base_commit"])
            if job.get("review_verdict") == "pass" and self.tests_only_move(item, reviewed, tip):
                if not any(log['kind'] == 'review-kept' and log['data'] == dict(purpose=purpose, tip=tip) for log in item["log"]):
                    self.log(item, "review-kept", purpose=purpose, tip=tip)
                job["review_tip"] = tip
                job["tip"] = tip
                return
            if not any(log['kind'] == 'review-superseded' and log['data'] == dict(purpose=purpose, reviewed=reviewed, tip=tip) for log in item["log"]):
                self.log(item, "review-superseded", purpose=purpose, reviewed=reviewed, tip=tip)
            entry["cancel_pending"] = True
            self.cancel_entry(job, entry)
            self.clear_review_attention(item, job)
            for key in self.REVIEW_KEYS:
                job.pop(key, None)
        if tip != job.get("tip"):
            job.pop("review_override", None)
        job["tip"] = tip

    def clear_review_attention(self, item, job):
        if job.get("attention_run") == job.get("pr_review") and "attention_run" in job:
            run_records.owner_wait(self, item, close=True)
            attention_ops.close(item, "runner", self.at, "resolved")
            if item["state"] == "escalated":
                set_state(item, "issued")
            job.pop("attention_run", None)

    def cli_review(self, item, job):
        if item["paused"]:
            return False
        # Legacy blocking ticket reviews may finish through their saved path.
        # A completed legacy review is not converted into another review on load.
        if (
            item.get("flow", "cli") == "tickets"
            and not job.get("pr_review")
            and (job.get("review_verdict") or job["active"].startswith("review-"))
        ):
            return True
        self.review_head(item, job, self.github.branch_tip(item["repo"], job["branch"]))
        if job.get("review_verdict"):
            return True
        requested = job.setdefault("review_requested_at", self.instant.timestamp())
        timeout = max(1, int(os.environ.get("CPLANE_REVIEW_TIMEOUT_SECONDS", REVIEW_TIMEOUT_SECONDS)))
        if "pr_review" not in job:
            self.launch_review(item, job, record_only=True)
            return False
        entry = job["requests"][job["pr_review"]]
        record = entry.get("record") or {}
        answer = None
        answer_body = None
        status = record.get("status")
        expired = self.instant.timestamp() - requested >= timeout
        if status == "waiting" and record.get("status_reason") == "usage_limit":
            try:
                updated = datetime.fromisoformat(record.get("updated_at") or "")
                recent = self.instant - updated <= timedelta(seconds=timeout)
            except (ValueError, TypeError):
                recent = False
            if not expired or recent:
                job["review_requested_at"] = self.instant.timestamp()
                self.save_job(job)
                return False
        if status in ("question", "escalated") and not expired:
            marker = (entry["turn"], status, record.get("updated_at"))
            if entry.get("attention_marker") != list(marker):
                entry["attention_marker"] = list(marker)
                body = (run_records.run_final(record) or {}).get("body")
                job["attention_run"] = job["pr_review"]
                self.attention(
                    item,
                    "question" if status == "question" else "escalation",
                    body or str(record.get("status_reason")),
                )
                self.save_job(job)
            if status in ("question", "escalated") and record.get("resumable"):
                return False
        if record.get("status") in ("queued", "running") or not record:
            if not expired:
                return False
        try:
            final = run_records.run_final(record) or {}
            if record.get("status") in ("done", "waiting") and final.get(
                "kind"
            ) in ("handover", "waiting"):
                answer = reviewer.verdict(final["body"])
                answer_body = final["body"]
        except (ValueError, KeyError, state.StateError):
            answer = None
        if expired and not answer:
            entry["cancel_pending"] = True
            self.cancel_entry(job, entry)
        if (
            record.get("status") in ("question", "escalated")
            or record.get("status") == "waiting"
            and record.get("status_reason") == "client_step"
        ):
            entry["cancel_pending"] = True
            self.cancel_entry(job, entry)
        verdict = answer["verdict"] if answer else "missing"
        findings = (
            {k: answer[k] for k in ("title", "body")}
            if answer and verdict == "pass"
            else answer["tickets"]
            if answer
            else None
        )
        self.clear_review_attention(item, job)
        job.update(
            review_verdict=verdict,
            review_findings=findings,
            review_ended_at=self.instant.timestamp(),
        )
        if verdict == "fix":
            job["review_test_files"] = answer["test_files"]
        self.save_job(job)
        self.log(item, "review", verdict=verdict)
        run_records.review_outcome(self, job, item=item)
        if answer and answer_body is not None:
            self.file_review_reports(item, job, answer_body)
        return True

    def file_review_reports(self, item, job, body):
        """File a review's Reports in the inbox once per review; never block the gate."""
        purpose = job["pr_review"]
        if purpose in job.get("reports_filed", []):
            return
        try:
            store = state.store(self.path)
            if hasattr(store, "inbox_add"):
                for report in reviewer.reports(body):
                    store.inbox_add(
                        f"Review of {item['id']} at {str(job['tip'])[:7]}: {report}",
                        source="review",
                        fields={"kind": "idea", "related": [item["id"]]},
                    )
            job.setdefault("reports_filed", []).append(purpose)
            self.save_job(job)
        except (state.StateError, psycopg.Error, OSError, ValueError) as error:
            self.log(item, "command", command=f"review reports: {type(error).__name__}")

    @staticmethod
    def review_seconds(job):
        ended, started = job.get("review_ended_at"), job.get("review_requested_at")
        return max(0, int(ended - started)) if ended is not None and started is not None else 0

    def review_gate(self, item, job):
        """Whole-slice merges go on only after a pass on the current tip.

        A fix is sent once to the slice's own run; a missing review is retried once
        per tip. Anything further escalates. Job counters survive a restart.
        """
        if item.get("flow", "cli") == "tickets":
            return True
        verdict = job.get("review_verdict")
        if verdict == "pass" or job.get("review_override"):
            return True
        if verdict == "missing":
            retries = job.get("review_retries") or {}
            count = retries.get("count", 0) if retries.get("tip") == job["tip"] else 0
            if count:
                seconds = self.review_seconds(job)
                timeout = max(1, int(os.environ.get("CPLANE_REVIEW_TIMEOUT_SECONDS", REVIEW_TIMEOUT_SECONDS)))
                ended = (
                    f"it ran out of time after {seconds // 60} minutes"
                    if seconds >= timeout
                    else f"it ended after {seconds} seconds without a verdict"
                )
                quick = seconds <= 60 and retries.get("first", 0) <= 60 and retries.get("tip") == job["tip"]
                self.attention(
                    item,
                    "escalation",
                    f"{REVIEW_MISSING_TWICE} on {job['tip']}: {ended}. "
                    f"`cplane review {item['id']} pass` merges after CI and any owner approval."
                    + (" Check the reviewer's login on the node." if quick and "first" in retries else ""),
                )
                return False
            job["review_retries"] = {"tip": job["tip"], "count": count + 1, "first": self.review_seconds(job)}
            for key in self.REVIEW_KEYS:
                job.pop(key, None)
            job["review_requested_at"] = self.instant.timestamp()
            self.save_job(job)
            self.log(item, "review-retried")
            self.launch_review(item, job, record_only=True)
            return False
        findings = self.review_fix_text(job)
        repairs = job.get("review_repairs", 0)
        if repairs:
            self.attention(item, "escalation", f"{REVIEW_FIX_AGAIN}.\n{findings}")
            return False
        entry = job["requests"][job.get("attention_run", job["active"])]
        if not (entry.get("record") or {}).get("resumable") and not entry.get("message"):
            self.attention(item, "escalation", f"{REVIEW_NOT_RESUMABLE}.\n{findings}")
            return False
        job["review_repairs"] = repairs + 1
        self.save_job(job)
        self.log(item, "review-repair", repair=repairs + 1)
        self.send_message(
            item,
            job,
            "The PR review asked for fixes on this branch. Make them, commit, "
            "and end with the same handover JSON as before.\n" + findings,
            f"repair-{repairs + 1}",
        )
        return False

    @staticmethod
    def review_fix_text(job):
        lines = []
        for ticket in job.get("review_findings") or []:
            lines.append(f"- {ticket['title']}: {ticket['change']}")
            if ticket.get("check"):
                lines.append(f"  Check: {ticket['check']}")
        if job.get("review_test_files"):
            lines.append("Test files: " + ", ".join(job["review_test_files"]))
        return "\n".join(lines)

    def apply_review(self, item, job, body):
        answer = reviewer.parse(body)
        run_records.review_record(self, job, answer)
        if answer["verdict"] == "pass":
            job["request"] = {
                "branch": job["branch"],
                "title": answer["title"],
                "body": answer["body"],
                "node_steps": None,
                "contract_changes": (job.get("request") or {}).get("contract_changes"),
            }
            job["phase"] = "pr"
            self.save_job(job)
            self.present_pr(item, job)
        elif job.get("repair"):
            self.attention(
                item,
                "escalation",
                "slice review still needs fixes after repair:\n" + json.dumps(answer),
            )
        else:
            job["repair"] = True
            job["task_file"] = cutter.build_task_file(
                item["id"] + "/repair",
                item["repo"],
                job["branch"],
                job["tip"],
                {**{k: answer[k] for k in ("tickets", "test_files")},
                 "node_steps": job.get("task_file", {}).get("node_steps")},
                job["brief"],
            )
            job["phase"] = "cut-ready"
            self.save_job(job)
            self.submit_tickets(item, job)

    def submit_tickets(self, item, job):
        if item["paused"]:
            return
        previous = job["requests"][job["active"]]["request"]["request_id"]
        purposes = []
        for task in job["task_file"]["tasks"]:
            platform_paths(task["allowed_files"])
            platform_paths(task["pinned_paths"])
        for task in job["task_file"]["tasks"]:
            purpose = (
                ("repair-" if job.get("repair") else "")
                + "ticket-"
                + str(task["position"])
            )
            entry = self.new_request(
                item,
                job,
                purpose,
                "ticket",
                task["goal"] + self.ticket_assignment(),
                base=job["task_file"]["base_commit"],
                after=[previous],
                allowed_files=task["allowed_files"],
                pinned_paths=task["pinned_paths"],
                check_command=task["check_command"],
            )
            self.send_request(job, entry)
            previous = entry["request"]["request_id"]
            purposes.append(previous)
        job["ticket_purposes"], job["phase"] = purposes, "tickets"
        self.save_job(job)
        self.log(item, "tickets-submitted", True, count=len(purposes))

    def follow_tickets(self, item, job, tickets=None):
        if item["paused"]:
            return
        entries = [
            entry
            for entry in job["requests"].values()
            if entry["request"]["request_id"] in job["ticket_purposes"]
        ]
        for entry in entries:
            record = entry.get("record") or {}
            status = record.get("status")
            if status in ("question", "escalated", "failed", "cancelled") or (
                status == "waiting" and record.get("status_reason") == "client_step"
            ):
                job["active"] = next(
                    k for k, v in job["requests"].items() if v is entry
                )
                job["phase"] = "running"
                self.save_job(job)
                self.apply_record(item, job)
                return
            if status == "waiting" and record.get("status_reason") == "usage_limit":
                self.defer(
                    item, "waiting", reason="usage_limit", until=record.get("resume_at")
                )
        if entries and all(
            (entry.get("record") or {}).get("status") == "done" for entry in entries
        ):
            job["tip"] = self.github.branch_tip(item["repo"], job["branch"])
            if job.get("repair"):
                job["phase"] = "review-ready"
                self.save_job(job)
                return
            job["request"] = {
                "branch": job["branch"], "title": item["title"],
                "body": "\n\n".join(
                    f"- {task['title']}\n  Check: {task['check_command']}"
                    for task in job["task_file"]["tasks"]
                ),
                "node_steps": job["task_file"].get("node_steps"),
                "contract_changes": None,
            }
            job["phase"] = "pr"
            self.save_job(job)
            self.present_pr(item, job)

    def cancel_entry(self, job, entry):
        if entry.get("cancelled"):
            return
        if entry["run_id"] is None:
            # Lookup avoids creating any new work for an abandoned slice.
            entry["run_id"] = self.client.find(entry["request"]["request_id"])
            if entry["run_id"] is None:
                entry["cancelled"] = True
                self.save_job(job)
                return
        record = self.client.get(entry["run_id"])
        if record.get("status") in (
            "failed",
            "escalated",
            "cancelled",
            "done",
        ) and not record.get("resumable"):
            entry["cancelled"] = True
        else:
            try:
                record = self.client.cancel(entry["run_id"])
                entry["cancelled"] = (
                    record.get("status") == "cancelled"
                    or not record.get("resumable")
                    and record.get("status") not in ("queued", "running")
                )
            except run_platform.NotResumable:
                entry["cancel_pending"] = True
        entry["record"] = record
        if entry.get("cancelled"):
            entry.pop("cancel_pending", None)
        self.save_job(job)

    def abandon(self, job):
        for entry in job["requests"].values():
            self.cancel_entry(job, entry)

    def run(self):
        self._run_pass()
        from . import contract_updates

        try:
            contract_updates.run(self)
        except Exception as error:  # noqa: BLE001
            print(f"cplane: contract updates failed: {type(error).__name__}", file=sys.stderr)
        from . import contract_drain

        contract_drain.findings(self)
        from . import install_check

        install_check.run(self)
        export_bot(self.path)

    def _run_pass(self):
        with state.locked(self.path):
            self.git.pull(self.path)
            orders_changed = self.orders.collect(self)
            pipeline_order = []
            self.instant = self.clock()
            self.at = self.instant.isoformat()
            self.usage_cache = {}
            if state.postgres():
                try:
                    pipeline_order = state.store(self.path).pipeline_step(self.at)
                except Exception:
                    print("pipeline step failed", file=sys.stderr)
            self.data = state.load(self.path)
            if state.postgres():
                state.store(self.path).route_chat_events()
                self.data = state.load(self.path)
            state_before = json.dumps(
                self.data, ensure_ascii=False, separators=(",", ":")
            )
            self.notices = []
            self.jobs = {}
            for path in sorted(self.runs.glob("*/job.json")):
                job = json.loads(path.read_text())
                if "requests" not in job or job.get("record_only"):
                    continue
                previous = self.jobs.get(job["id"])
                if previous is None or previous["started_ns"] < job["started_ns"]:
                    self.jobs[job["id"]] = job
            if state.postgres():
                from . import eval_execution

                self.evals = eval_execution.Context(self)
                self.evals.collect(state.store(self.path))
            read_failures, read_successes, login_failures, login_successes = (
                set(),
                set(),
                set(),
                set(),
            )
            for item in self.data["slices"]:
                job = self.jobs.get(item["id"])
                if not job or job.get("preflight"):
                    continue
                if item["state"] == "in review":
                    continue
                if pack_attention(item):
                    if item["attention"]["answer"] is None:
                        continue
                    try:
                        set_state(item, "issued")
                    except state.StateError:
                        self.slice_failure(item, "collect/deliver")
                        continue
                    attention_ops.close(item, "runner", self.at, "answered")
                if item["state"] in ("accepted", "dropped"):
                    try:
                        self.abandon(job)
                    except Exception as error:  # noqa: BLE001
                        print(
                            f"cplane: abandon failed {item['id']}: {type(error).__name__}",
                            file=sys.stderr,
                        )
                    continue
                read_start = (
                    self.github.successful_reads
                    if isinstance(self.github, GitHub)
                    else 0
                )
                login_start = fence.github_logins.get()
                fence.github_calls.set(0)
                faulted = False
                completed = False
                try:
                    if job.get("sha") and not (
                        item["state"] == "ready" and self.restartable(job, item)
                    ):
                        self.restore_merge(item, job)
                    self.collect(item, job)
                    if item["paused"] or (
                        item["state"] == "ready" and self.restartable(job, item)
                    ):
                        continue
                    if job["phase"] == "cut-ready":
                        self.submit_tickets(item, job)
                    if job["phase"] == "tickets":
                        self.follow_tickets(item, job)
                    attention = item.get("attention") or {}
                    resume_review = (attention.get("kind") in ("question", "escalation")
                                     and attention.get("answer") is not None
                                     and job.get("pr_review")
                                     and job.get("attention_run") != job["pr_review"])
                    if job["phase"] == "pr" and not resume_review:
                        self.cli_review(item, job)
                        self.pr_checks(item, job)
                    for purpose, entry in job["requests"].items():
                        if entry.get("cancel_pending") and not (resume_review and purpose == job["pr_review"]):
                            self.cancel_entry(job, entry)
                    completed = True
                except run_platform.Unavailable:
                    faulted = True
                    self.defer(item, "deferred", reason="platform run API unavailable")
                except SkillPackError as error:
                    faulted = True
                    self.pack_failure(item, error)
                except GitHubReadError:
                    faulted = True
                    read_failures.add(item["id"])
                except github_app.GitHubAppTransientError as error:
                    faulted = True
                    self.github_failure(item, error, "collect/deliver")
                except Exception:
                    faulted = True
                    self.slice_failure(item, "collect/deliver")
                finally:
                    if completed and not faulted:
                        self.github_success(item, "collect/deliver")
                    if fence.github_logins.get() > login_start:
                        login_successes.add(item["id"])
                    if (
                        isinstance(self.github, GitHub)
                        and self.github.successful_reads > read_start
                    ):
                        read_successes.add(item["id"])
            from . import installation

            installation.process(self)
            for item in self.data["slices"]:
                read_start = (
                    self.github.successful_reads
                    if isinstance(self.github, GitHub)
                    else 0
                )
                login_start = fence.github_logins.get()
                if (
                    item["state"] not in ("accepted", "dropped", "in review")
                    and item["id"] not in read_failures
                ):
                    fence.github_calls.set(0)
                    try:
                        attention = item.get("attention") or {}
                        blocked = item["paused"] or (attention and attention.get("answer") is None)
                        self.deliver(item)
                        if not blocked:
                            self.github_success(item, "delivery")
                    except run_platform.Unavailable:
                        self.defer(item, "deferred", reason="platform run API unavailable")
                    except github_app.GitHubAppTransientError as error:
                        self.github_failure(item, error, "delivery")
                    except SkillPackError as error:
                        self.pack_failure(item, error)
                    except GitHubReadError:
                        read_failures.add(item["id"])
                    except Exception:
                        self.slice_failure(item, "delivery")
                    finally:
                        if fence.github_logins.get() > login_start:
                            login_successes.add(item["id"])
                        if (
                            isinstance(self.github, GitHub)
                            and self.github.successful_reads > read_start
                        ):
                            read_successes.add(item["id"])
                job = self.jobs.get(item["id"])
                if job and item["id"] in read_failures:
                    job.setdefault("github_read_failure_since", self.at)
                    job["github_read_failure_kind"] = (
                        "login" if item["id"] in login_failures else "read"
                    )
                    job.pop("github_read_failures", None)
                    self.save_job(job)
                    self.log(item, "checks", status="pending")
                    if self.instant - datetime.fromisoformat(
                        job["github_read_failure_since"]
                    ) >= timedelta(seconds=1500):
                        self.attention(
                            item,
                            "escalation",
                            (
                                "GitHub App login"
                                if item["id"] in login_failures
                                else "GitHub reads"
                            )
                            + " failed continuously for 25 minutes",
                        )
                elif (
                    job
                    and (
                        item["id"] in read_successes
                        or (
                            item["id"] in login_successes
                            and job.get("github_read_failure_kind") == "login"
                        )
                    )
                    and (
                        job.get("github_read_failure_since")
                        or job.get("github_read_failures")
                    )
                ):
                    job.pop("github_read_failure_since", None)
                    job.pop("github_read_failure_kind", None)
                    job.pop("github_read_failures", None)
                    self.save_job(job)
            by_id = {s["id"]: s for s in self.data["slices"]}
            start_order = [by_id[key] for key in pipeline_order]
            start_order.extend(
                s for s in self.data["slices"] if s["id"] not in pipeline_order
            )
            if state.postgres():
                start_order = state.store(self.path).ordered_slices(start_order)
            for item in start_order:
                if (
                    item["state"] == "ready"
                    and not item["paused"]
                    and item["slot"]
                    and datetime.fromisoformat(item["slot"]) <= self.instant
                ):
                    result = eligibility(item, self.eligibility_data())
                    if result["status"] != "ready":
                        if result["status"] == "resource busy":
                            self.defer(
                                item,
                                "deferred",
                                reason="capacity unavailable" if result["reason"] == "provider away"
                                else self.room(item).removeprefix("deferred: "),
                            )
                        continue
                    self.start(item)
            if state.postgres():
                self.evals.start(state.store(self.path))
            previous_notices = state.store(self.path).notices()
            seen = {
                (notice.get("id"), notice.get("since"))
                for _, notice in previous_notices
                if notice.get("event") == "stuck"
            }
            current = {}
            for item in self.data["slices"]:
                records = [
                    entry.get("record") or {}
                    for entry in self.jobs.get(item["id"], {})
                    .get("requests", {})
                    .values()
                ]
                waiting = any(
                    record.get("status") == "waiting"
                    and record.get("status_reason") == "usage_limit"
                    for record in records
                )
                limits = [record for record in records
                          if record.get("status_reason") == "usage_limit" and record.get("resume_at")]
                newest = max(enumerate(limits), key=lambda pair: (pair[1].get("updated_at") or "", pair[0]),
                             default=(0, None))[1]
                resume_at = datetime.fromisoformat(newest["resume_at"]) if newest else None
                result = eligibility(item, self.eligibility_data()) if item["state"] == "ready" else None
                stalled = stuck_since(item, self.instant, resume_at=resume_at,
                                      eligibility_result=result, usage_wait=waiting)
                if stalled:
                    since, reason = stalled
                    key = (item["id"], since.isoformat())
                    current[item["id"]] = key
                    if key not in seen:
                        self.notices.append(
                            {
                                "at": self.at,
                                "id": item["id"],
                                "event": "stuck",
                                "text": stuck_text(item, since, self.instant, reason, result, self.data["slices"]),
                                "since": key[1],
                                "reason": reason,
                                "rule": 2,
                            }
                        )
            unresolved = {}
            for _, notice in previous_notices:
                period = (notice.get("id"), notice.get("since"))
                if notice.get("event") == "stuck" and notice.get("rule") == 2:
                    unresolved[period] = notice
                elif notice.get("event") == "unstuck":
                    unresolved.pop(period, None)
            for period in unresolved:
                if current.get(period[0], ())[:2] != period:
                    self.notices.append({"at": self.at, "id": period[0], "event": "unstuck",
                                         "text": f'"{next((item["title"] for item in self.data["slices"] if item["id"] == period[0]), period[0])}" is no longer stuck. Nothing to do.',
                                         "since": period[1], "rule": 2})
            if state.postgres() and hasattr(state.store(self.path), "silent_chat_notices"):
                self.notices.extend(state.store(self.path).silent_chat_notices(self.at))
            from . import digest

            local = self.instant.astimezone(digest.LOCAL)
            day = local.date()
            if (
                state.postgres()
                and hasattr(state.store(self.path), "run_record_list")
                and local >= digest.boundary(day)
                and not any(
                    n.get("event") == "digest" and n.get("date") == day.isoformat()
                    for _, n in previous_notices
                )
            ):
                end = digest.boundary(day)
                backend = state.store(self.path)
                records = backend.run_record_list() + [
                    r
                    for r in backend.run_record_export(
                        end.astimezone(UTC) - timedelta(hours=24)
                    )
                    if r["kind"] == "task"
                ]
                self.notices.append(
                    {
                        "at": self.at,
                        "id": "digest",
                        "event": "digest",
                        "date": day.isoformat(),
                        "text": digest.build(self.data, records, end),
                    }
                )
            changed = (
                json.dumps(self.data, ensure_ascii=False, separators=(",", ":"))
                != state_before
            )
            if changed or self.notices:
                if state.postgres():
                    backend = state.store(self.path)
                    backend.save(self.data)
                    backend.route_chat_events()
                    backend.append_notices(self.notices)
                else:
                    state.save(self.path, self.data, self.notices)
            if orders_changed or changed or self.notices:
                self.git.commit(self.path)
