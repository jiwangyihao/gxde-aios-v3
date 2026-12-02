"""F043: extract and copy through the shipping Portal; never navigate a candidate."""
from contextlib import ExitStack
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import subprocess as sp
import threading
import time
from urllib.parse import urlsplit

from PIL import ImageGrab

from desktop import _Desktop, _private_environment, _run
from verify import line, require, stop


class Receiver(HTTPServer):
    def __init__(self, address):
        self.connections = 0
        self.requests = []
        super().__init__(address, Request)

    def get_request(self):
        peer, address = super().get_request()
        self.connections += 1
        return peer, address

    def snapshot(self):
        return {'connections': self.connections, 'requests': list(self.requests)}


class Request(BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.server.requests.append([self.command, self.path])
        self.send_response(204)
        self.end_headers()

    do_GET = do_HEAD

    def log_message(self, *_):
        pass


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def loopback():
    # /sys may still belong to the outer mount namespace. /proc/self/net is per process.
    fields = next(line.split(':', 1)[1].split() for line in Path('/proc/self/net/dev').read_text().splitlines()
                  if line.partition(':')[0].strip() == 'lo')
    return {k: int(fields[i]) for k,i in (('rx_bytes',0), ('rx_packets',1), ('tx_bytes',8), ('tx_packets',9))}


def trace_activity(trace, offset):
    with trace.open('rb') as f:
        f.seek(offset)
        lines = f.read().decode(errors='replace').splitlines()
    return [s for s in lines if re.search(r'(?:socket\(AF_INET6?\b|sa_family=AF_INET6?\b|execve(?:at)?\()', s)]


def exercise_extraction(args, root):
    specimens = json.loads(Path(__file__).with_name('link-cases.json').read_bytes())
    endpoint = urlsplit(specimens['observedEndpoint'])
    require(endpoint.hostname == '127.0.0.1' and endpoint.port, 'Only the fixed, private loopback specimen is observable')
    out = args.artifacts
    work = root/'portal'; work.mkdir(mode=0o700); _private_environment(work)
    ui = _Desktop(args.app, args.source, work, {}, {}, out)
    trace = out/'desktop.trace'
    result = {'feature':'F043', 'status':'incomplete', 'appSha256':sha(args.app),
              'sourceReceiptSha256':specimens['sourceReceiptSha256'], 'entry':'--portal',
              'privateX11':True, 'interfaces':['lo'], 'cases':{}}

    def controls(name):
        return [n for n in ui.nodes() if n.name == name and 'Action' in n.interfaces]

    def click_node(node):
        x,y,w,h = node.rect
        _run('xdotool','mousemove',x+w//2,y+h//2,'click',1)

    def select_action(item):
        label = '提取链接与邮箱'
        # The same action also exists on the scrollable factory tile. Select the newly opened menu item.
        before = {n.rect for n in controls(label)}
        ui.click('内容操作 '+item)
        def menu_item():
            nodes = [n for n in controls(label) if n.enabled and n.rect not in before]
            return nodes[0] if len(nodes) == 1 else None
        click_node(ui.wait('visible link extraction command on the selected item menu', menu_item, 5))

    def screen(name):
        info = _run('xwininfo','-id',xid)
        keys = ('Absolute upper-left X','Absolute upper-left Y','Width','Height')
        x,y,w,h = (int(re.search(r'^\s*'+key+r':\s*(-?\d+)',info,re.M)[1]) for key in keys)
        require(int(_run('xdotool','getwindowpid',xid)) == ui.main.pid and min(x,y)>=0 and min(w,h)>0, 'Not the private Portal client')
        path = out/(name+'.png')
        with ImageGrab.grab(bbox=(x,y,x+w,y+h),xdisplay=os.environ['DISPLAY']) as image:
            image.save(path)
        return {'file':path.name,'sha256':sha(path),'rect':[x,y,w,h]}

    def stage(key, case):
        text = case['original']; is_file = case['kind']=='file'
        file = work/(case['name'] if is_file else 'selected-text.txt')
        raw = text.encode('utf-8'); file.write_bytes(raw)
        # The Qt producer supplies either a selected local file URI or text, never both.
        with ExitStack() as offer:
            peer = sp.Popen([args.source,'--offer-file' if is_file else '--offer-text',file],
                            env=ui.env,stdout=sp.PIPE,stderr=sp.DEVNULL); offer.callback(stop,peer)
            require(line(peer.stdout.fileno(),5)=='ready','No private selection owner')
            if is_file:
                ui.click('粘贴原始图片、文件或文本'); item = file.name
            else:
                ui.click('添加文本'); ui.click('待暂存文本',action=False); ui.key('ctrl+v')
                ui.wait('complete manual input',lambda:ui.find('待暂存文本').text.replace('\u2029','\n')==text,5)
                ui.click('保存'); item = ' '.join(text.splitlines()[0].split())[:100]
            ui.find('内容操作 '+item,action=True)
        return file, item

    with ExitStack() as stack:
        server = Receiver((endpoint.hostname,endpoint.port)); stack.callback(server.server_close)
        thread = threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.03},daemon=True); thread.start()
        stack.callback(thread.join,2); stack.callback(server.shutdown)
        log = stack.enter_context((out/'desktop.log').open('wb'))
        # strace -D keeps the launched process as our ordinary child; do not attach to an existing desktop.
        ui.main = sp.Popen(['strace','-D','-f','-ttt','-s','200','-e','trace=socket,connect,execve,execveat',
                            '-o',trace,'--',args.app,'--portal'],cwd=work,env=ui.env,stdout=log,stderr=log)
        stack.callback(ui.close)
        try:
            ui.wait('actual shipping process',lambda:(Path('/proc')/str(ui.main.pid)/'exe').resolve()==args.app)
            xid = ui.window(ui.main.pid,'传送门 · GXDE AIOS',12,36,1180,850)
            ui.find('添加文本',action=True); result['window']={'pid':ui.main.pid,'xid':xid}
            require('execve(' in trace.read_text(errors='replace'), 'No launch observation for the traced Portal')
            for key,case in specimens['cases'].items():
                text = case['original']
                expected = [text[span['start']:span['end']] for span in case['spans']]
                require(expected==case['candidates'], 'Expected list must consist of the exact retained source spans')
                wanted = '\n'.join(expected)
                file,item=stage(key,case)
                original_digest=sha(file); base=loopback(); offset=trace.stat().st_size
                def sample():
                    state={'loopback':loopback(),'receiver':server.snapshot(),'internetOrExec':trace_activity(trace,offset)}
                    require(state['loopback']==base and state['receiver']=={'connections':0,'requests':[]} and not state['internetOrExec'],
                            'Local action generated traffic or delegated to an external process: '+str(state))
                    return state
                case_result=result['cases'][key]={'inputKind':case['kind'],'inputName':item,'sourceSha256':original_digest,
                                                 'spans':case['spans'],'candidates':expected,'baseline':base}
                select_action(item)
                editor=ui.find('本地处理结果'); visible=editor.text.replace('\u2029','\n')
                require(visible==wanted,'Rendered result does not match the source spans: '+repr(visible))
                buttons={name:controls(name) for name in ('复制结果','保存到暂存区')}
                require(all(len(nodes)==1 and nodes[0].enabled==bool(expected) for nodes in buttons.values()),
                        'Empty/nonempty result controls have the wrong enabled state')
                case_result.update(visible=visible,copyEnabled=buttons['复制结果'][0].enabled,saveEnabled=buttons['保存到暂存区'][0].enabled,
                                   extraction=sample(),screen=screen(key+'-result'))
                if expected:
                    ui.click('复制结果')
                    copied=sp.check_output([args.source,'--read-clipboard'],env=ui.env,timeout=4)
                    path=out/(key+'-clipboard.txt'); path.write_bytes(copied)
                    require(copied==wanted.encode('utf-8'),'Clipboard differs from the original source spans')
                    case_result['clipboard']={'file':path.name,'sha256':sha(path),'bytes':len(copied)}
                time.sleep(.25); case_result['settled']=sample()
                require(sha(file)==original_digest,'Extraction changed the original input file')
                ui.click('关闭'); ui.absent('本地处理结果')
            # Positive control only after all case snapshots, and never on a candidate URL.
            control_before = loopback()
            conn=http.client.HTTPConnection(endpoint.hostname,endpoint.port,timeout=3)
            try:
                conn.request('HEAD','/receiver-control-only'); reply=conn.getresponse(); reply.read()
                require(reply.status==204,'Loopback observer control failed')
            finally:
                conn.close()
            result['controlAfter']=server.snapshot()
            require(result['controlAfter']=={'connections':1,'requests':[['HEAD','/receiver-control-only']]},'Observer did not count exactly the control')
            control_after = loopback()
            require(all(control_after[k] > v for k,v in control_before.items()), 'Network namespace counters missed the calibration request')
            result['controlTraffic'] = {'before':control_before, 'after':control_after}
            result['status']='passed'
        except Exception as error:
            result['error']={'type':type(error).__name__,'message':str(error)[:600]}
            if ui.main.poll() is None and 'xid' in locals():
                result['failureScreen']=screen('failure')
                result['controls']=[{'name':n.name,'text':n.text,'rect':n.rect,'enabled':n.enabled} for n in ui.nodes() if n.name or n.text]
            raise
        finally:
            (out/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
