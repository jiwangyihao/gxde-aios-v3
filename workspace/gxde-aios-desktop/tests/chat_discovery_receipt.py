"""Bounded projection for consumers of the managed Chat discovery envelope (Linux/Windows)."""

STAGES = frozenset(('admission-count', 'model-matched', 'model-not-advertised', 'multiple-requests',
                    'http-refused', 'http-body-unconfirmed', 'invalid-list-json', 'list-not-returned',
                    'no-admission-observed', 'no-http-send-observed', 'no-http-response-observed'))
REASONS = frozenset(('NO_DISCOVERY', 'INVALID_DISCOVERY', 'DISCOVERY_UNSUPPORTED', 'DISCOVERY_FAILED',
                     'ABORTED', 'INVALID_CREDENTIAL', 'decoder-origin-refused', 'decoder-connect-failed',
                     'decoder-route-refused', 'decoder-guard-closed', 'decoder-socket-changed',
                     'decoder-peer-unproved', 'decoder-owner-check-unavailable', 'decoder-not-original-process',
                     'decoder-socket-table-unavailable', 'decoder-peer-not-original',
                     'invalid-decoder-socket-table', 'ambiguous-decoder-socket'))


def discovery_receipt(envelope):
    """Never store the raw envelope. Missing observations are unknown, not zero."""
    trace = envelope.get('discovery')
    if not isinstance(trace, dict):
        return None
    out = {}
    for key in ('admitted', 'refused', 'requests', 'sent', 'responses', 'completed', 'transportErrors', 'modelCount'):
        value = trace.get(key)
        out[key] = value if type(value) is int and value >= 0 else None
    for key in ('deadlineReached', 'expectedModelMatched'):
        value = trace.get(key)
        out[key] = value if type(value) is bool else None
    status = trace.get('httpStatus')
    out['httpStatus'] = status if type(status) is int and 200 <= status <= 599 else None
    for key, allowed in (('stage', STAGES), ('reason', REASONS)):
        value = trace.get(key)
        out[key] = value if isinstance(value, str) and value in allowed else None
    # Only this failed discovery can classify its own rejected connection.
    if envelope.get('ready') is False and out['reason'] == 'decoder-peer-not-original' and out['refused']:
        owner_class = trace.get('reverseOwnerClass')
        if owner_class in ('zero', 'current-host', 'other-nonzero'):
            out['reverseOwnerClass'] = owner_class
    return out
