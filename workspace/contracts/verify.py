#!/usr/bin/env python3
"""Phase 0 consumer checks. Run from any directory; no registry install or public server."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent.parent
PLUGINS = ROOT.parent / 'gxde-aios-plugins'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def origin_rows(name):
    rows = {}
    for line in (PROJECT / 'analysis' / name).read_text(encoding='utf-8').splitlines():
        m = re.match(r'^\|\s*(F\d{3})\b', line)
        if m:
            key = m[1]
            require(key not in rows, f'duplicate {key}: {name}')
            rows[key] = [s.strip() for s in re.split(r'(?<!\\)\|', line.strip('|'))]
    return rows


def audit_translation_draft(check):
    path = PROJECT / check['evidence'][0]
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == check['evidence_sha256'], 'F045 receipt digest')
    receipt = json.loads(raw)
    require(receipt['feature'] == 'F045' and receipt['probe'] == 'completed' and check['contract_satisfied']
            and check['exit_code'] == int((path.parent / 'run.exit').read_text()) == 0, 'F045 incomplete run')
    portal, draft = receipt['ui']['portal'], receipt['ui']['draft']
    for surface in (portal, draft):
        screen = surface['screen']
        require(hashlib.sha256((path.parent / screen['file']).read_bytes()).hexdigest() == screen['sha256'],
                'F045 window screenshot digest')
    source = receipt['source']
    # Qt AT-SPI exports TextArea paragraph breaks as U+2029; do not trim the original or the prompt.
    text = draft['text'].replace('\u2029', '\n')
    instruction, separator, original = text.partition('\n\n')
    require(source and original == source and separator and portal['selection'] == [source]
            and portal['action'] == '请模型翻译' and draft['control'] == '消息草稿'
            and receipt['sourceLanguage'] == 'English' and receipt['requestedTarget'] == '中文'
            and '翻译成中文' in instruction.split('；', 1)[0], 'F045 original or English-to-Chinese instruction not visible')
    target = receipt['target']
    require(target['id'] != receipt['startingSession']['id'] and draft['sendVisible'] and draft['sendEnabled']
            and draft['destinationChoice'] == '选择草稿目标：' + target['title']
            and draft['selectedSessionLabel'] == '当前会话：' + target['title'], 'F045 target or confirm control')
    stages, click = receipt['checkpoints'], receipt['confirmAtMs']
    quiet = dict.fromkeys(('prompt', 'upload', 'userCommit', 'modelPrepared', 'modelReceived'), 0)
    for name in ('connected', 'staged', 'destinationPicker', 'draftVisible', 'beforeConfirmation'):
        require(stages[name]['counts'] == quiet and stages[name]['atMs'] <= click, f'F045 traffic before send: {name}')
    require(receipt['explicitSendClicks'] == 1 and stages['final']['counts'] ==
            dict(prompt=1, upload=0, userCommit=1, modelPrepared=1, modelReceived=1), 'F045 send cardinality')
    req, res = receipt['wire']
    require(req['phase'] == 'request' and res['phase'] == 'response' and req['requestId'] == res['requestId']
            and (req['method'], req['path'], res['statusCode']) == ('POST', '/api/session/prompt', 200)
            and click <= req['at'] <= res['at'], 'F045 prompt transport after confirmation')
    # Prompt HTTP does not expose the session in its URL. Prove identity at commit, dispatch and actual receipt.
    user, = [e for e in receipt['native'] if e.get('type') == 'user/message' and e['source']['kind'] == 'user']
    prepared, = [e for e in receipt['native'] if e['kind'] == 'model-prepared']
    end, = [e for e in receipt['native'] if e.get('type') == 'turn/end']
    received, = receipt['received']
    require(all(e['sessionId'] == target['id'] for e in (user, prepared, end, received)) and user['source']['rpcId']
            and user['seq'] < end['seq'] and prepared['model'] == received['model'] == target['model']
            and received['status'] == 'accepted' and click <= received['receivedAt'] <= stages['final']['atMs'],
            'F045 confirmation and receipt do not identify the same turn/session')
    part, = [p for p in received['parts'] if p.get('text') == text and p['type'] == 'text']
    encoded = text.encode('utf-8')
    require(part['byteLength'] == len(encoded) and part['sha256'] == hashlib.sha256(encoded).hexdigest(),
            'F045 model input differs from the visible draft')


def audit_ledger():
    version = load(ROOT / 'contract.json')['version']
    ledger = load(ROOT / 'COVERAGE_MATRIX.json')
    require(ledger['contract_version'] == version == 1, 'contract major mismatch')
    old = origin_rows('02-feature-matrix.md')
    target = origin_rows('07-dsh-migration-blueprint-and-synergy.md')
    features = ledger['features']
    keys = [f'F{i:03d}' for i in range(1, 146)]
    require([f['id'] for f in features] == keys and set(old) == set(target) == set(keys), '145-ID cut mismatch')
    checks = {q['id']: q for q in ledger['checks']}
    require(len(checks) == len(ledger['checks']), 'duplicate check ID')
    passed = 0
    for f in features:
        k = f['id']
        require(f['legacy']['status'] == old[k][3] and f['legacy']['behavior'] == old[k][2], f'{k} legacy drift')
        require(f['name'] == old[k][1].split('／')[0] and f['allocation_07'] == target[k][1], f'{k} identity drift')
        require((PROJECT / f['responsible_repo']).is_dir() and f['consumers'] and f['acceptance'], f'{k} missing owner/acceptance')
        for use in f['test_evidence']:
            require(use['check'] in checks and use['observation'], f'{k} untraceable evidence')
        if f['status'] == 'passed':
            passed += 1
            require(f['tested_target'] and f['test_evidence'] and not f['gap'], f'{k} incomplete pass')
            require(all(checks[e['check']]['exit_code'] == 0 for e in f['test_evidence']), f'{k} failed check')
            require(any(checks[e['check']]['kind'] in ('product-behavior', 'live-integration') for e in f['test_evidence']), f'{k} cannot credit compilation/fixtures')
            if k == 'F045':
                ref = 'qt-portal-translation-draft-loopback-f045'
                require(any(e['check'] == ref for e in f['test_evidence']), 'F045 missing independent screen/host receipt')
                audit_translation_draft(checks[ref])
        else:
            require(f['gap'], f'{k} missing verification boundary')
    require(ledger['coverage']['tested_passed'] == passed and ledger['coverage']['denominator'] == 145, 'coverage arithmetic')
    require([n['id'] for n in ledger['new_capabilities']] == [f'N{i:02d}' for i in range(1,9)], 'new capability IDs')
    print(f'ledger: {passed}/145, 8 new capabilities outside denominator')


def deps(build, source, headers):
    # Ninja stores compiler-generated depfiles. A source-dir copy of a header is
    # not evidence; test what each actual translation unit resolved while compiling.
    build = build.resolve()
    targets = subprocess.check_output(['ninja', '-C', str(build), '-t', 'targets', 'all'], text=True)
    objects = [line.split(':',1)[0] for line in targets.splitlines() if line.split(':',1)[0].endswith('/' + source + '.o')]
    require(len(objects) == 1, f'ambiguous or missing object for {source}: {objects}')
    report = subprocess.check_output(['ninja','-C',str(build),'-t','deps',objects[0]], text=True)
    require('#deps' in report and 'STALE' not in report, f'no valid compiler deps: {source}')
    includes = [Path(p.strip()) for p in report.splitlines() if p.startswith('    ') and '/gxde_platform/' in p]
    for h in headers:
        found = [p for p in includes if p.name == h]
        require(found and all((build / p).resolve() == (ROOT / 'include/gxde_platform' / h).resolve() for p in found), f'{source}: not the shared {h}: {found}')
        print(f'{source} -> {found[0]}')


def check_deps(qt, platform):
    deps(qt, 'PlatformBridge.cpp', ['portal.h','theme.h','status.h'])
    deps(platform, 'portal.cpp', ['portal.h','status.h'])
    deps(platform, 'theme_linux.cpp', ['theme.h','status.h'])
    deps(platform, 'backend.cpp', ['computer_use.h','status.h'])


def live_ui(qt, function):
    env = {**os.environ, 'QT_QPA_PLATFORM':'offscreen', 'QT_QUICK_BACKEND':'software', 'QT_QUICK_CONTROLS_STYLE':'Fusion'}
    subprocess.run(['bunx','--no-install','tsc','-b','packages/workspace'], cwd=PLUGINS, check=True)
    subprocess.run(['cmake','--build',str(qt),'--target','tst_extensions'],check=True)
    spec = json.loads(subprocess.check_output(['ctest','--test-dir',str(qt),'--show-only=json-v1','-R','^extensions$'],text=True))
    require(len(spec['tests']) == 1, 'Qt extensions target not configured')
    executable = spec['tests'][0]['command'][0]
    with tempfile.TemporaryDirectory(prefix='gxde-contract-live-') as path:
        capture = Path(path) / 'live-contributions.json'
        subprocess.run(['bun','test','packages/workspace/test/native.test.ts'], cwd=PLUGINS, env={**env,'GXDE_CAPTURE_DIR':path}, check=True)
        wire = load(capture)
        row = next(p for p in wire['plugins'] if p['pkg'] == 'gxde-plugin-workspace')
        require(wire['v'] == 1 and wire['bridge'] == '0.4.0' and row['native'] and row['state'] == 'ok', 'not a ready real native contribution')
        env['GXDE_TEST_LIVE_CONTRIBUTIONS'] = str(capture)
        def consume():
            # Distinguish an actual QTest pass/fail for the named case from a skip,
            # crash, missing dependency, or non-existent function.
            result = subprocess.run([executable,function+':live-registered-workspace'], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
            return result.returncode, result.stdout
        rc, output = consume()
        pattern = r'::' + re.escape(function) + r'\(live-registered-workspace\)'
        require(rc == 0 and re.search(r'PASS\s*:[^\n]*'+pattern,output), output)
        print('fresh W3 -> W4 PASS:', function)
        # Same actual producer envelope, remove its rows only in the temporary
        # copy. A consumer ignoring the override must not pass this control.
        wire['plugins'] = []
        capture.write_text(json.dumps(wire), encoding='utf-8')
        rc, output = consume()
        require(rc > 0 and re.search(r'FAIL!\s*:[^\n]*'+pattern,output), 'negative control failed to prove runtime input consumption: '+output)
        print('empty-catalog control: consumer rejected as expected')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--deps', nargs=2, type=Path, metavar=('QT_BUILD','PLATFORM_BUILD'), help='Linux/Ninja compiler dependency evidence')
    p.add_argument('--live-ui', nargs=2, metavar=('QT_BUILD','QTEST_FUNCTION'), help='fresh loopback W3 producer -> W4 production reader')
    args=p.parse_args()
    if args.deps: check_deps(*args.deps)
    if args.live_ui: live_ui(Path(args.live_ui[0]).resolve(),args.live_ui[1])
    if not args.deps and not args.live_ui: audit_ledger()


if __name__=='__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, StopIteration, subprocess.SubprocessError) as err:
        sys.exit(f'contract verification failed: {err}')
