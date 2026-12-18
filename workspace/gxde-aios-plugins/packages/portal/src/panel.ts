import type { Context } from '@deepseek-ai/cordis';
import type { DshGoService, View, ViewChild } from '@dsh-go/plugin-kit';
import { PortalError, type PortalService } from './index.js';

type NativeRequestAuthority = { readonly owner: boolean };
const ownerRequired = '仅主机所有者可查看或操作暂存区。';

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** Mount the native Floating Panel declarative view for Portal staging. */
export function mountPortalPanel(ctx: Context, service: PortalService): void {
  const desktopScope = Object.freeze({ hostId: service.hostId, workspaceId: null, sessionId: null });
  ctx.inject(['dshGo'], child => {
    const ui = (child as Context & { dshGo: DshGoService }).dshGo;
    if (ui.v !== 1) return;
    ui.panel('portal-staging', {
      async view(_scope, _caps, authority?: NativeRequestAuthority): Promise<View> {
        if (authority?.owner !== true) return { type: 'text', text: ownerRequired };
        const snap = await service.readSnapshot(desktopScope);
        const total = snap.items.length;
        const pinned = snap.items.filter(item => item.pinned).length;
        const children: ViewChild[] = [
          {
            type: 'row',
            children: [
              { type: 'metric', label: '暂存条目', value: String(total) },
              { type: 'metric', label: '已固定', value: String(pinned) },
              { type: 'metric', label: '修订号', value: String(snap.revision) },
            ],
          },
        ];
        if (total === 0) {
          children.push({ type: 'callout', tone: 'info', text: '暂存区当前为空。' });
        } else {
          children.push({
            type: 'list',
            items: snap.items.slice(0, 8).map(item => ({
              title: item.name.slice(0, 120),
              subtitle: (item.kind === 'text' ? (item.text ?? '') : item.mediaType).replace(/\s+/g, ' ').trim().slice(0, 80),
              status: item.pinned ? '已固定' : '未固定',
              action: {
                id: 'toggle-pin-item',
                args: { id: item.id, expectedRevision: snap.revision, pinned: !item.pinned },
              },
            })),
          });
        }
        children.push({
          type: 'actions',
          items: [{ label: '复制暂存摘要', action: { id: 'copy-staging-summary' } }],
        });
        return { type: 'stack', children };
      },
      actions: {
        async 'toggle-pin-item'(_scope, { value }, authority?: NativeRequestAuthority) {
          if (authority?.owner !== true) return { toast: ownerRequired };
          if (!isPlainRecord(value)) return { toast: '暂存操作参数无效。', refresh: true };
          const keys = Object.keys(value).sort();
          if (keys.length !== 3 || keys[0] !== 'expectedRevision' || keys[1] !== 'id' || keys[2] !== 'pinned') {
            return { toast: '暂存操作参数无效。', refresh: true };
          }
          const { id, expectedRevision, pinned } = value;
          if (typeof id !== 'string' || !id.length || id.length > 1024
            || typeof expectedRevision !== 'number' || !Number.isSafeInteger(expectedRevision) || expectedRevision < 0
            || typeof pinned !== 'boolean') {
            return { toast: '暂存操作参数无效。', refresh: true };
          }
          try {
            await service.update(desktopScope, id, { pinned }, expectedRevision);
            return { toast: pinned ? '已固定暂存条目' : '已取消固定暂存条目', refresh: true };
          } catch (error) {
            if (error instanceof PortalError) {
              return { toast: '暂存区状态已变更，请刷新后重试。', refresh: true };
            }
            return { toast: '未能确认暂存区变更，请重新核对。', refresh: true };
          }
        },
        async 'copy-staging-summary'(_scope, { value }, authority?: NativeRequestAuthority) {
          if (authority?.owner !== true) return { toast: ownerRequired };
          if (value !== undefined && (!isPlainRecord(value) || Object.keys(value).length > 0)) {
            return { toast: '复制摘要不接受额外参数。' };
          }
          const snap = await service.readSnapshot(desktopScope);
          const pinned = snap.items.filter(item => item.pinned).length;
          const lines = [`暂存区概览：共 ${snap.items.length} 项（已固定 ${pinned} 项，修订 #${snap.revision}）`];
          for (const item of snap.items.slice(0, 20)) {
            lines.push(`${item.pinned ? '[固定]' : '[普通]'} ${item.name}`);
          }
          return { copy: lines.join('\n').slice(0, 4000), toast: '已复制暂存区摘要' };
        },
      },
    });
  });
}
