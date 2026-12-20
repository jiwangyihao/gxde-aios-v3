#!/usr/bin/env python3
"""Phase 0 consumer checks. Run from any directory; no registry install or public server."""
import argparse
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


def audit_ledger():
    version = load(ROOT / 'contract.json')['version']
    ledger = load(ROOT / 'COVERAGE_MATRIX.json')
    require(ledger['contract_version'] == version == 1, 'contract major mismatch')
    from progress_readme import END, README, START, render, summarize, summarize_review

    features = ledger['features']
    ids = [f['id'] for f in features]
    require(ids == [f'F{i:03d}' for i in range(1, 146)], 'feature IDs missing or duplicated')
    coverage, groups, total, cancelled = summarize(features)
    require(cancelled == ledger['architecture']['cancelled_ids'] == ['F111'], 'cancelled feature drift')
    require(total['total'] == ledger['architecture']['active_scope_items'] == 144, 'wrong active scope')
    require(coverage == ledger['coverage'] and total == ledger['progress']['totals']
            and groups == ledger['progress']['by_disposition'], 'stale coverage summaries')
    for feature in features:
        key, progress = feature['id'], feature['progress']
        require((PROJECT / feature['responsible_repo']).is_dir() and progress['acceptance'], f'{key} missing owner/acceptance')
        closed = progress['device'] or progress['isolated']
        require(closed == progress['closed'] == (feature['status'] == 'passed'), f'{key} inconsistent verdict')
        require(progress['remaining'] == int(not closed and key not in cancelled), f'{key} inconsistent remainder')
        if closed:
            require(progress['evidence'] and key not in cancelled, f'{key} missing evidence or cancelled')
    require([n['id'] for n in ledger['new_capabilities']] == [f'N{i:02d}' for i in range(1, 9)], 'new capability IDs')
    table = README.read_text(encoding='utf-8').partition(START)[2].partition(END)
    review = summarize_review(ledger)
    require(table[1] and table[0].strip() == render(coverage, groups, total, cancelled, review), 'stale README progress')
    print(f"本轮实机 {review['device']}/{review['denominator']}，仅隔离 {review['isolated_count']}，未过 {review['remaining']}")
    print(f"历史实机 {coverage['fraction']}，仅隔离 {total['isolated_only']}，未过 {total['remaining']}")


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
