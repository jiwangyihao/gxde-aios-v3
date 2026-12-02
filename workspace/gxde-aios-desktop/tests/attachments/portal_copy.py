"""F041: read each selected format from the mapped Portal's real private clipboard."""
import base64
import json
from pathlib import Path
import subprocess as sp
from urllib.parse import unquote, urlsplit

from PIL import Image

from native_portal import Portal, digest
from verify import require


def exercise_copy(args, root):
    ui = Portal(args, root)
    out = args.artifacts
    result = {'feature':'F041', 'status':'incomplete', 'appSha256':digest(args.app),
              'readerSha256':digest(args.source), 'privateX11':True, 'cases':{}}
    cases = result['cases']

    def marker(key):
        text = 'not copied yet: '+key
        p = ui.work/'clipboard-control.txt'; p.write_bytes(text.encode())
        return p, text

    def observe(key, action, wanted, *, urls=(), image=None, unchanged=False):
        p, prior = marker(key)
        with ui.offer('--offer-text',p):
            before = ui.clipboard(); require(before['text']==prior, 'Missing independent clipboard control')
            action()
            actual = ui.clipboard()
            if unchanged:
                require(actual == before, key+': a non-copy operation replaced the clipboard')
            elif image is not None:
                require(actual['hasImage'] and len(actual['urls'])==1 and 'png' in actual, 'Missing native original image')
                url = urlsplit(actual['urls'][0]); require(url.scheme=='file' and not url.netloc, 'Non-local original')
                retained = Path(unquote(url.path)).resolve(strict=True)
                require(retained.is_relative_to(ui.home) and actual['text']==str(retained), 'Expected only the selected retained image')
                require(retained.read_bytes()==base64.b64decode(actual['png'], validate=True)==image, 'Original PNG bytes changed')
            else:
                require(actual['text'].encode()==wanted.encode() and actual['urls']==list(urls)
                        and not actual['hasImage'] and 'png' not in actual,
                        key+': unexpected clipboard payload '+repr(actual))
            name = key+'-clipboard.json'; (out/name).write_text(json.dumps(actual,ensure_ascii=False,indent=2)+'\n')
            cases[key] = {'before':prior, 'expected':wanted, 'selection':sorted(ui.checked()), 'readback':name,
                          'sha256':digest(out/name),'text':actual['text'],'urls':actual['urls'],'formats':actual['formats']}
        return actual

    text = '  首行笔记  \nChosen second line\n末行不在选区  '
    note = '首行笔记'; decoy = '不同的未选项'
    try:
        ui.launch(); result['window']={'pid':ui.main.pid, 'xid':ui.xid}
        ui.stage_text(decoy,decoy); ui.stage_text(text,note)
        ui.click('选择 '+decoy); require(ui.checked()=={note,decoy}, 'Second row was not selected')
        ui.click('选择 '+decoy); require(ui.checked()=={note}, 'Decoy remained selected')
        observe('unchecked-row-not-copied', lambda:ui.click('复制原文'), text)
        def invert():
            ui.click('暂存区批量操作'); ui.click('反选')
            require(ui.checked()=={decoy}, 'Invert did not replace the current selection')
            ui.click('复制原文')
        observe('inverted-selection',invert,decoy)
        def clear():
            ui.click('暂存区批量操作'); ui.click('取消选择')
            ui.wait('no remaining current-item actions',lambda:not ui.checked() and not ui.controls('复制原文'),5)
        observe('empty-selection',clear,None,unchanged=True)

        ui.action(note,'整理首尾空白'); full='\n'.join(s.strip() for s in text.splitlines())
        require(ui.find('本地处理结果').text.replace('\u2029','\n')==full,'Wrong source in result dialog')
        ui.click('本地处理结果',action=False); ui.key('ctrl+Home'); ui.key('Down'); ui.key('Home'); ui.key('shift+End')
        ui.find('复制选文',action=True); result['selectionScreenshot']=ui.capture('highlighted-result')
        observe('result-selected-line',lambda:ui.click('复制选文'),'Chosen second line')
        ui.click('本地处理结果',action=False); ui.key('ctrl+Home')
        observe('result-all',lambda:ui.click('复制结果'),full); ui.click('关闭'); ui.absent('本地处理结果')

        link = 'https://papers.invalid/Blue%20Notes.pdf?item=A%2FB#Leaf'; link_name='Blue Notes.pdf'
        ui.stage_text(link,link_name)
        for key,label,wanted in [('raw-link','复制原文',link),('link-name','复制名称',link_name),
                                 ('markdown','复制 Markdown 链接','['+link_name+'](<'+link+'>)')]:
            observe(key,lambda:ui.action(link_name,label),wanted)
        require(not ui.controls('复制真实地址'),'An ordinary web URL advertised a decoded target')

        target = 'https://Paper.invalid/Inside%20Tea.txt?part=A%2Fq#Page'
        encoded = 'thunder://'+base64.b64encode(('AA'+target+'ZZ').encode()).decode()
        wrapper_name='Inside Tea.txt'; ui.stage_text(encoded,wrapper_name)
        observe('encoded-original',lambda:ui.action(wrapper_name,'复制原文'),encoded)
        observe('decoded-target',lambda:ui.action(wrapper_name,'复制真实地址'),target)
        bad='thunder://not!base64'; ui.stage_text(bad,bad)
        def unsupported():
            ui.click('内容操作 '+bad)
            ui.wait('invalid wrapper menu is visible', lambda:ui.menu_item('复制名称'),5)
            require(not ui.controls('复制真实地址'),'An invalid wrapper offered a decoded target')
            ui.key('Escape')
        observe('unsupported-format',unsupported,None,unchanged=True)

        f=ui.work/'report 文本.txt'; f.write_text('Private bytes excluded from the name and path.\n'); ui.stage_file(f)
        observe('file-name',lambda:ui.action(f.name,'复制名称'),f.name)
        observe('file-path',lambda:ui.action(f.name,'复制文件路径'),str(f))
        observe('file-reference',lambda:ui.action(f.name,'复制原件'),str(f),urls=[f.as_uri()])
        img=ui.work/'色块 image.png'
        with Image.new('RGBA',(3,2)) as pixels:
            pixels.putdata([(220,23,10,255),(4,91,31,255),(6,70,221,255),
                            (14,22,90,0),(90,2,130,128),(77,88,99,255)])
            pixels.save(img)
        ui.stage_file(img); raw=img.read_bytes(); (out/'original.png').write_bytes(raw)
        observe('image-source-path',lambda:ui.action(img.name,'复制文件路径'),str(img))
        observe('image-original',lambda:ui.action(img.name,'复制原件'),None,image=raw)
        result['status']='passed'
    except Exception as error:
        result['error']={'type':type(error).__name__,'message':str(error)[:800]}
        if getattr(ui,'xid',None) and ui.main.poll() is None:
            result['failureScreen']=ui.capture('failure')
            result['controls']=[{'name':n.name,'rect':n.rect,'enabled':n.enabled} for n in ui.nodes() if n.name]
        raise
    finally:
        ui.close()
        (out/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
