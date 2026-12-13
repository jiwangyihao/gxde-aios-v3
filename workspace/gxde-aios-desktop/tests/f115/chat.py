"""One real installed Qt turn. Only the model endpoint and the two owned stdio servers are fixtures."""
from contextlib import contextmanager
import ctypes
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from secrets import token_hex
from threading import Thread
from uuid import UUID

from paired import HEALTHY
from ui_output import DesktopOutput, NEEDLES, OutputError

PROVIDER = 'f115-loopback'
MODEL = 'public-note-reader'
TOOL = 'mcp__f115_note__public_note'
KEY_REF = 'F115_LOOPBACK_API_KEY'


def check(condition, reason):
    if not condition:
        raise OutputError(reason)


def text(content):
    if isinstance(content, str):
        return content
    return ''.join(b['text'] for b in content if b['type'] == 'text')


def digest(value):
    return sha256(value.encode()).hexdigest()


class Model(HTTPServer):
    def __init__(self, result):
        super().__init__(('127.0.0.1', 0), Handler)
        self.prompt = 'Read the public note ' + token_hex(8)
        self.call_id = 'call_' + token_hex(12)
        self.report = result['loopback'] = {'requests': 0, 'receipts': [], 'callId': self.call_id,
                                             'promptSha256': digest(self.prompt)}
        self.environment = {KEY_REF: token_hex(24)}
        NEEDLES['modelValue'] = self.environment[KEY_REF].encode()
        self.reply = self.answer = self.window = None
        route = {'api': 'openai-completions', 'baseURL': f'http://127.0.0.1:{self.server_port}/v1',
                 'apiKeyEnv': KEY_REF, 'models': [{'id': MODEL, 'input': ['text'], 'contextWindow': 131072,
                                                  'maxTokens': 256}], 'timeoutMs': 10000,
                 'retryPolicy': {'mode': 'normal', 'maxRetries': 0}}
        self.patches = [{'id': 'agent-default-model', 'config': {'provider': PROVIDER, 'model': MODEL}},
                        {'id': 'llm-pi-ai', 'config': {'providers': {PROVIDER: route}}}]

    def respond(self, handler):
        self.report['requests'] += 1
        leg = self.report['requests']
        check(leg <= 2 and handler.path == '/v1/chat/completions' and handler.client_address[0] == '127.0.0.1',
              'unexpected-model-request')
        check(handler.headers.get('Authorization') == 'Bearer ' + self.environment[KEY_REF]
              and not handler.headers.get('Cookie'), 'wrong-loopback-route')
        size = int(handler.headers['Content-Length'])
        check(0 < size <= 1024 * 1024, 'model-body-size')
        body = handler.rfile.read(size)
        hits = DesktopOutput.hits(body)
        row = {'leg': leg, 'markerHits': hits}
        self.report['receipts'].append(row)
        check(not any(hits.values()), 'marker-in-model-body')
        data = json.loads(body)
        check(data['model'] == MODEL and data['stream'] is True, 'wrong-stream-model')
        messages = data['messages']
        check(sum(m['role'] == 'user' and text(m['content']) == self.prompt for m in messages) == 1,
              'wrong-chat-prompt')
        tools = [t['function']['name'] for t in data.get('tools', []) if t['type'] == 'function']
        mcp = [name for name in tools if name.startswith('mcp__')]
        row.update(healthyDefinitions=mcp.count(TOOL), otherMcpDefinitions=len(mcp) - mcp.count(TOOL))
        check(mcp == [TOOL], 'wrong-advertised-services')
        calls = [c for m in messages for c in m.get('tool_calls', [])]
        results = [m for m in messages if m['role'] == 'tool']
        check(len(calls) == len(results) == leg - 1, 'extra-or-missing-tool-turn')
        if leg == 1:
            delta = {'role': 'assistant', 'tool_calls': [{'index': 0, 'id': self.call_id, 'type': 'function',
                     'function': {'name': TOOL, 'arguments': '{}'}}]}
            finish = 'tool_calls'
        else:
            check(calls[0]['id'] == results[0]['tool_call_id'] == self.call_id
                  and calls[0]['function']['name'] == TOOL and json.loads(calls[0]['function']['arguments']) == {},
                  'model-readback-call-mismatch')
            self.reply = text(results[0]['content'])
            row['resultSha256'] = digest(self.reply)
            self.answer = 'Public note received ' + row['resultSha256'][:16]
            delta, finish = {'role': 'assistant', 'content': self.answer}, 'stop'
        handler.send_response(200)
        handler.send_header('Content-Type', 'text/event-stream')
        handler.end_headers()
        for part, reason in ((delta, None), ({}, finish)):
            frame = {'object': 'chat.completion.chunk', 'id': 'cmpl-' + str(leg), 'created': 1700000000,
                     'model': MODEL, 'choices': [{'index': 0, 'delta': part, 'finish_reason': reason}]}
            handler.wfile.write(b'data: ' + json.dumps(frame).encode() + b'\n\n')
        handler.wfile.write(b'data: [DONE]\n\n')

    def verify(self):
        check('error' not in self.report and self.report['requests'] == len(self.report['receipts']) == 2
              and self.answer, 'incomplete-or-unexpected-model-traffic')


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass  # No raw requests or HTTP headers in evidence.

    def do_POST(self):
        try:
            self.server.respond(self)
        except (OutputError, KeyError, TypeError, ValueError, OSError) as error:
            self.server.report['error'] = str(error) if isinstance(error, OutputError) else type(error).__name__
            self.send_error(400)


@contextmanager
def loopback(result):
    with Model(result) as model:
        thread = Thread(target=model.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield model
        finally:
            model.shutdown()
            thread.join()


def check_history(root, result, model):
    # Read only after the installed Host has exited. v4 uses concatenated Zstandard frames.
    files = [p for p in root.rglob('session.v4.jsonl.zstd') if p.is_file() and not p.is_symlink()]
    check(len(files) == 1, 'expected-one-persisted-session')
    packed = files[0].read_bytes()
    zstd = ctypes.CDLL('libzstd.so.1')
    zstd.ZSTD_decompress.restype = ctypes.c_size_t
    zstd.ZSTD_decompress.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
    out = ctypes.create_string_buffer(4 * 1024 * 1024)
    size = zstd.ZSTD_decompress(out, len(out), packed, len(packed))
    check(0 < size <= len(out), 'session-decompression-failed')
    plain = out[:size]
    hits = DesktopOutput.hits(plain)
    history = result['session'] = {'markerHits': hits, 'compressedSha256': sha256(packed).hexdigest()}
    check(not any(hits.values()), 'marker-in-session')
    header, *events = map(json.loads, plain.splitlines())
    check(header['type'] == 'session' and header['version'] == 4 and not header['isSeeded'], 'wrong-session')
    history['sessionId'] = header['id']

    def one(kind):
        rows = [e for e in events if e['type'] == kind]
        check(len(rows) == 1, 'unexpected-count-' + kind)
        return rows[0]

    start, call, reply, end = map(one, ('turn/start', 'tool/call', 'tool/result', 'turn/end'))
    users = [e for e in events if e['type'] == 'user/message' and e['data']['source']['kind'] == 'user']
    check(len(users) == 1 and text(users[0]['data']['content']) == model.prompt, 'wrong-stored-user-message')
    data = call['data']
    message = reply['data']['message']
    check(start['seq'] < call['seq'] < reply['seq'] < end['seq'] and
          start['data']['turn'] == data['turn'] == reply['data']['turn'] == end['data']['turn'] and
          end['data']['reason']['kind'] == 'completed', 'wrong-turn-or-sequence')
    check(data['name'] == TOOL and json.loads(data['arguments']) == {} and
          data['callId'] == message['toolCallId'] == model.call_id, 'stored-call-mismatch')
    check(not message.get('isError') and not reply['data'].get('error') and
          len(message['content']) == 1 and text(message['content']) == model.reply, 'stored-result-mismatch')
    answers = [e for e in events if e['type'] == 'assistant/message' and text(e['data']['message']['content'])]
    check(len(answers) == 1 and reply['seq'] < answers[0]['seq'] < end['seq'] and
          text(answers[0]['data']['message']['content']) == model.answer, 'wrong-stored-answer')
    history.update(callId=data['callId'], name=data['name'], turn=data['turn'], reason='completed',
                   seq={e['type']: e['seq'] for e in (users[0], start, call, reply, answers[0], end)},
                   userRequestId=users[0]['data']['source']['rpcId'], resultSha256=digest(text(message['content'])),
                   answerSha256=digest(model.answer), userMessages=1, calls=1, results=1, failedPeerCalls=0)


def send_note(args, root, host, ui, result, driver, model, scan):
    from PIL import ImageGrab

    result['phase'] = 'before-qt-chat'
    state = host.snapshot(root, True)
    pid = state['pid']
    engine = ui.processes.identity(pid, args.node, ui.main.pid,
                                   [str(args.node), str(args.entry), *host.arguments(root / 'dsh')])
    ui.processes.environment_matches(pid)
    child = ui.processes.sample(pid)
    env = driver.process_environment(child['pid'])
    check(env.get('F115_PAIR_SERVICE') == HEALTHY and env.get('F115_CHAT_RECEIPT') == '1'
          and KEY_REF not in env, 'unexpected-healthy-process-environment')
    check(all(r['ppid'] == pid for r in result['failureExits']) and
          set(ui.processes.nodes()) == {pid, child['pid']}, 'unrelated-or-live-failed-peer')
    stage = {'host': engine, 'child': child, 'tools': state['tools'], 'sendClicks': 0, 'allowOnceClicks': 0}
    result['stages'].append(stage)
    log = root / 'f115-chat-stdio.jsonl'

    def receipts():
        return [json.loads(line) for line in log.read_bytes().splitlines()] if log.exists() else []

    ui.key('Escape')
    ui.absent('引擎连接')
    result['phase'] = 'qt-new-session'
    ui.click_settled('新会话')
    ui.click_settled('确认')
    ui.wait('active Qt conversation', lambda: any(n.name.startswith('当前会话：') for n in ui.nodes()))
    result['phase'] = 'qt-type'
    check(not ui.find('消息草稿').text, 'unexpected-existing-draft')
    ui.click('消息草稿', action=False)
    driver._run('xdotool', 'type', '--clearmodifiers', '--delay', 2, '--', model.prompt)
    ui.wait('exact synthetic draft', lambda: ui.find('消息草稿').text == model.prompt)
    scan('chat-before-send')
    check(not model.report['requests'] and all(r['event'] == 'exit' and r['calls'] == 0 for r in receipts()),
          'work-before-send')
    result['phase'] = 'qt-send'
    ui.click('发送')
    stage['sendClicks'] += 1

    def complete():
        check('error' not in model.report, 'model-rejected-request')
        nodes = ui.nodes()
        check(not any(DesktopOutput.hits('\n'.join(s for n in nodes for s in (n.name, n.text)).encode()).values()),
              'marker-in-live-chat')
        if any(n.name == '允许这一次' and n.enabled for n in nodes) and not stage['allowOnceClicks']:
            check([n.name for n in nodes if n.name.startswith('工具：')] == ['工具：' + TOOL], 'wrong-approval')
            scan('chat-approval')
            ui.click('允许这一次')
            stage['allowOnceClicks'] += 1
        return model.answer and any(model.answer in (n.text.strip(), n.name.strip()) for n in nodes)

    ui.wait('final reply derived from received tool text', complete, timeout=24)
    model.verify()
    result['phase'] = 'qt-card'
    ui.wait('acknowledged draft', lambda: not ui.find('消息草稿').text)
    collapsed = scan('chat-collapsed')
    check(sum(n.name == '查看工具输入与结果' for n in collapsed) == 1, 'expected-one-qt-tool-card')
    ui.click_settled('查看工具输入与结果')
    ui.find('收起工具输入与结果')
    ui.wait('expanded result reader', lambda: any(n.name == '结果' and n.text.startswith('[') for n in ui.nodes()))
    nodes = scan('chat-expanded')
    fields = {label: [n for n in nodes if n.name == label and n.text and n.text != label] for label in ('输入', '结果')}
    check(all(len(v) == 1 for v in fields.values()) and json.loads(fields['输入'][0].text) == {}, 'wrong-card-input')
    # AT-SPI exposes QTextDocument paragraph breaks as U+2029, not JSON whitespace.
    rendered = fields['结果'][0].text
    stage['paragraphBreaks'] = rendered.count('\u2029')
    content = json.loads(rendered.replace('\u2029', '\n'))
    check(content == [{'type': 'text', 'text': model.reply}], 'card-not-service-readback')
    note = json.loads(model.reply)
    check(note['note'] == 'F115 public local note.' and note['service'] == HEALTHY and
          note['pid'] == child['pid'] and note['ordinal'] == 1 and UUID(note['nonce']).version == 4,
          'card-not-fresh-healthy-service')
    check(driver._run('xdotool', 'getactivewindow') == ui.xid, 'chat-not-in-foreground')
    stage.update(input={}, resultSha256=digest(content[0]['text']), answerSha256=digest(model.answer),
                 resultRect=fields['结果'][0].rect, cards=1)
    model.window = ImageGrab.grab(xdisplay=os.environ['DISPLAY']).convert('RGB')
    result['phase'] = 'qt-stop'
    ui.click_settled('设置')
    ui.stop_engine(engine, root, note_results=1)
    host.release(root)
    ui.finish()
    result['phase'] = 'reconcile-stdio'
    rows = receipts()
    calls = [r for r in rows if r['event'] == 'call']
    replies = [r for r in rows if r['event'] == 'reply']
    exits = [r for r in rows if r['event'] == 'exit']
    check(all(r['ppid'] == pid for r in rows) and len(calls) == len(replies) == 1 and calls[0]['publicNote']
          and calls[0]['pid'] == replies[0]['pid'] == child['pid']
          and calls[0]['requestId'] == replies[0]['requestId'] == note['requestId']
          and replies[0]['sha256'] == stage['resultSha256'], 'stdio-receipt-mismatch')
    check([r['pid'] for r in exits if r['calls']] == [child['pid']] and
          all(r['exitCode'] == 0 and r['calls'] == int(r['pid'] == child['pid']) for r in exits),
          'unsettled-healthy-process')
    result['stdio'] = {'calls': 1, 'replies': 1, 'pid': child['pid'], 'requestId': note['requestId'],
                       'ordinal': note['ordinal'], 'resultSha256': replies[0]['sha256'], 'exits': exits}
    result['phase'] = 'reconcile-session'
    check_history(root, result, model)
