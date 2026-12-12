"""Install requests use the v1 mutation log; deployer results stay outside shared state."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

from . import events
from . import state
from .executors import atomic_json

OUTPUT_LIMIT = 8192
NODE_STEPS = "\n\nNode steps:\n"


def output_tail(value, limit=OUTPUT_LIMIT):
    return value.encode("utf-8")[-limit:].decode("utf-8", errors="ignore")


def failure_text(answer):
    text = answer.get("error", "Install failed; inspect the deployer record")
    for stream in ("stderr", "stdout"):
        tail = output_tail(answer.get(stream, ""), 512)
        if tail:
            text += f"\n{stream}: {tail}"
    return text


def failed(runner, item, text):
    attention = item["attention"]
    if attention and attention["kind"] == "node-step" and attention["answer"] is None:
        # Preserve the original interval and job: answering by hand still closes it.
        original = attention["body"]
        if install_failure(attention):
            original = original.split(NODE_STEPS, 1)[1]
        attention["body"] = text + NODE_STEPS + original
        runner.log(item, "attention", True, attention_kind="escalation", first_line=text)
    else:
        runner.attention(item, "escalation", text)


def pending(data):
    for item in data["slices"]:
        done = {
            e['data']['request']
            for e in item["log"]
            if e['kind'] == 'install-finished'
        }
        for entry in item["log"]:
            if (
                entry["actor"] == "owner"
                and entry['kind'] == 'install-requested'
                and entry['data']['request'] not in done
            ):
                yield item, entry['data']['request']


def installable(item):
    return item["repo"] in os.environ.get("CPLANE_INSTALL_REPOS", "").split(",")


def install_failure(attention):
    return bool(
        attention
        and attention["body"].startswith("Install ")
        and (
            attention["kind"] == "escalation"
            or (attention["kind"] == "node-step" and NODE_STEPS in attention["body"])
        )
    )


def chat_requested(item):
    """One chat proposal per attention interval, including legacy chat requests."""
    attention = item["attention"]
    if not attention:
        return False
    from datetime import datetime

    return any(
        e['kind'] in ('install-requested', 'install-proposed')
        and e["actor"].startswith("chat:")
        and datetime.fromisoformat(e["at"])
        >= datetime.fromisoformat(attention["since"])
        for e in item["log"]
    )


def review_status(item):
    events = item['log']
    required = max(
        (i for i, e in enumerate(events) if e['kind'] == 'install-requested'
         or (e['kind'] == 'attention' and e['data']['attention_kind'] == 'node-step')),
        default=-1,
    )
    installed = max(
        (i for i, e in enumerate(events) if e['kind'] in ('installed', 'installed-sha', 'installed-by-hand', 'installed-by-hand-note')), default=-1
    )
    if install_failure(item["attention"]):
        status = "failed"
    elif any(pending(dict(slices=[item]))):
        status = "pending"
    elif (
        item["attention"]
        and item["attention"]["kind"] == "node-step"
        and item["attention"]["answer"] is None
    ):
        status = "required"
    elif installed > required:
        status = "finished"
    elif required >= 0:
        status = "unconfirmed"
    else:
        status = "not-required"
    return dict(installable=installable(item), status=status)


def request_change(actor):
    if actor != "owner" and not re.fullmatch(r"chat:[A-Za-z0-9_-]+", actor):
        raise state.StateError("install actor must be owner or chat:<id>")

    def change(item, data, at):
        attention = item["attention"]
        if (
            not attention
            or attention["kind"] != "node-step"
            or attention["answer"] is not None
        ):
            raise state.StateError("install requires an open node-step attention")
        if actor != "owner" and install_failure(attention):
            raise state.StateError("Install failures belong to the owner")
        current = next(pending(data), None)
        if current:
            raise state.StateError("an install is already requested or running")
        if actor != "owner" and chat_requested(item):
            raise state.StateError("This node step already has a chat install proposal")
        kind = "install-requested" if actor == "owner" else "install-proposed"
        events.record(item, kind, actor, at, request=uuid.uuid4().hex)
        action = "requested" if actor == "owner" else "proposed"
        return f"Install {action} for {item['id']}", None

    return change


def runs_path(path):
    base = (
        Path(os.environ.get("CPLANE_RUNS", "/srv/factory/runs")).expanduser().resolve()
    )
    return (
        base
        / hashlib.sha256(str(Path(path).expanduser().resolve()).encode()).hexdigest()[
            :20
        ]
    )


def start_deployer(application, sha, request, directory):
    marker = directory / (request + ".started")
    atomic_json(marker, {"deployer": True})
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    with marker.open("rb") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "cplane.deployer",
                    os.environ["CPLANE_DEPLOYER_SOCKET"],
                    application,
                    sha,
                    str(directory / (request + ".json")),
                    str(stream.fileno()),
                ],
                pass_fds=(stream.fileno(),),
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except OSError:
            return False


def deployer_running(marker):
    with marker.open("rb") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def process(runner):
    """Called under the scheduler lock; persisted starts never replay an install."""
    for item, request in list(pending(runner.data)):
        if not re.fullmatch("[0-9a-f]{32}", request):
            raise state.StateError("invalid install request")
        directory = runner.runs / "installs"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        result = directory / (request + ".json")
        if result.exists():
            try:
                answer = json.loads(result.read_text())
                if answer["ok"] and not answer.get("manual"):
                    job = runner.jobs.get(item["id"], {})
                    if answer["commit"] != job.get("sha"):
                        raise ValueError()
                    attention = item["attention"]
                    if (
                        not attention
                        or attention["kind"] != "node-step"
                        or attention["answer"] is not None
                    ):
                        raise ValueError()
                    if install_failure(attention):
                        attention["body"] = attention["body"].split(NODE_STEPS, 1)[1]
                    attention["answer"] = (
                        "Installed "
                        + answer["commit"]
                        + ". Node steps are done. End with kind handover."
                    )
                    runner.log(item, "installed", True, sha=answer["commit"])
                else:
                    manual = answer.get("manual", [])
                    if answer["ok"] and manual:
                        runner.attention(
                            item,
                            "escalation",
                            "Install needs attention: manual: " + ", ".join(manual),
                        )
                    else:
                        failed(runner, item, failure_text(answer))
            except (ValueError, KeyError, TypeError):
                runner.attention(
                    item,
                    "escalation",
                    "Install result invalid or node step changed; inspect the deployer record",
                )
            runner.log(item, "install-finished", request=request)
            continue
        marker = directory / (request + ".started")
        deployer = bool(os.environ.get("CPLANE_DEPLOYER_SOCKET"))
        if marker.exists() and not deployer:
            try:
                deployer = json.loads(marker.read_text()).get("deployer", False)
            except (OSError, ValueError, AttributeError):
                # Legacy systemd markers were only checked for existence.
                pass
        if deployer:
            if marker.exists():
                if not deployer_running(marker):
                    # Recheck after the lock: the child may have just published.
                    if result.exists():
                        continue
                    runner.attention(
                        item,
                        "escalation",
                        "Install ended without a result; inspect the deployer record",
                    )
                    runner.log(item, "install-finished", request=request)
                continue
            job = runner.jobs.get(item["id"])
            attention = item["attention"]
            if (
                not job
                or job.get("phase") != "node-step"
                or not job.get("sha")
                or not attention
                or attention["kind"] != "node-step"
                or attention["answer"] is not None
            ):
                runner.attention(
                    item,
                    "escalation",
                    "Install requires recorded merge metadata and an open node step",
                )
                runner.log(item, "install-finished", request=request)
                continue
            if not start_deployer(
                item["repo"].split("/")[-1], job["sha"], request, directory
            ):
                runner.attention(
                    item,
                    "escalation",
                    "Install ended without a result; inspect the deployer record",
                )
                runner.log(item, "install-finished", request=request)
            else:
                runner.defer(item, "install-started", request=request)
            continue
        runner.attention(
            item,
            "escalation",
            "Install requires CPLANE_DEPLOYER_SOCKET; configure the platform deployer",
        )
        runner.log(item, "install-finished", request=request)
