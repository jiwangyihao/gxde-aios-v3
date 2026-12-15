const { open, realpath } = require('node:fs/promises');
const { constants } = require('node:fs');
const { isAbsolute, relative, resolve, sep } = require('node:path');

const maxBytes = 2 * 1024 * 1024;
const normalize = text => text.replaceAll('\r\n', '\n');

// The host resolves edit paths from its session cwd. Only preview regular local
// files under that same root; don't follow a substituted path during review.
async function snapshot(path) {
  if (await realpath(path) !== path) throw new Error('不能审批含有符号链接的路径。');
  const file = await open(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = await file.stat();
    if (!stat.isFile() || stat.size > maxBytes) throw new Error('只能预览不超过 2 MiB 的普通文本文件。');
    const bytes = await file.readFile();
    if (bytes.includes(0)) throw new Error('不能预览二进制文件。');
    return new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
  } finally {
    await file.close();
  }
}

async function previewEdit(root, input) {
  const { file_path: file, old_string, new_string, replace_all = false } = input;
  if (typeof file !== 'string' || !file.trim() || /[\x00-\x1f\x7f]/.test(file) ||
      typeof old_string !== 'string' || !old_string || typeof new_string !== 'string' ||
      typeof replace_all !== 'boolean' || input.sandbox_permissions !== 'workspace-write') {
    throw new Error('仅支持工作区内明确指定的文本替换。');
  }
  const path = resolve(root, file);
  const name = relative(root, path);
  if (!name || name === '..' || name.startsWith('..' + sep) || isAbsolute(name)) {
    throw new Error('编辑目标不在所选工作区内。');
  }
  const original = await snapshot(path);
  const before = normalize(original);
  const oldText = normalize(old_string), newText = normalize(new_string);
  // dsh-fs-local uses non-overlapping literal matches on LF text. Avoid
  // building a large replacement if a model proposes an oversized edit.
  let count = 0;
  for (let i = before.indexOf(oldText); i !== -1; i = before.indexOf(oldText, i + oldText.length)) count++;
  if (!count || (!replace_all && count !== 1) || oldText === newText) {
    throw new Error('文件与编辑提案不匹配，请重新读取后再编辑。');
  }
  if (Buffer.byteLength(before) + count * (Buffer.byteLength(newText) - Buffer.byteLength(oldText)) > maxBytes) {
    throw new Error('修改结果超过 2 MiB，无法完整预览。');
  }
  return { path, name, before, after: before.replaceAll(oldText, () => newText),
    unchanged: async () => await snapshot(path) === original };
}

module.exports = { previewEdit };
