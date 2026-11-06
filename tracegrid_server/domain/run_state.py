"""Only retained, failed network work can resume the same collector cursor."""


def retryable(run):
    return (run.get('status') == 'failed'
            and run.get('request', {}).get('mode') == 'network'
            and bool(run.get('plan', {}).get('steps'))
            and run.get('dispatchState') == 'finished'
            and bool(run.get('leaseToken')))
