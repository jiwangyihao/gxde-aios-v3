import { image, stack, text } from '@dsh-go/plugin-kit';

export const name = 'gxde-contract-attachment-panel';

function textOf(content) {
  return content.filter(part => part.type === 'text').map(part => part.text).join('');
}

// Select a completed image turn from the requested session only. No caller-supplied
// attachment reference, fixture bytes, or host-wide last-image cache can select it.
function imageTurn(events, messageId) {
  let current;
  let selected;
  for (const event of events) {
    switch (event.type) {
      case 'turn/start': current = { turn: event.data.turn }; break;
      case 'user/message':
        if (current && event.data.source.kind === 'user') {
          current.user = event.data;
          current.attachment = event.data.content.find(part => part.type === 'image')?.attachment;
        }
        break;
      case 'assistant/message':
        if (current?.turn === event.data.turn) current.answer = event.data.message;
        break;
      case 'turn/end':
        if (current?.turn !== event.data.turn) break;
        if (event.data.reason.kind === 'completed' && current.attachment && current.answer
          && (messageId === undefined || current.user.id === messageId)) selected = current;
        current = undefined;
        break;
    }
  }
  return selected;
}

export function apply(ctx) {
  ctx.inject(['dshGo', 'sessions', 'attachments'], child => {
    child.dshGo.panel('attachment', { async view(scope, _caps, authority) {
      if (!authority?.owner || !scope.sessionId) return text('Attachment view refused');
      const session = child.sessions.get(scope.sessionId);
      if (!session) return text('Session unavailable');
      const selected = imageTurn(session.snapshotEvents(), scope.messageId);
      if (!selected) return text(scope.messageId ? 'Image turn outside this scope' : 'No submitted image');
      const { ref, data } = await child.attachments.readImage(selected.attachment);
      return stack([
        image(`data:${ref.mediaType};base64,${Buffer.from(data).toString('base64')}`, { alt: ref.name }),
        text(textOf(selected.user.content)),
        text(textOf(selected.answer.content)),
      ]);
    } });
  });
}
