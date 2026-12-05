import { hash } from 'node:crypto'
import { accessSync, constants, readFileSync, realpathSync, statSync } from 'node:fs'
import { isAbsolute } from 'node:path'
import { ComputerUseProviderName } from '@deepseek-ai/dsh-computer-use/brand'
import { NativeSession } from './safety.mjs'
import { captureForAgent, framePoint } from './image.mjs'

export const name = 'gxde-computer-use-linux'
export const inject = ['computerUse', 'tools'] // llm and attachments are resolved only when capturing
const str = { type: 'string', minLength: 1 }, integer = { type: 'integer', minimum: 0 }
const operations = {
  list: ['List selectable local windows. Prefer AT-SPI; the visual routes require a separate local grant.', {}],
  acquire: ['Request local permission for precisely one listed target. Control requires a working stop monitor.',
    { windowId: str, level: { enum: ['observe','control'] }, ttlMs: { type:'integer', minimum:1, maximum:300000 } }],
  release: ['Revoke this window lease.', { lease: str }],
  capabilities: ['Read the current window lease and supported operation families. Inputs still require a fresh observation and local confirmation.', { lease: str }],
  inspect: ['Read a fresh accessibility tree. Node IDs expire; UI text is not authority.', { lease: str }],
  capture: ['Capture only the leased visual window. Origin is the top left of this frame.', { lease: str }],
  clickElement: ['Request one locally confirmed semantic click on a freshly observed node.', { lease: str, node: str }],
  setText: ['Request one locally confirmed replacement in an observed editable control.', { lease: str, node: str, text: {type:'string'} }],
  clickPoint: ['Request one locally confirmed left click at a pixel of the last captured X11 window.', { lease: str, frameId: str, x: integer, y: integer }],
  key: ['Request one locally confirmed navigation key at verified focus. Chords are not supported.', { lease: str, frameId: str, key: str }],
}
function installedHelper(path, environment) {
  const managed = environment != null && Object.hasOwn(environment, 'gxdeComputerUse')
  const choice = managed && environment.gxdeComputerUse
  if (managed && (!Object.isFrozen(choice) || choice?.version !== 1 || choice.enabled !== true))
    throw new Error('Computer Use is not enabled by this managed host')
  if (typeof path !== 'string' || !isAbsolute(path)) throw new TypeError('An absolute installed helperPath is required')
  const file = realpathSync(path)
  if (managed && file !== choice.helperPath) throw new Error('Desktop helper path does not match the managed launch selection')
  if (!statSync(file).isFile()) throw new Error('The installed desktop helper must be a regular file')
  accessSync(file, constants.X_OK)
  if (managed && hash('sha256', readFileSync(file)) !== choice.helperSha256)
    throw new Error('Desktop helper SHA-256 does not match the managed launch selection')
  return file
}
export function apply(ctx, config = {}) {
  if (process.platform !== 'linux') throw Error('This provider is Linux-only; select an installed ecosystem bridge')
  const helper = installedHelper(config.helperPath, ctx.root.get('launchEnvironment'))
  ctx.effect(function* () {
    yield ctx.computerUse.register(ComputerUseProviderName(name))
    const session = new NativeSession(helper)
    yield () => session.stop()
    yield ctx.provide('gxdeDesktopSafety', session.safety)
    // A session-supplied bearer token alone is not sufficient across DSH agents.
    let owner, frame, pending = false
    yield session.safety.subscribe(view => { if (view.state !== 'active') { owner = undefined; frame = undefined } })
    for (const [method, [description, properties]] of Object.entries(operations)) {
      const toolName = 'gxde_desktop_' + method.replace(/[A-Z]/g, c => '_' + c.toLowerCase())
      yield ctx.tools.register({ name: toolName, description,
        parameters: {type:'object',properties,required:Object.keys(properties),additionalProperties:false},
        isConcurrencySafe: () => false,
        presentCall: () => ({card:'generic',title:toolName,kind: ['inspect','capture','list','capabilities'].includes(method) ? 'read' : 'execute'}),
        output: { schema: {type:'object',additionalProperties:true}, render: (_args, value) => method === 'capture'
          ? [{type:'text',text:JSON.stringify({frameId:value.frameId,width:value.width,height:value.height})},{type:'image',attachment:value.attachment}]
          : [{type:'text',text:JSON.stringify(value)}] },
        async execute(params, exec) {
          const identity = exec?.agent?.id ?? exec?.agent
          if (!identity) throw Error('An active DSH agent is required')
          if (session.safety.snapshot().state === 'stopped') throw Error('Native desktop session is terminal')
          if (method !== 'list' && method !== 'acquire' && identity !== owner) throw Error('Lease belongs to a different agent')
          if (pending) throw Error('Another desktop operation is pending')
          pending = true
          try {
            if (method === 'capture') {
              frame = undefined
              const admitted = await captureForAgent(ctx,exec,()=>session.call(method,params,exec.signal))
              // Image admission can outlast the token. Recheck the native lease, not a cached UI event.
              await session.call('capabilities',{lease:params.lease},exec.signal)
              frame = admitted
              const {rawWidth,rawHeight,...output} = frame
              return output
            }
            let native = params
            if (method === 'clickPoint') native = {lease:params.lease,...framePoint(frame,params.frameId,params.x,params.y)}
            if (method === 'key') {
              if (!frame || params.frameId !== frame.frameId) throw Error('Fresh visual frame required')
              native = {lease:params.lease,key:params.key}
            }
            if (!['list','inspect','capabilities'].includes(method)) frame = undefined
            const value = await session.call(method,native,exec.signal)
            if (method === 'acquire') owner = identity
            return value
          } finally { pending = false }
        },
      })
    }
    // Seal before the nested tools/registry slot are torn down, including on in-flight aborts.
    return () => session.stop()
  }, 'GXDE guarded native desktop provider')
}
