// Display strings only, applied to the exact 0.20.2 tree pinned by terminal-release.
// Preserve provider/skin IDs, theme selection, input handlers and the renderer itself.
// Offsets refer to the publisher's compiled modules, not to a user's installation.
export const presentation = new Map([
  ['lib/types/branding.js', {
    sha256: '90a8495f35a7c81b4069fc64aefdd4b1398e864cee44c5079a28d8560ce6170f',
    lines: {
      56: "    deepseek: Object.freeze({ top: 'AIOS', bottom: 'SHELL', plain: 'GXDE AIOS' }),",
      57: "    claude: Object.freeze({ top: 'AIOS', bottom: 'SHELL', plain: 'GXDE AIOS' }),",
      58: "    codex: Object.freeze({ top: 'AIOS', bottom: 'SHELL', plain: 'GXDE AIOS' }),",
      101: "    codex: Object.freeze({ zh: '芽灯 · 终端工作区', en: 'Sproutlight · Terminal workspace' }),",
      102: "    claude: Object.freeze({ zh: '暖铃 · 终端工作区', en: 'Bellbud · Terminal workspace' }),",
      107: "    { value: 'deepseek', label: 'Mist blue', descriptions: { zh: '雾蓝' } },",
      108: "    { value: 'claude', label: 'Bellbud (orange)', descriptions: { zh: '暖铃（橙）' } },",
      109: "    { value: 'codex', label: 'Sproutlight (lavender)', descriptions: { zh: '芽灯（薰衣草紫）' } },",
    },
  }],
  ['lib/types/components/splashFonts.js', {
    sha256: '404bb4f0d3a31f5b620d54c9e2056830d3fec6e467fb0f623979efd73346c630',
    lines: {
      254: "const TOP_WORD = 'AIOS';",
      255: "const BOTTOM_WORD = 'SHELL';",
    },
  }],
  ['lib/types/i18n.js', {
    sha256: '2aaf49fab1abf7791b9137c8552361e11c608187386fbda06c8b6f4e1d58a1f5',
    lines: {
      981: "    'logo-tagline': { zh: 'GXDE AIOS 终端工作区', en: 'GXDE AIOS terminal workspace' },",
    },
  }],
  ['lib/types/settings/definitions.js', {
    sha256: 'fe87c92042504cc3cde4b48145e23314cce281cec3fcb54c27d30b89b992fffc',
    lines: {
      45: "        hint: 'Changes the companion panel immediately. Mist blue also shows this companion in the header. Choose Whale there to use the Star Skiff portrait instead.',",
      46: "        hintDescriptions: { zh: '立即切换伙伴面板中的动画。雾蓝主题的标题也会跟随此设置；选择像素鲸鱼后可切换为星梭立绘。' },",
      49: "            { value: 'deepy', label: 'Sproutlight', descriptions: { zh: '芽灯' } },",
      50: "            { value: 'whaleGirl', label: 'Star Skiff', descriptions: { zh: '星梭' } },",
      542: "        hint: 'Show companion art or a portrait in the header. Turn off for a text-only header.',",
      543: "        hintDescriptions: { zh: '在标题显示伙伴动画或立绘。关闭则仅显示文字。' },",
      547: "        label: 'Star Skiff portrait',",
      548: "        descriptions: { zh: '星梭立绘' },",
      550: "        hint: 'In Mist blue, choose Whale and enable this to show Star Skiff. The other themes use Bellbud and Sproutlight. Terminals without image support use character art.',",
      551: "        hintDescriptions: { zh: '雾蓝主题选像素鲸鱼后开启此项，可显示星梭。其他两个主题分别显示暖铃和芽灯。不支持图像的终端使用字符画。' },",
      556: "        descriptions: { zh: '像素鲸鱼闲置动画（欢迎期）' },",
      559: "        hintDescriptions: { zh: '像素鲸鱼会在欢迎页休息，点击可唤醒。开始第一个任务后定格为静态标准帧。' },",
    },
  }],
  ['lib/types/components/sidePanel/companion/skins.js', {
    sha256: '77b4e0c5640b51babf5de4b67c130ee3876117c6413bff3cfbfd182ba3f2b2fe',
    lines: {
      25: "    title: 'Sproutlight',",
      177: "    title: 'Star Skiff',",
    },
  }],
]);
