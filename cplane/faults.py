"""Classify runner faults and their automatic responses."""

from . import github_app, state


class GitHubWriteError(state.StateError):
    """A GitHub write failed or timed out."""


def classify(error):
    if isinstance(error, (GitHubWriteError, github_app.GitHubAppTransientError)):
        return 'github-unavailable'
    return 'decision'


def platform_reason(status, reason):
    if status == 'failed' and reason in ('sandbox_error', 'push_refused', 'interrupted'):
        return 'platform-fault'
    return 'decision'


def pr_state(value):
    return 'pr-merged' if value == 'MERGED' else 'decision'


def check_status(status):
    return 'check-failed' if status == 'red' else 'decision'
