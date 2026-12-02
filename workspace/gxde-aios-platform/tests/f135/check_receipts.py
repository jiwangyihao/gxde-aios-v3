#!/usr/bin/env python3
"""Offline check of ONE recorded native run. No GUI, producer, receiver, or replay."""
import argparse
import base64
import hashlib
import json
from pathlib import Path


CASES = ('accept-unpinned', 'accept-pinned', 'cancel', 'reject-enter', 'reject-drop')


def need(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check(path, receipts_only):
    manifest = json.loads((path / 'run.json').read_text())
    need(manifest['schema'] == 1 and manifest['run'], 'missing F135 run identity')
    rejected_policy = []
    for scenario in CASES:
        r = json.loads((path / (scenario + '.json')).read_text())
        need(r['schema'] == 1 and r['complete'] is True and r['run'] == manifest['run'] and r['case'] == scenario,
             f'{scenario}: incomplete or mixed runs')
        selected, guard = r['sourceBefore']['id'], r['sourceBefore']['guard']
        need(selected and guard and selected != guard and r['sourcePid'] != r['receiverPid'], f'{scenario}: identity')
        offered, hover = r['input'], r['targetHover']
        original = base64.b64decode(offered['bytes64'], validate=True)
        text = original.decode('utf-8')
        need('\n' in text and '  ' in text and not text.isascii() and offered['mime'] == 'text/plain'
             and len(original) == offered['length'] and digest(original) == offered['sha256'], f'{scenario}: input')
        need(hover['reads'] == 0 and hover['offered'] == 'text/plain', f'{scenario}: hover')
        need(hover['willing'] is (scenario != 'reject-enter'), f'{scenario}: unexpected hover negotiation')
        sink = r['targetCounts']
        accept = scenario in ('accept-unpinned', 'accept-pinned')
        has_drop = scenario not in ('cancel', 'reject-enter')
        need(sink['accepts'] == int(accept) and sink['reads'] == int(accept) and sink['drops'] == int(has_drop),
             f'{scenario}: independent receiver counters {sink}')
        drop = r.get('targetDrop')
        if accept:
            need(drop and drop['accepted'] is True and drop['mime'] == 'text/plain' and drop['reads'] == 1,
                 f'{scenario}: no real accepted text/plain drop')
            wire = base64.b64decode(drop['bytes64'], validate=True)
            need(wire == original and len(wire) == drop['length'] and digest(wire) == drop['sha256'],
                 f'{scenario}: drop bytes differ')
        elif has_drop:
            need(drop and drop['accepted'] is False and drop['reads'] == 0 and 'bytes64' not in drop,
                 f'{scenario}: ignored drop read or claimed data')
        else:
            need(drop is None, f'{scenario}: unexpected drop')
        before, live, cold = r['sourceBefore'], r['sourceAfter'], r['sourceCold']
        need(before['selected'] and before['kept'] and before['guardKept'] and before['count'] == 2 and
             set(before['liveIds']) == {selected, guard} and before['pinned'] is (scenario == 'accept-pinned'),
             f'{scenario}: original rows/pin')
        for stage in (live, cold):
            ids = stage['liveIds']
            need(stage['id'] == selected and stage['guard'] == guard and stage['guardKept'] and guard in ids
                 and (selected in ids) == stage['kept'] and set(ids) <= {guard, selected}
                 and len(ids) == len(set(ids)) == stage['count'], f'{scenario}: inconsistent staging IDs')
            if stage['kept']:
                need(stage['pinned'] == before['pinned'], f'{scenario}: pin changed')
        need(live['liveIds'] == cold['liveIds'], f'{scenario}: fresh process disagrees')
        # Derive the expectation from the receiver and the original pin, NOT
        # from the source finished signal or the producer's recorded verdict.
        wanted_kept = not (sink['accepts'] == 1 and not before['pinned'])
        match = cold['kept'] == wanted_kept
        if not match:
            rejected_policy.append(scenario)
        print(f"{scenario}: targetAccept={accept} reads={sink['reads']} bytes={offered['length'] if accept else 0} "
              f"sourceFinished={live['finished']} kept/live+cold={cold['kept']} guard=present F035={'match' if match else 'MISMATCH'}")
    print('Transport: verified receiver bytes/counters in run', manifest['run'])
    if rejected_policy:
        print('F035 retention mismatch:', ', '.join(rejected_policy))
    return int(bool(rejected_policy) and not receipts_only)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('evidence', type=Path)
    p.add_argument('--receipts-only', action='store_true', help='do not require retention parity for the transport exit code')
    args = p.parse_args()
    try:
        raise SystemExit(check(args.evidence, args.receipts_only))
    except (OSError, ValueError, KeyError, TypeError) as error:
        p.exit(2, f'Invalid or incomplete evidence: {error}\n')
