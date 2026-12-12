from cplane import faults


def test_fault_kinds():
    assert faults.classify(faults.GitHubWriteError('gh operation failed')) == 'github-unavailable'
    assert faults.platform_reason('failed', 'sandbox_error') == 'platform-fault'
    assert faults.platform_reason('failed', 'outside_allowed_files') == 'decision'
    assert faults.check_status('red') == 'check-failed'
    assert faults.check_status('green') == 'decision'
    assert faults.pr_state('MERGED') == 'pr-merged'
    assert faults.pr_state('CLOSED') == 'decision'
    assert faults.classify(RuntimeError('unexpected')) == 'decision'
