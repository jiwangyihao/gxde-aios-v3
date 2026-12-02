import type { Context } from '@deepseek-ai/cordis';
import { brandString } from '@deepseek-ai/dsh-brand';
import type { SessionRequestId, PromptContentPart } from '@deepseek-ai/dsh-api-session-controller';
import type { ImageMediaType } from '@deepseek-ai/dsh-attachment';
import type {} from '@deepseek-ai/dsh-llm';
import type { FileUploadReceiptId } from '@deepseek-ai/dsh-client-file-upload';
import { RemoteError } from '@deepseek-ai/dsh-typert-protocol';
import type { SessionRef } from 'gxde-plugin-workspace';
import { randomUUID } from 'node:crypto';
import { inlineImageTypes } from './factory.js';
import { PortalError } from './types.js';
import type { DraftRequest, PortalScope } from './types.js';
import type { PortalService } from './index.js';
import { originalPromptImages } from './original-policy.js';

export interface PortalSelection extends Pick<DraftRequest,'expectedRevision'|'itemIds'|'action'|'uploadFileIds'> { readonly text?: string }
export interface PortalAdmission { readonly status: 'admitted'; readonly target: Readonly<SessionRef>; readonly requestId: SessionRequestId }
export interface PortalSendDraft {
  readonly target: Readonly<SessionRef>;
  readonly requestId: SessionRequestId;
  /** Discard before sending. Does not cancel an already submitted native prompt. */
  discard(): boolean;
  /** Explicit user action. Retries on this handle reuse the native id; no unattended retry. */
  send(signal?: AbortSignal): Promise<PortalAdmission>;
}
const isImageType=(media:string):media is ImageMediaType=>Object.hasOwn(inlineImageTypes,media);
async function* verifiedBytes(bytes:Uint8Array) { yield bytes; }

/** Local Cordis consumer, never a transport. External clients call the same native session/prompt. */
export class PortalSender {
  constructor(private readonly ctx:Context,private readonly portal:PortalService,private readonly lifetime:AbortSignal) {}
  prepare(source:PortalScope, target:SessionRef, selection:PortalSelection):PortalSendDraft {
    this.lifetime.throwIfAborted();
    this.ctx.gxdeWorkspace.assertSession(target);
    const scope={...source}, bound=Object.freeze({...target});
    if(scope.hostId!==bound.hostId) throw new PortalError('scope','Source and destination must belong to the same host.');
    const { expectedRevision,text,action }=selection, itemIds=[...selection.itemIds];
    const uploadFileIds=selection.uploadFileIds ? [...selection.uploadFileIds] : [];
    this.portal.assertSelection(scope,itemIds,expectedRevision,uploadFileIds);
    const requestId=brandString<SessionRequestId>(randomUUID());
    let submission:Promise<PortalAdmission>|undefined, discarded=false;
    // Bound to this immutable target, source revision and requestId. Never expose bearer receipts to the UI.
    const receipts=new Map<string,FileUploadReceiptId>();
    const submit=async(signal:AbortSignal):Promise<PortalAdmission>=>{
      const current=()=>{signal.throwIfAborted();this.ctx.gxdeWorkspace.assertSession(bound);this.portal.assertSelection(scope,itemIds,expectedRevision);};
      current();
      // Materialize/verify the whole ordered selection before the first native upload or prompt.
      const parts=this.portal.materializeSubmission(scope,{itemIds,expectedRevision,action,uploadFileIds});
      if(parts.some(part=>part.type==='image')){
        if(!(originalPromptImages in this.ctx.attachments)) throw new PortalError('invalid','This host does not provide verbatim inline images.');
        const resolved=await this.ctx.sessionController.resolveAgent(bound.sessionId);
        if('error' in resolved) throw resolved.error;
        const route=resolved.agent.model.current();
        const info=route && await this.ctx.llm.resolveModelInfo(route.provider,route.model,signal);
        if(!info?.inputModalities) throw new PortalError('invalid','Image support is unknown for the selected model; original retained.');
        if(uploadFileIds.length && !info.inputModalities.includes('image')) throw new RemoteError('session/attachment-invalid','Selected model does not support image input.',{reason:'MODEL_DOES_NOT_SUPPORT_IMAGES'});
        // The native controller rechecks image admission against the current route inside its own lock.
        // Do not substitute a different model or silently send the text alone.
      }
      const content:PromptContentPart[]=text ? [{type:'text',text}] : [];
      for(const part of parts) {
        if (part.type==='text') {content.push(part);continue;}
        if (part.type==='image' && isImageType(part.mediaType)) {content.push({...part,mediaType:part.mediaType});continue;}
        if (part.type!=='authorized-file') throw new PortalError('invalid','File transfer was not authorized by this draft.');
        let receiptId=receipts.get(part.file.itemId);
        if(!receiptId){
          current();
          const native=this.ctx.get('fileUploads');
          if(!native)throw new PortalError('invalid','Native file transfer is unavailable; original retained.');
          const stored=await native.uploadStream({sessionId:bound.sessionId,name:part.file.name,data:verifiedBytes(part.bytes),signal});
          if(stored.file.attachmentId!=='sha256:'+part.file.blob.sha256 || stored.file.bytes!==part.file.blob.byteLength) {
            throw new PortalError('corrupt','Native upload does not identify the selected original; no prompt submitted.');
          }
          receiptId=stored.receiptId;receipts.set(part.file.itemId,receiptId);
        }
        content.push({type:'file',receiptId});
      }
      current();
      await this.ctx.sessionController.prompt({sessionId:bound.sessionId,requestId,mode:'queue',content},signal);
      receipts.clear();
      // Copy-on-send: only an actual external target can settle a consumptive delivery ticket.
      return Object.freeze({status:'admitted',target:bound,requestId});
    };
    return Object.freeze({target:bound,requestId,
      discard:()=>{if(submission) return false;receipts.clear();discarded=true;return true;},
      send:(signal?:AbortSignal)=>{
        if(discarded) return Promise.reject(new PortalError('closed','This draft was discarded.'));
        return submission ??= submit(signal?AbortSignal.any([signal,this.lifetime]):this.lifetime).catch(error=>{submission=undefined;throw error;});
      },
    });
  }
}

declare module '@deepseek-ai/cordis' { interface Context { gxdePortalSend: PortalSender } }
export function mountSender(ctx:Context,portal:PortalService) {
  ctx.inject(['gxdeWorkspace','sessionController','llm','attachments'],host=>{
    const lifetime=new AbortController(); host.effect(()=>()=>lifetime.abort());
    host.provide('gxdePortalSend',new PortalSender(host,portal,lifetime.signal));
  });
}
