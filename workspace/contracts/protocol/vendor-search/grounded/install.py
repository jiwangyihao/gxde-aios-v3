"""Install the opt-in Cordis providers beside a managed Host. No network or profile writes."""
import argparse
import json
from pathlib import Path
import shutil

HERE = Path(__file__).resolve().parent
FILES = ('index.mjs', 'shared.mjs', 'google.mjs', 'dashscope.mjs')
PEERS = {'@deepseek-ai/dsh-web': '0.2.2-rc.1', '@deepseek-ai/dsh-session': '0.2.2-rc.1',
         '@deepseek-ai/dsh-credentials': '0.2.2-rc.1', '@deepseek-ai/dsh-llm': '0.2.2-rc.1',
         '@deepseek-ai/schemastery': '3.19.0', '@google/genai': '3.6.1', 'openai': '7.59.0'}


def install(host, target):
    host, target = host.resolve(strict=True), target.resolve()
    if target.is_relative_to(host) or target.is_relative_to(HERE):
        raise ValueError('Use an empty new directory outside the Host and provider sources')
    manifest = json.loads((host / 'gxde-host-runtime.json').read_bytes())
    if manifest['schemaVersion'] != 1 or manifest['versions']['@deepseek-ai/dsh'] != '0.2.2-rc.1':
        raise ValueError('Incompatible Host')
    dependencies = {}
    for name, version in PEERS.items():
        directory = (host / 'node_modules' / name).resolve(strict=True)
        if not directory.is_relative_to(host):
            raise ValueError('Dependency outside Host')
        package = json.loads((directory / 'package.json').read_bytes())
        if (package['name'], package['version']) != (name, version):
            raise ValueError('Incompatible Host dependency: ' + name)
        dependencies[name] = directory
    target.mkdir(mode=0o700)
    try:
        for name in FILES:
            shutil.copyfile(HERE / name, target / name)
        for name, directory in dependencies.items():
            link = target / 'node_modules' / name
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(directory, target_is_directory=True)
        # This is registration only, never a default-provider or credential change.
        entry = {'id': 'gxde-grounded-web', 'name': str(target / 'index.mjs'), 'config': {
            'google': {'baseURL': 'https://generativelanguage.googleapis.com',
                       'model': 'gemini-2.5-flash', 'apiKeyEnv': 'GXDE_GOOGLE_SEARCH_KEY'},
            'dashscope': {'baseURL': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
                          'model': 'qwen3.8-flash', 'apiKeyEnv': 'GXDE_DASHSCOPE_SEARCH_KEY'}}}
        patch = target / 'grounded.patch.json'
        patch.write_text(json.dumps([{'insert': [entry]}], indent=2) + '\n', encoding='utf-8')
        return patch
    except BaseException:
        shutil.rmtree(target)
        raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('host', type=Path)
    parser.add_argument('target', type=Path)
    args = parser.parse_args()
    print(install(args.host, args.target))
