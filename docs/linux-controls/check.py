#!/usr/bin/env python3
"""Read-only Linux control inventory check. No application, QML plugin or network is started."""
import argparse
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from xml.etree import ElementTree as ET

BASE = 'b4baf9b660f2ae14c78657034b28ba4e930376cc'
INTEGRATED = '4fb316d2002aba635814231ecf4d095a61327949'
BLOB_URL = 'https://github.com/jiwangyihao/gxde-aios-v3/blob/'
SDK = 'c69c9a0e4ac39a3521f990e241ef0cd4adf71623'
BERNESE = 'dd60c1188281a88333e26158e75cb26ce12d376a'
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DESKTOP = 'workspace/gxde-aios-desktop/'
QML = DESKTOP + 'qml/'
GX7 = 'workspace/gxde-aios-platform/gxtk7-cross/gx7/'
URI = 'QtQuick.Controls.Gxde'
FILES = {
    'shell.md': 'Main ActionIconButton AppGlyph LiveComboBox SurfaceCard WorkbenchDialog',
    'chat.md': 'AttachmentPreviewDialog ChatAccountingDialog ChatAppearanceDialog ChatAttachmentChip ChatCodeBlock ChatComposer ChatDraft ChatMarkdown ChatMarkdownBody ChatMessage ChatNavigation ChatQuestion ChatQueue ChatRequestCard ChatSessionFilter ChatSessionInfo ChatTranscript ChatWorkspace DraftDestinationDialog MessageVersionsDialog',
    'settings-extensions.md': 'AboutDialog ConnectionProxyPage DataDirectoryPage ExtensionSlot KitChart KitNode KitPanel KitSettings KitView LegacyHistoryDialog MascotHost MascotLicenseDialog ModelRequestSettingsPage PreferenceMigrationDialog RemotePanel WorkbenchSettings',
    'portal-todo.md': 'DeskActionTile DeskItemCard DeskItemTile DeskWindowTarget PortalAutoPopupSwitch PortalSpeechDialog PortalWindow TodoWindow WindowJumpGrid',
}
PAGE = {name: page for page, names in FILES.items() for name in names.split()}
STAGES = {'shell.md': 'SH', 'chat.md': 'CH', 'settings-extensions.md': 'SE', 'portal-todo.md': 'PT', 'linux-native.md': 'LX'}
# Separate actual object declarations, interaction primitives and nonvisual data.
QT = {}
for _module, _kind, _names in [
    ('QtQuick.Controls', '未限定的可见控件；非 GX 显式实例', 'Control ScrollView SplitView'),
    ('QtQuick.Controls', '分组逻辑，不画按钮', 'ButtonGroup'),
    ('QtQuick', '可见文本/选择原语，非 GX 文本控件', 'TextEdit'),
    ('QtQuick', '图形/内容原语', 'Canvas Image Rectangle'),
    ('QtQuick.Shapes', '绘图原语', 'Shape ShapePath PathSvg'),
    ('QtQuick', '布局/几何/焦点原语', 'Item Column Flow FocusScope Translate'),
    ('QtQuick.Layouts', '布局，不是可操作控件', 'ColumnLayout RowLayout GridLayout StackLayout'),
    ('QtQuick', '滚动/列表/指针/键盘交互原语', 'Flickable GridView ListView DragHandler DropArea HoverHandler MouseArea TapHandler WheelHandler Shortcut'),
    ('QtQuick', '装配、动画或测量，不独立绘制控件', 'Behavior Loader Repeater NumberAnimation FontMetrics'),
    ('QtQml', '组件工厂/绑定/信号/时钟/状态，不是控件', 'Binding Connections QtObject Timer Component'),
    ('QtQml.Models', '模型或实例化，不是按钮/列表表面', 'DelegateModel FunctionFilter Instantiator RoleSorter SortFilterProxyModel'),
    ('QtQuick', '输入校验器，无独立界面', 'RegularExpressionValidator'),
]:
    QT.update({n: (_module, _kind) for n in _names.split()})


def require(ok, message):
    if not ok:
        raise ValueError(message)


def git(*args):
    return subprocess.check_output(['git', '--no-replace-objects', '-C', str(ROOT), *args], text=True)


class Source:
    def __init__(self, revision):
        self.revision = revision  # None means the current checkout.

    @lru_cache(maxsize=None)
    def text(self, path):
        return (ROOT / path).read_text(encoding='utf-8') if self.revision is None else git('show', self.revision + ':' + path)

    def qml_paths(self):
        if self.revision is None:
            return {p.relative_to(ROOT / QML).as_posix() for p in (ROOT / QML).rglob('*.qml')}
        return {p[len(QML):] for p in git('ls-tree', '-r', '--name-only', self.revision, '--', QML).splitlines() if p.endswith('.qml')}


def packaged(src):
    cm = re.sub(r'#[^\n]*', '', src.text(QML + 'CMakeLists.txt'))
    module = re.search(r'qt_add_qml_module\(gxde_ui\s+STATIC\s+URI\s+Gxde\.Desktop\b[\s\S]*?\bQML_FILES\s+(.*?)\)', cm, re.S)
    require(module, 'Gxde.Desktop QML_FILES registration changed: review the installed resource set')
    variants = defaultdict(list)
    for cutoff, section in re.findall(r'if\(Qt6_VERSION VERSION_LESS ([\d.]+)\)(.*?)endif\(\)', cm[:module.start()], re.S):
        key, file = re.search(r'set\((\w+)\s+([\w/]+\.qml)\)', section).groups()
        alias = re.search(r'QT_RESOURCE_ALIAS\s+([\w]+\.qml)\)', section).group(1)
        require(Path(file).name == alias, 'Changed resource identity: ' + file)
        variants[key].append((tuple(map(int, cutoff.split('.'))), file))
    defaults = dict(re.findall(r'^set\((\w+)\s+(\w+\.qml)\)', cm[:module.start()], re.M))
    versions = sorted({(6, 8, 2)} | {limit for choices in variants.values() for limit, _ in choices})
    builds = {}
    for version in versions:
        files = {}
        for name in module[1].split():
            var = re.fullmatch(r'\$\{(\w+)\}', name)
            if var:
                k = var[1]; default = defaults[k]
                choices = [f for lim, f in variants[k] if version < lim]
                require(len(choices) <= 1, 'Overlapping variants: ' + k)
                files[Path(default).stem] = choices[0] if choices else default
            elif name.endswith('.qml'):
                files[Path(name).stem] = name
            else:
                require(name.endswith('.js'), 'Unclassified CMake QML resource: ' + name)
                src.text(QML + name)
        builds[version] = files
    inputs = set().union(*(set(v.values()) for v in builds.values()))
    require(inputs == src.qml_paths(), 'Missing/unpackaged QML (review, do not blindly count): ' + str(sorted(inputs ^ src.qml_paths())))
    logical = {Path(f).stem for f in inputs}
    require(logical == set(PAGE), 'Human surface mapping differs: ' + str(sorted(logical ^ set(PAGE))))
    return builds, sorted(inputs)


def qid(node):
    return '.'.join(n.attrib['name'] for n in node.iter('UiQualifiedId'))


def location(node):
    return int(re.search(r'\bl:(\d+)', node.attrib['identifierToken'])[1])


def extract(dom, path):
    r = subprocess.run([dom, '--dump-ast', '-D', 'none', str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
    require(r.returncode == 0, path.name + ': Qt QML parse failed')
    t = ET.fromstring(r.stdout)
    imports, inline, objects, edges, dynamic, attached = {}, {}, [], set(), defaultdict(list), defaultdict(list)
    for n in t.iter():
        ids = n.findall('Node/UiQualifiedId') if n.tag.startswith('Ui') else ()
        if n.tag == 'UiImport' and ids and n.get('importId'):
            imports[n.attrib['importId']] = qid(ids[0])
        elif n.tag == 'UiInlineComponent':
            base = n.find('Node/UiObjectDefinition/Node/UiQualifiedId')
            inline[n.attrib['name']] = (qid(base), location(base))
        elif n.tag in ('UiObjectDefinition', 'UiObjectBinding'):
            typ = qid(ids[-1]); line = location(ids[-1])
            if typ[0].isupper():  # anchors { ... } is a grouped property, not an instance.
                objects.append((typ, line))
            if typ in PAGE:
                edges.add(typ)
        if n.tag in ('UiScriptBinding', 'UiObjectBinding') and ids:
            prop = qid(ids[0]); start = location(ids[0])
            if prop == 'sourceComponent':
                dynamic['sourceComponent'].append(start)
            if '.' in prop and prop[0].isupper():
                attached[prop.split('.')[0]].append(start)
        if n.tag == 'CallExpression':
            target = n.find('Node/*'); name = target.get('name') if target is not None else None
            if name in ('setSource', 'createObject', 'createComponent', 'createQmlObject', 'incubateObject'):
                dynamic[name].append(location(target))
                if name in ('setSource', 'createComponent', 'createQmlObject'):
                    paths = [v.get('value', '') for v in n.iter('StringLiteral') if v.get('value', '').endswith('.qml')]
                    require(len(paths) == 1 and Path(paths[0]).stem in PAGE, path.name + ': unresolved dynamic QML; trace its provider')
                    edges.add(Path(paths[0]).stem)
    require(objects, path.name + ': empty Qt AST')
    return imports, inline, objects, edges, dynamic, attached


def link(f, n, label=None):
    return f'[{label or n}](../../{QML}{f}#L{n})'


def generate(src, dom):
    builds, inputs = packaged(src)
    upstream = json.loads(src.text(GX7 + 'tests/upstream-inventory.json'))
    pins = json.loads(src.text(GX7 + 'sources.json'))
    require(upstream['commit'] == pins['GXTK7']['commit'] == SDK and pins['gxde-bernese']['commit'] == BERNESE, 'SDK pin changed: review actual exports')
    sdk = {v['name']: v['file'] for v in upstream['qmlTypes'] if not v['internal']}
    native = set(re.findall(r'QML_NAMED_ELEMENT\((\w+)\)', src.text(DESKTOP + 'app/NativeTypes.h')))
    with tempfile.TemporaryDirectory() as tmp:
        forms = {}
        for f in inputs:
            path = Path(tmp) / f; path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(src.text(QML + f), encoding='utf-8'); forms[f] = extract(dom, path)
    callers = defaultdict(set)
    for v, physical in builds.items():
        seen, work = set(), ['Main']
        while work:
            parent = work.pop()
            if parent in seen:
                continue
            seen.add(parent)
            f = physical[parent]
            for dep in forms[f][3]:
                callers[physical[dep]].add(parent)
                if dep not in seen:
                    work.append(dep)
        require(seen == set(physical), 'Resource not traced from Main on Qt ' + str(v) + ': ' + str(sorted(set(physical) - seen)))
    def origin(typ, f, trail=()):
        require(typ not in trail, 'Cyclic local base: ' + typ)
        aliases, inline = forms[f][:2]
        if '.' in typ:
            prefix, n = typ.split('.', 1); module = aliases.get(prefix)
            if module == URI:
                require(n in sdk, 'Not a public GXTK7 QML export: ' + typ)
                return f'[GXTK7 `{n}`](https://github.com/GXDE-OS/GXTK7/blob/{SDK}/src/style/qml/gxde/{sdk[n]})'
            require((module, n) == ('QtCore', 'Settings'), f'{f}: unresolved qualified object {typ}')
            return 'QtCore.Settings · 窗口偏好，非视觉'
        if typ in inline:
            base, ln = inline[typ]; return link(f, ln, '内联 ' + typ) + ' → ' + origin(base, f, trail+(typ,))
        if typ in PAGE:
            choices = sorted({form[typ] for form in builds.values()}); roots = []
            for file in choices:
                base, ln = forms[file][2][0]
                roots.append(link(file, ln, file) + ' → ' + origin(base, file, trail+(typ,)))
            return ' / '.join(roots)
        if typ in native:
            return '[Gxde.Native 注册](../../' + DESKTOP + 'app/NativeTypes.h) · 应用 C++ 对象，不是 GX 控件'
        require(typ in QT, f'{f}: unknown control/primitive {typ}; assign its real module and surface')
        module, role = QT[typ]
        return module + ' · ' + role
    output = ['# 打包 QML：逐声明来源索引', '', '[用户入口与证据口径](README.md) · 由 `check.py --print-index` 生成。每个行号是一处语法声明，不是一个用户操作、窗口或通过项。同一行上的多个同型声明保留多个行号。`Component`/委托仅在实例化条件满足时显示。', '', 'Qt 版本列给出从该版本起的每个打包区间下界；若多个区间列出同一文件，它只是一份实现。附着属性只记录绑定的行号，不计为控件；`Popup.Item`、`DialogButtonBox.Close`、`instanceof T.AbstractButton` 等枚举或类型引用不计入实例。正文链接在当前表对应文件，独立安全中心等 C++ 表面见 [LX](linux-native.md)。', '']
    for f in inputs:
        alias, inline, objects, _, dyn, attrs = forms[f]; root, root_line = objects[0]; name = Path(f).stem
        versions = '、'.join('.'.join(map(str,v)) for v, mapping in builds.items() if mapping[name] == f)
        caller = '、'.join(sorted(callers[f])) if callers[f] else 'AppEnvironment::load → Main'
        output += ['## ' + f, '', f'[用户路径]({PAGE[name]}) · {link(f, root_line, "根 " + root)} · Qt 区间起点：{versions} · 直接调用组件：{caller}。', '']
        groups = defaultdict(list)
        for typ, ln in objects:
            groups[typ].append(ln)
        output += ['| 声明拼写 | 解引用后的来源/职责 | 源码行 |', '|---|---|---|']
        for typ, locs in sorted(groups.items()):
            output.append(f'| `{typ}` | {origin(typ, f)} | ' + '、'.join(link(f, n) for n in locs) + ' |')
        for title, items in [('动态入口（非独立控件）', dyn), ('附着绑定（非新建对象）', attrs)]:
            if items:
                output += ['', title + '：' + '；'.join(f'`{k}` ' + '、'.join(link(f, n) for n in sorted(set(locs))) for k, locs in sorted(items.items())) + '。']
        output += ['']
    return '\n'.join(output).replace('](../../workspace/', f']({BLOB_URL}{src.revision or INTEGRATED}/workspace/')


def check_components(operations):
    """Bind each recorded subcomponent to its user action and both exact source lines."""
    text = (HERE / 'todo-proxy-components.md').read_text(encoding='utf-8')
    versions = (BASE, '2d16c3567e6992ee19ea4c2f21eb71b1f40bb38c')
    operation_link = re.compile(r'\[([A-Z]{2}-\d+)\]\(([\w-]+\.md)\?plain=1#L(\d+)\)')
    code_link = re.compile(r'\[L(\d+)\]\(https://github\.com/jiwangyihao/gxde-aios-v3/blob/'
                           r'([0-9a-f]{40})/(workspace/[\w./-]+)#L(\d+)\)')
    seen, observed = set(), set()
    digest = hashlib.sha256()

    @lru_cache(maxsize=None)
    def source_lines(version, path):
        return git('show', version + ':' + path).splitlines()

    for row in text.splitlines():
        if not row.startswith('| ' + chr(96)):
            continue
        cols = [part.strip() for part in row.strip('|').split('|')]
        require(len(cols) == 7 and all(cols), 'Incomplete component row: ' + cols[0])
        key = cols[0].strip(chr(96))
        require(key not in seen, 'Duplicate component: ' + key)
        seen.add(key)
        target = operation_link.fullmatch(cols[1]); refs = code_link.findall(cols[4])
        require(target and operations.get(target[1]) == (target[2], int(target[3])), key + ': wrong user-operation link')
        require(len(refs) == 2 and tuple(r[1] for r in refs) == versions and refs[0][2] == refs[1][2],
                key + ': expected the same file at baseline and successor')
        snippets = []
        for label, version, path, line in refs:
            code = source_lines(version, path)
            require(label == line and 1 <= int(line) <= len(code), key + ': invalid code anchor')
            snippets.append(code[int(line) - 1].strip())
        record = [key, refs[0][2], refs[0][3], refs[1][3], *snippets]
        digest.update(('\t'.join(record) + '\n').encode())
        require(cols[6] in ('仅源码', '仅限后继 940×700 反馈帧'), key + ': unrecognized evidence status')
        if cols[6] != '仅源码':
            observed.add(key)
    seal = re.search(r'SHA-256）：\x60([0-9a-f]{64})\x60', text)
    require(len(seen) == 164 and seal and digest.hexdigest() == seal[1], 'Frozen two-version component references differ')
    require(observed == {'proxy.target', 'proxy.address', 'proxy.save', 'proxy.feedback'},
            'Scoped feedback results cannot be inherited by a different component')
    return len(seen)


# These roots own the installation, UI, interaction wiring or SDK inventory.
WATCH = (DESKTOP + 'CMakeLists.txt', DESKTOP + 'app', DESKTOP + 'src', DESKTOP + 'qml',
         DESKTOP + 'cmake', 'workspace/gxde-aios-platform/CMakeLists.txt',
         'workspace/gxde-aios-platform/dsh-computer-use-linux', 'workspace/gxde-aios-platform/portal-backend',
         'workspace/gxde-aios-platform/notifications', GX7 + 'sources.json', GX7 + 'tests/upstream-inventory.json')


def integration_delta(src, index):
    rev = [src.revision] if src.revision else []
    options = ['diff', '--no-ext-diff', '--no-textconv', '--no-renames']
    changed = git(*options, '--name-only', BASE, *rev, '--', *WATCH).splitlines()

    def anchor(version, path, start, count):
        size = int(count or 1)
        if not size:
            return '—'
        end = int(start) + size - 1
        region = 'L' + start if size == 1 else f'L{start}-L{end}'
        return f'[{region}]({BLOB_URL}{version}/{path}#{region})'

    lines = ['# Linux 集成版：生产源码差异', '',
             '[已观察的用户状态](README.md)。历史基线：' + BASE + '；集成提交：' + INTEGRATED + '。', '',
             '链接固定到产生差异的两个 Git 对象。— 表示该侧没有相应的行，不代表安装或视觉检查通过。',
             '以下命令重建集成版全部 QML 声明（含未改组件和资源替换），无需维护第二张重复的大表。', '',
             '    python3 docs/linux-controls/check.py --integrated --print-index', '',
             '完整集成版 QML 声明索引 SHA-256：' + hashlib.sha256(index.encode()).hexdigest() + '。', '']
    for path in changed:
        patch = git(*options, '--unified=0', BASE, *rev, '--', path)
        hunks = re.findall(r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@', patch, re.M)
        require(hunks, 'Not a textual source delta; review: ' + path)
        checksum = '已删除' if '\ndeleted file mode ' in patch else hashlib.sha256(src.text(path).encode()).hexdigest()
        lines += ['## ' + path, '', '集成源码 SHA-256（UTF-8 / LF）：' + checksum, '',
                  '| 历史源码行 | 集成源码行 |', '|---|---|']
        for left, removed, right, added in hunks:
            lines.append('| ' + anchor(BASE, path, left, removed) + ' | ' + anchor(INTEGRATED, path, right, added) + ' |')
        lines.append('')
    return '\n'.join(lines)


@lru_cache(maxsize=None)
def pinned_lines(revision, file):
    return git('show', revision + ':' + file).splitlines()


def check_pages():
    operations = {}
    pinned_link = re.compile(r'\]\(' + re.escape(BLOB_URL) + r'([0-9a-f]{40})/(workspace/[^)#\s]+)(?:#L(\d+)(?:-L?(\d+))?)?\)')
    for page, prefix in STAGES.items():
        text = (HERE / page).read_text(encoding='utf-8'); count = 0
        for number, line in enumerate(text.splitlines(), 1):
            match = re.match(r'^\|\s*(' + prefix + r'-\d+[a-z]?)\b', line)
            if not match:
                continue
            rid = match[1]; cols = [c.strip() for c in re.split(r'(?<!\\)\|', line.strip().strip('|'))]
            require(rid not in operations and len(cols) == 7 and all(cols), f'{page}: duplicate ID or incomplete seven columns: {rid}')
            require(any(m[1] == BASE and m[3] for m in pinned_link.finditer(cols[1])), f'{rid}: missing pinned production call site')
            operations[rid] = (page, number); count += 1
        require(count > 0, 'No auditable interaction rows: ' + page)
    for name in [*STAGES, 'README.md']:
        text = (HERE / name).read_text(encoding='utf-8')
        for m in pinned_link.finditer(text):
            code = pinned_lines(m[1], m[2])
            if m[3]:
                require(1 <= int(m[3]) <= int(m[4] or m[3]) <= len(code), f'{name}: invalid pinned source anchor')
        for url in re.findall(r'\]\((?!https?://|#)([^\s)]+)', text):
            raw, _, anchor = url.partition('#'); path = (HERE / raw).resolve(); relative = path.relative_to(ROOT).as_posix()
            require(path.is_file(), f'{name}: missing local link: {url}')
            if anchor.startswith('L'):
                m = re.fullmatch(r'L(\d+)(?:-L?(\d+))?', anchor)
                contents = path.read_text(encoding='utf-8')
                require(m and 1 <= int(m[1]) <= int(m[2] or m[1]) <= len(contents.splitlines()), f'{name}: bad source anchor {url}')
    return len(operations), check_components(operations)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    views = ap.add_mutually_exclusive_group()
    views.add_argument('--integrated', action='store_true', help='check the pinned integration tree')
    views.add_argument('--worktree', action='store_true', help='compare the actual checkout to the pinned integration')
    ap.add_argument('--qmldom', help='Qt 6 qmldom executable (or set QMLDOM)')
    output = ap.add_mutually_exclusive_group()
    output.add_argument('--print-index', action='store_true', help='print this view’s complete QML index')
    output.add_argument('--print-delta', action='store_true', help='print the integration delta without writing any files')
    args = ap.parse_args()
    dom = args.qmldom or os.environ.get('QMLDOM') or shutil.which('qmldom') or shutil.which('qmldom6') or '/usr/lib/qt6/bin/qmldom'
    compare = args.integrated or args.worktree or args.print_delta
    src = Source(None if args.worktree else INTEGRATED if compare else BASE)
    index = generate(src, dom)
    if args.print_index:
        sys.stdout.write(index); return
    report = integration_delta(src, index) if compare else index
    if args.print_delta:
        sys.stdout.write(report); return
    reference = 'integrated-sources.md' if compare else 'qml-objects.md'
    require((HERE / reference).read_text(encoding='utf-8') == report,
            reference + ': source inventory changed; review the affected operation and evidence, not only row counts')
    rows, components = check_pages()
    view = 'checkout vs ' + INTEGRATED if args.worktree else src.revision
    print(f'OK: {view}; QML declarations, dynamic sites, {rows} user rows, '
          f'{components} mapped components / {2 * components} pinned lines. No runtime or visual claim.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, ET.ParseError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
