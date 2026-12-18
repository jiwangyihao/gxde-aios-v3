import type { Context } from '@deepseek-ai/cordis';
import type { DshGoService, View, ViewChild } from '@dsh-go/plugin-kit';
import type { TodoService } from './index.js';
import { TodoError } from './user-state.js';

type NativeRequestAuthority = { readonly owner: boolean };
const ownerRequired = '仅主机所有者可查看或修改待办事项。';

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** Mount the native Settings declarative panel for durable user todos. */
export function mountTodoPanel(ctx: Context, service: TodoService): void {
  ctx.inject(['dshGo'], child => {
    const ui = (child as Context & { dshGo: DshGoService }).dshGo;
    if (ui.v !== 1) return;
    ui.panel('todo-overview', {
      async view(_scope, _caps, authority?: NativeRequestAuthority): Promise<View> {
        if (authority?.owner !== true) return { type: 'text', text: ownerRequired };
        const snap = await service.readUsers();
        const total = snap.items.length;
        const done = snap.items.filter(item => item.done).length;
        const pending = total - done;
        const children: ViewChild[] = [
          {
            type: 'row',
            children: [
              { type: 'metric', label: '待完成', value: String(pending) },
              { type: 'metric', label: '已完成', value: String(done) },
              { type: 'metric', label: '总计', value: String(total) },
            ],
          },
        ];
        if (total === 0) {
          children.push({ type: 'callout', tone: 'info', text: '当前没有待办事项。' });
        } else {
          children.push({
            type: 'list',
            items: snap.items.slice(0, 8).map(item => ({
              title: item.text.slice(0, 120),
              status: item.done ? '已完成' : '待完成',
              action: {
                id: 'toggle-todo',
                args: { id: item.id, expectedRevision: item.revision, done: !item.done },
              },
            })),
          });
        }
        children.push({
          type: 'actions',
          items: [{ label: '复制待办摘要', action: { id: 'copy-summary' } }],
        });
        return { type: 'stack', children };
      },
      actions: {
        async 'toggle-todo'(_scope, { value }, authority?: NativeRequestAuthority) {
          if (authority?.owner !== true) return { toast: ownerRequired };
          if (!isPlainRecord(value)) return { toast: '待办操作参数无效。', refresh: true };
          const keys = Object.keys(value).sort();
          if (keys.length !== 3 || keys[0] !== 'done' || keys[1] !== 'expectedRevision' || keys[2] !== 'id') {
            return { toast: '待办操作参数无效。', refresh: true };
          }
          const { id, expectedRevision, done } = value;
          if (typeof id !== 'string' || !id.length || id.length > 128
            || typeof expectedRevision !== 'number' || !Number.isSafeInteger(expectedRevision) || expectedRevision < 1
            || typeof done !== 'boolean') {
            return { toast: '待办操作参数无效。', refresh: true };
          }
          try {
            await service.updateUser({ ...service.owner, id }, { done }, expectedRevision);
            return { toast: done ? '已标记为已完成' : '已恢复为待完成', refresh: true };
          } catch (error) {
            if (error instanceof TodoError) {
              return { toast: '待办状态已变更，请刷新后重试。', refresh: true };
            }
            return { toast: '未能确认待办变更，请重新核对。', refresh: true };
          }
        },
        async 'copy-summary'(_scope, { value }, authority?: NativeRequestAuthority) {
          if (authority?.owner !== true) return { toast: ownerRequired };
          if (value !== undefined && (!isPlainRecord(value) || Object.keys(value).length > 0)) {
            return { toast: '复制摘要不接受额外参数。' };
          }
          const snap = await service.readUsers();
          const done = snap.items.filter(item => item.done).length;
          const pending = snap.items.length - done;
          const lines = [`待办概览：待完成 ${pending} 项，已完成 ${done} 项`];
          for (const item of snap.items.slice(0, 20)) {
            lines.push(`${item.done ? '[x]' : '[ ]'} ${item.text}`);
          }
          return { copy: lines.join('\n').slice(0, 4000), toast: '已复制待办摘要' };
        },
      },
    });
  });
}
