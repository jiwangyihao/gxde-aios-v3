"""Run a correct and a deliberately wrong tool-card expectation through the packaged F094 Host.

Pass an extracted kit plus two owned fixture files (the positives and negatives may be historical).
The provider input is identical for the first case: only its expected source order may differ.
"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess


def require(ok, message):
    if not ok:
        raise ValueError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('host', 'new_output', 'positive', 'negative'):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    suite = Path(__file__).resolve().parent
    host = args.host.resolve(strict=True)
    out = args.new_output.resolve()
    require(not any(out.is_relative_to(p) for p in (suite, host)), 'Output must be outside the kit and Host')
    good, bad = (json.loads(p.read_bytes())['cases'] for p in (args.positive, args.negative))
    first = good[0]
    require(first['id'] == bad[0]['id'] and first['response'] == bad[0]['response'], 'Controls must share their first response')
    a, b = (record['expected']['sources'] for record in (first, bad[0]))
    require(len(a) >= 2 and b == a[::-1] and a != b, 'Negative control must reverse the expected sources')
    out.mkdir(mode=0o700)
    for name, fixture, positive in [('positive', args.positive, True), ('negative', args.negative, False)]:
        copy = out / (name + '-kit')
        shutil.copytree(suite, copy)
        shutil.copyfile(fixture, copy / 'perplexity/fixtures.json')
        evidence = out / name
        run = subprocess.run(['sh', str(copy / 'run.sh'), str(host), str(evidence), 'F094'], check=False)
        codes = [int((evidence / f).read_text()) for f in ('F094.node.exit', 'F094.exit', 'run.exit')]
        require(codes == [run.returncode] * 3 and (run.returncode == 0 if positive else run.returncode > 0),
                'Node, stage, shell receipt and actual invoking process must agree')
        report = json.loads((evidence / 'F094.json').read_bytes())
        require(report['hostStopped'] is True and report['receiversClosed'] is True, 'Cleanup was not observed')
        if positive:
            require(report['checksComplete'] is True and not report.get('failure') and
                    [c['query'] for c in report['calls']] == [r['id'] for r in good], 'Positive control was incomplete')
        else:
            require(report.get('failure') == {'check': first['id']} and not report.get('checksComplete') and not report['calls'] and
                    not report['unexpected'] and report['modelStreams'] == 0 and
                    report['afterShutdown'] == {'perplexity': 1, 'exa': 0, 'other': 0}, 'Wrong-order assertion was not the failure')
        (evidence / 'invocation.exit').write_text(str(run.returncode) + '\n')
        print(f'{name}: node/stage/outer/invocation = {codes + [run.returncode]}')


if __name__ == '__main__':
    main()
