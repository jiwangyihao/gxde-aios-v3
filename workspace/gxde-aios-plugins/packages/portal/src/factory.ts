import { extname } from 'node:path';
import { createRequire } from 'node:module';
import { inlineTextByteLimit, isInlineTextMime } from './selected-file.js';
import { PortalError } from './types.js';
import { fileTypeForExtension, inspectLink } from './link-info.js';
import type { ComposerAction, FactoryAction, FactoryResult, StagedItem } from './types.js';

let wordSegmenter: Intl.Segmenter | undefined;

/** Exclude ICU's non-word breaks; retain offsets in the original UTF-16 string without normalization. */
export function segmentWords(text: string): Extract<FactoryResult, {kind: 'word-segments'}> {
  if (!wordSegmenter) {
    if (typeof Intl === 'undefined' || typeof Intl.Segmenter !== 'function' || !Intl.Segmenter.supportedLocalesOf('zh').length) {
      throw new PortalError('unavailable', 'Chinese ICU word segmentation is unavailable.');
    }
    wordSegmenter = new Intl.Segmenter('zh', {granularity: 'word'});
  }
  const result: Extract<FactoryResult, {kind: 'word-segments'}> = {kind: 'word-segments', unit: 'utf16', words: []};
  for (const {index, segment, isWordLike} of wordSegmenter.segment(text)) {
    if (isWordLike) result.words.push({text: segment, start: index, end: index + segment.length});
  }
  return result;
}


// Same installed MIME database as the DSH host. Do not sniff arbitrary UTF-8 bytes as plain text.
const { lookup, extensions: registeredExtensions } = createRequire(import.meta.url)('mime-types') as {
  lookup(path: string): string | false; extensions: Readonly<Record<string, readonly string[] | undefined>>;
};
// Native DSH's accepted inline image media types, see session_api.dart:33-51.
export const inlineImageTypes: Readonly<Record<string, true>> = {
  'image/png': true, 'image/jpeg': true, 'image/webp': true, 'image/gif': true,
};
export const imageByteLimit = 20 * 1024 * 1024;

const extensions: Readonly<Record<string, string>> = {
  '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp',
  '.svg': 'image/svg+xml', '.bmp': 'image/bmp', '.tif': 'image/tiff', '.tiff': 'image/tiff',
  '.txt': 'text/plain', '.md': 'text/markdown', '.json': 'application/json', '.pdf': 'application/pdf',
  '.yaml': 'application/x-yaml', '.yml': 'application/x-yaml',
  '.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.ogg': 'audio/ogg', '.mp4': 'video/mp4', '.webm': 'video/webm',
};
const localTypes = new Set(Object.values(extensions));

/** Octet-stream is deliberately opaque, even if its name, legacy kind or printable bytes suggest otherwise. */
function hasFactoryType(mediaType: string): boolean {
  if (mediaType === 'application/octet-stream') return false;
  if (localTypes.has(mediaType)) return true;
  const suffixes = registeredExtensions[mediaType];
  return !!suffixes && (isInlineTextMime(mediaType) || suffixes.some(suffix => fileTypeForExtension(suffix) !== 'unknown'));
}

const imageSignatures = [
  { mediaType: 'image/png', bytes: [137, 80, 78, 71, 13, 10, 26, 10] },
  { mediaType: 'image/jpeg', bytes: [255, 216, 255] },
  { mediaType: 'image/gif', bytes: [71, 73, 70, 56] },
  { mediaType: 'image/bmp', bytes: [66, 77] },
  { mediaType: 'image/tiff', bytes: [73, 73, 42, 0] },
  { mediaType: 'image/tiff', bytes: [77, 77, 0, 42] },
] as const;

export function mediaTypeFor(path: string, bytes?: Uint8Array): string {
  if (bytes) {
    for (const signature of imageSignatures) {
      if (signature.bytes.every((value, index) => bytes[index] === value)) return signature.mediaType;
    }
    if (bytes[0] === 82 && bytes[1] === 73 && bytes[2] === 70 && bytes[3] === 70
      && bytes[8] === 87 && bytes[9] === 69 && bytes[10] === 66 && bytes[11] === 80) return 'image/webp';
  }
  const known=extensions[extname(path).toLowerCase()];
  if(known) return known;
  const reported=lookup(path);
  return reported && hasFactoryType(reported) ? reported : 'application/octet-stream';
}


// Return source spelling, not URL.href. CJK punctuation adjacent to a URL is a prose boundary.
const linkCandidates = /(?:https?:\/\/|www\.)[^\s<>"'，。；：！？（）【】《》]+|(?<![\w.%+-])[\w.%+-]+@[\w.-]+\.[a-z]{2,}/giu;

function* linksIn(text: string): Generator<string> {
  for (const [raw] of text.matchAll(linkCandidates)) {
    const trimmed = raw.replace(/[.,;:!?]+$/u, '');
    let end = trimmed.length;
    // Drop unmatched prose closers, not balanced path parentheses or IPv6 brackets.
    if (/[)\]}]$/u.test(trimmed)) {
      const brackets = '()[]{}', excess = [0, 0, 0];
      for (const ch of trimmed) {
        const n = brackets.indexOf(ch);
        if (n >= 0) excess[n >> 1] = excess[n >> 1]! + (n % 2 ? 1 : -1);
      }
      while (end) {
        const ch = trimmed[end - 1]!, n = ')]}'.indexOf(ch);
        if (n >= 0 && excess[n]! > 0) excess[n] = excess[n]! - 1;
        else if (!'.,;:!?'.includes(ch)) break;
        --end;
      }
    }
    const value = trimmed.slice(0, end);
    if (/^https?:\/\//iu.test(raw) && !URL.canParse(value)) continue;
    if (/^www\./iu.test(raw) && (!value.slice(4) || !URL.canParse('http://' + value))) continue;
    yield value;
  }
}

export function extractLinks(text: string): string[] {
  return [...new Set(linksIn(text))];
}

export function promptFor(action: ComposerAction): string {
  // gxde-ai-see src/ui/portalpanel.cpp:1222-1239. Unlike the legacy UI, no truncation.
  switch (action) {
    case 'ask': return '';
    case 'translate': return '请把下面的内容翻译成中文（如果原文是中文，就翻译成英文），保留原有格式。';
    case 'ocr': return '请提取这个图片附件中的文字，按原样输出。';
    case 'describe': return '请描述这个附件的内容。';
    default: throw new PortalError('invalid', 'Unknown composer action.');
  }
}

export function actionsFor(item: StagedItem, link = item.kind === 'text' ? inspectLink(item.text!) : null): FactoryAction[] {
  // Structured, non-executing counterparts of See src/factory/factoryactions.cpp:69-154.
  // Match the desktop's readable-file policy, not the narrower inline-chat byte limit.
  // A local reference remains opaque here; only the current desktop can validate its signature and target.
  const speechFile = item.kind === 'file' && (item.mediaType.startsWith('text/') || item.mediaType === 'application/json'
    || item.mediaType === 'application/vnd.gxde.portal-local-reference+json');
  if (item.kind !== 'text' && !hasFactoryType(item.mediaType)) {
    const actions: FactoryAction[] = [
      { id: 'inspect_file', label: '查看文件信息', kind: 'local' },
      { id: 'save_as', label: '另存为', kind: 'host' },
    ];
    if (speechFile) actions.push({ id: 'speak', label: '朗读', kind: 'host' });
    return actions;
  }
  const actions: FactoryAction[] = [{ id: 'ask', label: '问小埃', kind: 'composer' }];
  if (item.kind === 'text') {
    actions.push({ id: 'translate', label: '翻译', kind: 'composer' }, { id: 'copy', label: '复制', kind: 'host' }, { id: 'speak', label: '朗读', kind: 'host' });
    actions.push({ id: 'segment', label: '分词', kind: 'local' });
    if (!linksIn(item.text!).next().done) actions.push({ id: 'extract_links', label: '提取链接', kind: 'local' });
    if (link) actions.push({ id: 'inspect_link', label: '查看链接信息', kind: 'local' });
    if (link?.decodedUrl) actions.push({ id: 'decode', label: '查看真实地址', kind: 'local' }, { id: 'copy_decoded', label: '复制真实地址', kind: 'host' });
    if (link?.webUrl) actions.push(
      { id: 'open_browser', label: '浏览器打开', kind: 'host' },
      { id: 'download', label: '下载', kind: 'host' },
      { id: 'save_as', label: '另存为', kind: 'host' },
      { id: 'copy_markdown', label: '复制 Markdown 链接', kind: 'host' },
    );
  } else {
    actions.push({ id: 'open', label: '打开', kind: 'host' }, { id: 'save_as', label: '另存为', kind: 'host' });
    if (speechFile) actions.push({ id: 'speak', label: '朗读', kind: 'host' });
    if (item.sourcePath) actions.push({ id: 'copy_path', label: '复制原始路径', kind: 'host' });
    if (item.kind === 'image') actions.push(
      { id: 'ocr', label: '提取文字', kind: 'composer' },
      { id: 'describe', label: '生成描述', kind: 'composer' },
      { id: 'preview', label: '预览图片', kind: 'host' },
      { id: 'save_image', label: '保存原图', kind: 'host' },
    );
    if (Object.hasOwn(inlineImageTypes, item.mediaType)) actions.push({ id: 'extract_color', label: '提取主色', kind: 'local' });
    if (item.kind === 'file' && isInlineTextMime(item.mediaType) && item.blob!.byteLength <= inlineTextByteLimit) {
      actions.push({ id: 'extract_links', label: '提取链接', kind: 'local' });
      actions.push({ id: 'segment', label: '分词', kind: 'local' });
    }
    if (/^(audio|video)\//.test(item.mediaType)) actions.push({ id: 'play', label: '播放', kind: 'host' });
  }
  actions.push({ id: 'copy_name', label: '复制名称', kind: 'host' }, { id: 'todo', label: '添加到待办', kind: 'host' });
  return actions;
}
