const vscode = require('vscode');
const { randomUUID } = require('node:crypto');
const { realpath } = require('node:fs/promises');
const { join } = require('node:path');
const { ask } = require('./host.cjs');

const { commands, window, workspace, Uri } = vscode;
const scheme = 'gxde-review';

function activate(context) {
  const output = window.createOutputChannel('GXDE AIOS');
  const busy = window.createStatusBarItem('ask', vscode.StatusBarAlignment.Left);
  busy.name = 'GXDE AIOS';
  busy.text = '$(sync~spin) GXDE AIOS 正在处理提问';
  const previews = new Map();
  let current;
  context.subscriptions.push(output, busy, workspace.registerTextDocumentContentProvider(scheme, {
    provideTextDocumentContent(uri) { return previews.get(uri.toString()); },
  }), workspace.onDidChangeWorkspaceFolders(() => current?.abort()),
  { dispose: () => current?.abort() });

  async function review(folder, root, proposal, signal) {
    const target = Uri.file(join(folder.uri.fsPath, proposal.name));
    function checkTarget() {
      signal.throwIfAborted();
      if (!workspace.isTrusted || workspace.getWorkspaceFolder(target)?.uri.toString() !== folder.uri.toString()) {
        throw new Error('当前文件不属于所选工作区。');
      }
      if (workspace.textDocuments.some(doc => doc.uri.toString() === target.toString() && doc.isDirty)) {
        throw new Error('目标文件有未保存的修改，请先保存。');
      }
    }
    checkTarget();
    const key = randomUUID();
    const left = Uri.from({ scheme, path: `/原文/${key}/${proposal.name}` });
    const right = Uri.from({ scheme, path: `/提案/${key}/${proposal.name}` });
    previews.set(left.toString(), proposal.before);
    previews.set(right.toString(), proposal.after);
    try {
      await commands.executeCommand('vscode.diff', left, right,
        `GXDE AIOS · ${folder.name} · ${proposal.name}`, { preview: true });
      checkTarget();
      const allow = '仅允许一次';
      const decision = await window.showWarningMessage(`允许修改 ${proposal.name}？`,
        { modal: true, detail: `工作区：${folder.name}\n${root}\n仅应用当前差异，后续修改会再次询问。` },
        { title: '拒绝', isCloseAffordance: true }, { title: allow });
      if (decision?.title !== allow) return false;
      const tab = window.tabGroups.activeTabGroup.activeTab?.input;
      if (!(tab instanceof vscode.TabInputTextDiff) || tab.original.toString() !== left.toString() ||
          tab.modified.toString() !== right.toString() || await realpath(folder.uri.fsPath) !== root) return false;
      checkTarget();
      return true;
    } finally {
      previews.delete(left.toString());
      previews.delete(right.toString());
    }
  }

  context.subscriptions.push(commands.registerCommand('gxdeAIOS.ask', async () => {
    if (current) return;
    const controller = new AbortController();
    current = controller;
    try {
      await commands.executeCommand('setContext', 'gxdeAIOS.busy', true);
      busy.show();
      const folders = workspace.workspaceFolders;
      if (!workspace.isTrusted || !folders?.length || vscode.env.remoteName) {
        throw new Error('请先打开受信任的本机工作区。');
      }
      const folder = folders.length === 1 ? folders[0] : await window.showWorkspaceFolderPick({
        placeHolder: '选择本次提问和编辑所在的工作区',
      });
      if (!folder) return;
      if (folder.uri.scheme !== 'file') throw new Error('请选择本机文件夹。');
      const root = await realpath(folder.uri.fsPath);
      const prompt = await window.showInputBox({ title: `GXDE AIOS · ${folder.name}`,
        prompt: `工作区：${root}`, placeHolder: '输入问题或描述希望修改的文件' });
      if (!prompt?.trim() || controller.signal.aborted) return;
      const host = workspace.getConfiguration('gxdeAIOS').get('hostDirectory');
      output.appendLine(`\n工作区：${folder.name} · ${root}`);
      output.show(true);
      await window.withProgress({ location: vscode.ProgressLocation.Notification,
        title: `GXDE AIOS · ${folder.name}`, cancellable: true }, async (_, token) => {
        const cancel = token.onCancellationRequested(() => controller.abort());
        try {
          await ask({ host, root, prompt, signal: controller.signal,
            report: text => output.append(text),
            review: (proposal, signal) => review(folder, root, proposal, signal) });
        } finally { cancel.dispose(); }
      });
    } catch (error) {
      if (controller.signal.aborted) output.appendLine('已取消本次提问。');
      else void window.showErrorMessage(`GXDE AIOS：${error.message}`);
    } finally {
      current = undefined;
      await commands.executeCommand('setContext', 'gxdeAIOS.busy', false);
      if (!current) busy.hide();
    }
  }));
}

module.exports = { activate };
