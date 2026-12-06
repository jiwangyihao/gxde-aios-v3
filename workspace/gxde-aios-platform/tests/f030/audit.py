"""Passive, provenance-preserving audit of one private F030 bus capture."""

from pathlib import Path
import re


_SERVICE = 'org.gxde.Portal'
_OBJECT = '/org/gxde/Portal'
_BUS = 'org.freedesktop.DBus'
_BUS_OBJECT = '/org/freedesktop/DBus'
_DENIED = 'org.freedesktop.DBus.Error.AccessDenied'
_METHODS = ('BeginPortal', 'CancelPortal')
_SIGNALS = ('DragStarted', 'DragEnded', 'PortalDropped', 'PortalClosed', 'FullscreenChanged')
_MODES = ('idle-refused', 'begin-denied', 'cancel-denied', 'cancel-ok', 'deliver')
_UNIQUE = re.compile(r':[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+\Z')
_HEADER = re.compile(
    r'^(method call|method return|error|signal)\s+time=(\S+)\s+sender=(\S+)'
    r'\s+->\s+destination=(\(null destination\)|\S+)(?:\s+(.*))?$')
_FIELDS = re.compile(r'(?:^|[ ;])(serial|reply_serial|path|interface|member|error_name)=([^;\s]+)')


def _arguments(lines):
    values, types = [], []
    for row in lines:
        text = row['text'].strip()
        if not text:
            continue
        if text in ('boolean true', 'boolean false'):
            types.append('boolean')
            values.append(text == 'boolean true')
        elif re.fullmatch(r'(?:u?int(?:16|32|64)|byte) -?\d+', text):
            kind, number = text.split()
            types.append(kind)
            values.append(int(number))
        elif text.startswith('string "') and text.endswith('"'):
            # dbus-monitor prints strings, including embedded quotes, not JSON.
            types.append('string')
            values.append(text[len('string "'):-1])
        else:
            types.append(None)
            values.append({'unparsed': row})
    return values, types


def _messages(path):
    messages, problems = [], []
    line_count, complete = 0, True
    with path.open(encoding='utf-8') as stream:
        for line_count, text in enumerate(stream, 1):
            complete = text.endswith('\n')
            text = text.rstrip('\r\n')
            raw = {'line': line_count, 'text': text}
            match = _HEADER.fullmatch(text)
            if match:
                kind, stamp, sender, destination, tail = match.groups()
                row = {'kind': kind, 'time': stamp, 'sender': sender,
                       'destination': destination, 'line': line_count, 'raw': [raw]}
                for key, value in _FIELDS.findall(tail or ''):
                    if key in row:
                        problems.append(f'line {line_count}: duplicate {key}')
                    if key in ('serial', 'reply_serial'):
                        if not value.isdecimal() or not 0 < int(value) <= 0xffffffff:
                            problems.append(f'line {line_count}: invalid {key}')
                            continue
                        value = int(value)
                    row[key] = value
                # Standard dbus-monitor error headers have no serial field.
                needed = ('reply_serial', 'error_name') if kind == 'error' else ('serial',)
                if kind == 'method return':
                    needed += ('reply_serial',)
                elif kind in ('method call', 'signal'):
                    needed += ('path', 'interface', 'member')
                for key in needed:
                    if key not in row:
                        problems.append(f'line {line_count}: missing {key}')
                messages.append(row)
            elif text.strip():
                if not messages or not text[0].isspace():
                    problems.append(f'line {line_count}: unrecognized monitor text: {text}')
                if messages:
                    messages[-1]['raw'].append(raw)
    for row in messages:
        row['arguments'], row['argumentTypes'] = _arguments(row['raw'][1:])
    return messages, problems, line_count, complete


def _policy_fields(reply):
    """Extract only metadata actually quoted by the bus's rejection message."""
    fields = {}
    for value in reply['arguments']:
        if not isinstance(value, str):
            continue
        for key, item in re.findall(
                r'\b(type|sender|destination|path|interface|member)=\\?"([^"\\]*)\\?"', value):
            fields[key] = item
    return fields


def _daemon_rejections(path, caller):
    evidence = {'path': str(path), 'available': False, 'rejections': [],
                'role': 'Supporting daemon text only; not a call or a method reply'}
    try:
        with path.open(encoding='utf-8') as stream:
            for number, text in enumerate(stream, 1):
                if 'Rejected send message' not in text and 'Rejected receive message' not in text:
                    continue
                text = text.rstrip('\r\n')
                metadata = _policy_fields({'arguments': [text]})
                if metadata.get('sender') == caller:
                    evidence['rejections'].append({'line': number, 'text': text, 'metadata': metadata})
        evidence['available'] = True
    except (OSError, UnicodeError) as error:
        evidence['readError'] = str(error)
    return evidence


def audit(path, caller, owner, mode):
    """Audit observed wire traffic, never send a message or infer a missing call.

    ``caller`` and ``owner`` are the independently obtained unique bus names.
    Absence claims concern this complete, unfiltered monitor capture only; UI,
    Wayland delivery and consumer Status assertions belong to scenarios.py.
    """
    path = Path(path)
    errors, missing = [], []
    facts = {'path': str(path), 'caller': caller, 'owner': owner, 'mode': mode,
             'scope': 'Recorded private bus traffic; no UI or non-D-Bus fallback claim',
             'missing': missing}
    facts['daemonPolicy'] = _daemon_rejections(path.with_name('dbus-daemon.stderr'), caller)
    result = {'passed': False, 'errors': errors, 'calls': [], 'signals': [], 'facts': facts}

    def require(condition, reason):
        if not condition:
            errors.append(reason)
        return condition

    def absent(reason):
        missing.append(reason)
        errors.append('missing: ' + reason)

    require(mode in _MODES, f'unknown mode: {mode!r}')
    require(isinstance(caller, str) and _UNIQUE.fullmatch(caller) is not None,
            'caller is not a unique bus name')
    require(isinstance(owner, str) and _UNIQUE.fullmatch(owner) is not None,
            'owner is not a unique bus name')
    require(caller != owner, 'consumer and service must have different unique names')
    if errors:
        return result
    try:
        messages, problems, line_count, complete = _messages(path)
    except (OSError, UnicodeError) as error:
        absent(f'usable monitor capture {path}: {error}')
        return result
    errors.extend(problems)
    facts.update({'lineCount': line_count, 'messageCount': len(messages),
                  'completeFinalLine': complete})
    if not complete:
        absent('complete final monitor line')
    if not messages:
        absent('D-Bus messages')

    replies = {}
    for row in messages:
        if row['kind'] in ('method return', 'error') and 'reply_serial' in row:
            replies.setdefault((row['destination'], row['reply_serial']), []).append(row)
    caller_calls = [row for row in messages if row['kind'] == 'method call' and row['sender'] == caller]
    facts['callerCalls'] = caller_calls
    serials = [row.get('serial') for row in caller_calls]
    require(len(set(serials)) == len(serials), 'consumer reused a call serial in this capture')
    portal_calls = [row for row in messages if row['kind'] == 'method call'
                    and row.get('member') in _METHODS
                    and (row['sender'] == caller or row.get('interface') == _SERVICE
                         or row.get('path') == _OBJECT)]
    matched_replies = set()
    for call in portal_calls:
        member = call['member']
        responses = replies.get((call['sender'], call.get('serial')), [])
        entry = {'member': member, 'call': call, 'replies': responses, 'outcome': None}
        result['calls'].append(entry)
        matched_replies.update(row['line'] for row in responses)
        require(call['sender'] == caller, f'{member} originated at another caller (line {call["line"]})')
        require(call['destination'] == owner and call.get('path') == _OBJECT
                and call.get('interface') == _SERVICE,
                f'{member} used a replacement destination or endpoint (line {call["line"]})')
        wanted_args = [10, 10, 180, 90] if member == 'BeginPortal' else []
        wanted_types = ['int32'] * 4 if member == 'BeginPortal' else []
        require(call['arguments'] == wanted_args and call['argumentTypes'] == wanted_types,
                f'{member} has unexpected original arguments (line {call["line"]})')
        if not responses:
            absent(f'{member} reply to {call["sender"]} serial {call.get("serial")}')
            continue
        if not require(len(responses) == 1, f'ambiguous {member} reply for serial {call.get("serial")}'):
            continue
        reply = responses[0]
        require(reply['line'] > call['line'], f'{member} reply precedes its call')
        if reply['kind'] == 'error':
            entry['policyMetadata'] = _policy_fields(reply)
            entry['outcome'] = ('bus-access-denied' if reply['sender'] == _BUS
                                and reply.get('error_name') == _DENIED else 'other-error')
            require(entry['outcome'] == 'bus-access-denied',
                    f'{member} error is not an authentic bus AccessDenied (line {reply["line"]})')
            require(reply['argumentTypes'] == ['string'] and bool(reply['arguments'][0]),
                    f'{member} bus error has no intact error text')
            for key, value in entry['policyMetadata'].items():
                expected = 'method_call' if key == 'type' else call.get(key)
                require(value == expected, f'{member} bus rejection metadata disagrees with call: {key}')
        elif require(reply['sender'] == owner, f'{member} reply is not from the unique service owner'):
            if member == 'BeginPortal':
                valid = reply['argumentTypes'] == ['boolean']
                require(valid, 'BeginPortal did not return exactly one wire boolean')
                if valid:
                    entry['outcome'] = 'returned-true' if reply['arguments'][0] else 'returned-false'
            elif require(not reply['arguments'], 'CancelPortal did not return an empty method reply'):
                entry['outcome'] = 'returned-empty'

    # A bus may reject a send before delivering its call to monitors. Keep the
    # real error and its quoted metadata, but do not manufacture a request.
    unlinked_errors = []
    for row in messages:
        if row['kind'] != 'error' or row['destination'] != caller or row['line'] in matched_replies:
            continue
        metadata = _policy_fields(row)
        if row['sender'] == _BUS and row.get('error_name') == _DENIED:
            if (metadata.get('sender') == caller and metadata.get('destination') == owner
                    and metadata.get('interface') == _SERVICE and metadata.get('member') in _METHODS
                    and metadata.get('type') == 'method_call'):
                result['calls'].append({'member': metadata['member'], 'call': None,
                                        'replies': [row], 'outcome': 'bus-access-denied',
                                        'policyMetadata': metadata})
                absent(f'original {metadata["member"]} call: bus denial at line {row["line"]} '
                       'does not supply original arguments and a complete request header')
                continue
            unlinked_errors.append({'reply': row, 'policyMetadata': metadata})
    facts['unattributedPolicyErrors'] = unlinked_errors
    if unlinked_errors:
        absent('original calls attributable to every consumer-directed bus AccessDenied')

    own_entries = [entry for entry in result['calls']
                   if entry['call'] is None or entry['call']['sender'] == caller]
    begins = [entry for entry in own_entries if entry['member'] == 'BeginPortal']
    cancels = [entry for entry in own_entries if entry['member'] == 'CancelPortal']
    facts.update({'observedBeginCalls': sum(entry['call'] is not None for entry in begins),
                  'observedCancelCalls': sum(entry['call'] is not None for entry in cancels),
                  'denialOnlyBegins': sum(entry['call'] is None for entry in begins),
                  'denialOnlyCancels': sum(entry['call'] is None for entry in cancels)})
    if not begins:
        absent('consumer BeginPortal call and terminal result')
    require(len(begins) <= 1, 'consumer initiated an additional BeginPortal')
    require(len(cancels) <= 1, 'consumer initiated an additional CancelPortal')
    expected_begin = ('returned-false' if mode == 'idle-refused' else
                      'bus-access-denied' if mode == 'begin-denied' else 'returned-true')
    for entry in begins:
        require(entry['outcome'] == expected_begin, f'{mode} BeginPortal terminal result is not {expected_begin}')
    if mode in ('cancel-denied', 'cancel-ok') and not cancels:
        absent('CancelPortal call and terminal reply')
    for entry in cancels:
        require(mode not in ('idle-refused', 'begin-denied'), 'CancelPortal followed an unpermitted begin')
        expected_cancel = 'bus-access-denied' if mode == 'cancel-denied' else 'returned-empty'
        require(entry['outcome'] == expected_cancel, f'{mode} CancelPortal terminal result is not {expected_cancel}')
        begin = begins[0] if len(begins) == 1 else None
        cancel_line = (entry['call'] or entry['replies'][0])['line']
        require(begin is not None and begin['outcome'] == 'returned-true'
                and len(begin['replies']) == 1 and begin['replies'][0]['line'] < cancel_line,
                'CancelPortal was not preceded by the permitted BeginPortal reply')
    facts['terminal'] = {'begin': [entry['outcome'] for entry in begins],
                         'cancel': [entry['outcome'] for entry in cancels]}

    first_attempt = min(((entry['call'] or entry['replies'][0])['line'] for entry in own_entries),
                        default=line_count + 1)
    activations = [row for row in caller_calls if row.get('member') == 'StartServiceByName']
    replacements = [row for row in caller_calls if row['line'] >= first_attempt
                    and not (row['destination'] == _BUS and row.get('path') == _BUS_OBJECT
                             and row.get('interface') == _BUS)
                    and not (row['destination'] == owner and row.get('path') == _OBJECT
                             and row.get('interface') == _SERVICE and row.get('member') in _METHODS)]
    facts.update({'activationCalls': activations, 'replacementEndpointCalls': replacements})
    require(not activations, 'consumer requested service activation')
    require(not replacements, 'consumer contacted a replacement/fallback D-Bus endpoint after its portal attempt')

    bus_signals = [row for row in messages if row['kind'] == 'signal' and row['sender'] == _BUS
                   and row.get('path') == _BUS_OBJECT and row.get('interface') == _BUS
                   and row.get('member') == 'NameOwnerChanged']
    changes = [row for row in bus_signals if row['arguments'][:1] == [_SERVICE]]
    bindings = [row for row in changes if row['argumentTypes'] == ['string'] * 3
                and row['arguments'][2] == owner and row['line'] < first_attempt]
    for call in messages:
        if (call['kind'] != 'method call' or call['destination'] != _BUS
                or call.get('path') != _BUS_OBJECT or call.get('interface') != _BUS
                or call.get('member') != 'GetNameOwner' or call['arguments'] != [_SERVICE]
                or call['line'] >= first_attempt):
            continue
        answers = replies.get((call['sender'], call.get('serial')), [])
        if (len(answers) == 1 and answers[0]['kind'] == 'method return' and answers[0]['sender'] == _BUS
                and answers[0]['argumentTypes'] == ['string'] and answers[0]['arguments'] == [owner]
                and call['line'] < answers[0]['line'] < first_attempt):
            bindings.append({'call': call, 'reply': answers[0]})
    facts.update({'ownerBinding': bindings, 'ownerChanges': changes})
    if not bindings:
        absent('bus-authenticated org.gxde.Portal owner binding before the attempt')
    disconnect = min((row['line'] for row in bus_signals if row['arguments'] == [caller, caller, '']),
                     default=line_count + 1)
    for row in changes:
        if row['line'] < disconnect:
            require(row['argumentTypes'] == ['string'] * 3 and row['arguments'][2] == owner,
                    'service owner disappeared or changed before the consumer disconnected')

    signals = [row for row in messages if row['kind'] == 'signal'
               and (row.get('interface') == _SERVICE
                    or (row.get('path') == _OBJECT and row.get('member') in _SIGNALS))]
    result['signals'] = signals
    for row in signals:
        require(row['sender'] == owner and row.get('path') == _OBJECT and row.get('interface') == _SERVICE,
                f'portal signal has a foreign sender or endpoint (line {row["line"]})')
        member = row.get('member')
        if member == 'DragStarted':
            require(row['argumentTypes'] == ['string'] and bool(row['arguments'][0]),
                    f'DragStarted has incomplete or unexpected arguments (line {row["line"]})')
        elif member in ('DragEnded', 'PortalClosed'):
            require(not row['arguments'], f'{member} has unexpected arguments (line {row["line"]})')
        elif member == 'FullscreenChanged':
            require(row['argumentTypes'] == ['boolean'],
                    f'FullscreenChanged has unexpected arguments (line {row["line"]})')
    starts = [row for row in signals if row.get('member') == 'DragStarted']
    ends = [row for row in signals if row.get('member') == 'DragEnded']
    drops = [row for row in signals if row.get('member') == 'PortalDropped']
    positive = [row for row in drops if row['argumentTypes'] == ['string', 'boolean']
                and row['arguments'][1] is True]
    facts['signalCounts'] = {member: sum(row.get('member') == member for row in signals) for member in _SIGNALS}
    for row in drops:
        require(row['argumentTypes'] == ['string', 'boolean'] and (not row['arguments'][1] or bool(row['arguments'][0])),
                f'PortalDropped has incomplete or unexpected arguments (line {row["line"]})')
    if mode == 'idle-refused':
        require(not starts and not ends and not drops, 'idle refusal emitted a drag or drop signal')
    else:
        for label, rows in (('DragStarted', starts), ('DragEnded', ends)):
            if not rows:
                absent(f'authentic {label} for the original gesture')
            require(len(rows) <= 1, f'more than one {label}; original gesture was not preserved')
        if len(starts) == len(ends) == 1:
            require(starts[0]['line'] < first_attempt < ends[0]['line'],
                    'portal attempt did not occur during the original observed drag')
            for entry in own_entries:
                if entry['replies'] and (entry['member'] == 'BeginPortal' or mode in ('cancel-denied', 'cancel-ok')):
                    require(entry['replies'][0]['line'] < ends[0]['line'],
                            f'{entry["member"]} did not reach a terminal reply before the original release')
    if mode == 'deliver':
        if not positive:
            absent('positive native PortalDropped for delivery')
        require(len(drops) <= 1, 'delivery emitted more than one PortalDropped')
        if positive and len(begins) == len(starts) == len(ends) == 1 and begins[0]['replies']:
            require(begins[0]['replies'][0]['line'] < positive[0]['line'] < ends[0]['line'],
                    'positive drop was not between admission and the original drag end')
    else:
        require(not positive, 'negative case emitted a positive PortalDropped')
    facts['positiveDropObserved'] = bool(positive)
    result['passed'] = not errors
    facts['noAdditionalBegin'] = (len(begins) == 1 if not missing and not problems else None)
    return result
