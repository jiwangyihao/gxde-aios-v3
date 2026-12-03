"""The navigation grid can handle a drag gesture, but must never claim its content."""
from attachments.desktop import _run
from attachments.verify import require


def center(node):
    x, y, width, height = node.rect
    return x + width // 2, y + height // 2


def exercise(proof):
    from portal_popup_x11 import PORTAL, SOURCE

    portal = proof.manual()
    gate = proof.control(PORTAL, '窗口跃迁区', action=False)
    for name in ('gate', 'tile'):
        row = {'step': 'early-release-' + name, 'portal': portal}
        proof.result['steps'].append(row)
        source_button = proof.control(SOURCE, '拖入原始文件')
        _run('xdotool', 'windowactivate', '--sync', proof.source_xid)
        old = len(proof.read_source())
        x, y = center(source_button)
        _run('xdotool', 'mousemove', x, y, 'mousedown', 1)
        proof.down = True
        try:
            _run('xdotool', 'mousemove', x + 36, y)
            proof.until(lambda: len(proof.read_source()) == old + 1 and proof.native.selection(),
                        'Independent Qt drag did not start')
            offered = proof.source_rows[old]
            require(offered['event'] == 'drag-started' and offered['urls'] == [proof.file.as_uri()],
                    'Wrong external file offer')
            _run('xdotool', 'mousemove', *center(gate))
            proof.control(PORTAL, '取消窗口选择')  # Disabled until the real gate admits the drag.
            tile = proof.control(PORTAL, '切换到窗口：' + SOURCE)
            held = proof.native.snapshot()
            require(held['button1Down'] and held['xdndOwner'] and held['focusPid'] == proof.source.pid,
                    'The grid must keep the drag and source focus intact')
            # Move + release in one physical input sequence, before a tile dwell can select.
            drop_point = center(gate if name == 'gate' else tile)
            _run('xdotool', 'mousemove', *drop_point, 'mouseup', 1)
            proof.down = False
            proof.until(lambda: len(proof.read_source()) > old + 1, 'External QDrag did not return')
            result = proof.source_rows[old + 1]
            row.update(offered=offered, dropPoint=drop_point, sourceReturn=result)
            require(result['event'] == 'drag-finished' and result['sourcePid'] == proof.source.pid
                    and result['dropAction'] == 'ignore', 'Navigation falsely reported a transfer: ' + name)
            proof.until(lambda: not any(n.visible and n.enabled and n.name == '取消窗口选择'
                                       for n in proof.access.in_window(proof.app.pid, PORTAL)),
                        'Grid snapshot survived early release')
            require(proof.window(PORTAL) and proof.native.active() == proof.source_xid,
                    'Early release activated a target or hid the manual Portal')
            proof.original_unchanged()
        finally:
            proof.release_on_exit()
