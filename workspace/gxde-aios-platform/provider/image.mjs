import { randomUUID } from 'node:crypto'

// Store one immutable image attachment. Pixel inputs are in the exact model-route rendition, not the raw X11 frame.
export async function captureForAgent(ctx, exec, read) {
  const store = ctx.get('attachments'), llm = ctx.get('llm')
  if (!store || !llm) throw Error('Screenshot requires the DSH attachment store and vision model route')
  const config = exec.agent.session.requestHeader()?.config ?? {}, options = exec.agent.options
  const provider = config.provider ?? options.provider, model = config.model ?? options.model
  if (provider === undefined || model === undefined) throw Error('Screenshot model route could not be resolved')
  const info = await llm.resolveModelInfo(provider, model, exec.signal)
  if (!info.inputModalities?.includes('image')) throw Error('Current model cannot receive images')
  exec.signal.throwIfAborted()
  const raw = await read(); exec.signal.throwIfAborted()
  const [attachment] = await store.saveImages([{data:Buffer.from(raw.data,'base64'),mediaType:raw.mimeType}])
  exec.signal.throwIfAborted()
  const original = attachment.originalDimensions ?? attachment
  if (original.width !== raw.width || original.height !== raw.height) throw Error('Native frame dimensions changed during admission')
  const image = await store.readImageRequest(attachment,llm.imageRequestTarget(provider,model,attachment),exec.signal)
  exec.signal.throwIfAborted()
  return { frameId:randomUUID(), attachment, width:image.width, height:image.height, rawWidth:raw.width, rawHeight:raw.height }
}
export function framePoint(frame, id, x, y) {
  if (!frame || id!==frame.frameId || !Number.isInteger(x) || !Number.isInteger(y) || x<0 || y<0 || x>=frame.width || y>=frame.height)
    throw RangeError('Select a pixel in the last returned frame')
  return {x:Math.floor((x+.5)*frame.rawWidth/frame.width), y:Math.floor((y+.5)*frame.rawHeight/frame.height)}
}
