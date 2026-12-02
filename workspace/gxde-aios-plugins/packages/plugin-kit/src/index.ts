import { readFileSync } from 'node:fs';
import { SchemaSet, checkView } from '@dsh-go/plugin-kit/check';
import type { ContributionsPlugin, Surface } from '@dsh-go/plugin-kit';

export type { Caps, ContributionsPlugin, DshGoService, InvokeRequest, Manifest, Scope, Surface, View } from '@dsh-go/plugin-kit';
export { checkManifest, checkView } from '@dsh-go/plugin-kit/check';

// The SDK owns every wire shape. These aliases only select a published schema/definition.
const schemas = new SchemaSet();
const targets = {
  manifest: ['manifest', ''], contributions: ['contributions', ''],
  view: ['view', ''], viewResponse: ['contributions', '/$defs/viewResponse'],
  invoke: ['invoke', ''], invokeResponse: ['invoke', '/$defs/response'],
  streamUp: ['stream', '/$defs/up'], streamDown: ['stream', '/$defs/down'],
} as const;
export type WireKind = keyof typeof targets;
export function validateWire(kind: WireKind, value: unknown) {
  const [file, pointer] = targets[kind];
  return schemas.validate(value, file + '.schema.json', pointer);
}

/** Check both the author schema and the renderer's actual panel/card/strip budget. */
export function validateView(value: unknown, budget: 'panel' | 'toolCard' | 'strip' = 'panel') {
  const render = checkView(value, { budget });
  // Over-budget views won't render. Don't recursively schema-walk a rejected tree.
  const errors = render.fatal ? [] : validateWire('view', value);
  return { ok: !render.fatal && render.placeholders === 0 && errors.length === 0, errors, render };
}

// Qt layout keys only. Never serialize these values as protocol surface or placement IDs.
export type DesktopSlot = 'topbar' | 'sidebar' | 'composer' | 'message-footer' | 'settings' | 'floating-panel';
type OrdinarySurface = Exclude<Surface, 'panels'>;
type Placement = ContributionsPlugin['contributes']['panels'][number]['placement'][number];
interface Layout { ordinary: Record<OrdinarySurface, DesktopSlot>; placements: Record<Placement, DesktopSlot> }
let layout: Layout | undefined;
function projection(): Layout {
  // The build copies the frozen W1 file without rewriting it. A deployed module
  // needs neither the development workspace nor a network schema lookup.
  return layout ??= JSON.parse(readFileSync(new URL('../dist/slots.json',import.meta.url),'utf8')) as Layout;
}
export interface SlotItem { slot: DesktopSlot; surface: Surface; pkg: string; id: string }
/** Takes the host's negotiated contribution row, not a raw, self-declared manifest. */
export function projectSlots(row: ContributionsPlugin): SlotItem[] {
  const out: SlotItem[] = [];
  if (!row.native || row.state !== 'ok') return out;
  const {ordinary,placements} = projection();
  for (const surface of Object.keys(ordinary) as (keyof typeof ordinary)[]) {
    for (const item of row.contributes[surface] ?? []) if (item.ready) {
      out.push({ slot: ordinary[surface], surface, pkg: row.pkg, id: item.id });
    }
  }
  for (const panel of row.contributes.panels) {
    if (!panel.ready) continue;
    // features and negotiated plugin can name the same Qt destination.
    for (const slot of new Set(panel.placement.map(p => placements[p]))) {
      if (slot) out.push({ slot, surface: 'panels', pkg: row.pkg, id: panel.id });
    }
  }
  return out;
}
