"""F048: retry the shipping image Save As action after a real write failure."""
import os
from pathlib import Path
import random
import shutil
import subprocess as sp

from PIL import Image, ImageDraw, PngImagePlugin

from native_portal import digest
from portal_download import mount_rows, process_identity, write_result
from portal_factory import FactoryPortal, identity
from verify import require


def private_mounts(root):
    require(os.readlink('/proc/self/ns/mnt') != os.environ['GXDE_OUTER_MNTNS']
            and not any(row['propagation'] for row in mount_rows()), 'Private mounts required')
    sockets = root / 'x11-sockets'
    sockets.mkdir(mode=0o700)
    sockets.chmod(0o1777)
    sp.run(['mount', '--bind', str(sockets), '/tmp/.X11-unix'], check=True, timeout=5)
    require(os.path.samefile(sockets, '/tmp/.X11-unix'), 'Private X11 socket directory required')


def specimen(path, fixture):
    if fixture is not None:
        shutil.copyfile(fixture, path)
    else:
        # The local E1 PNG recipe; the standalone test needs no external artifact repository.
        size = (256, 176)
        image = Image.frombytes('RGB', size, random.Random(48).randbytes(3 * size[0] * size[1]))
        draw = ImageDraw.Draw(image)
        draw.polygon([(11, 98), (49, 15), (90, 98)], fill='#167373')
        draw.ellipse((105, 32, 158, 86), fill='#ac3844')
        draw.text((18, 105), 'E1 / 48', fill='#17293f')
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text('Private-E1-Witness', 'owned-original-48')
        image.save(path, pnginfo=metadata)
    with Image.open(path) as image:
        require(image.format == 'PNG', 'Expected a local PNG specimen')
        image.verify()


def small_destination(directory, image_bytes):
    directory.mkdir(mode=0o700)
    require(os.readlink('/proc/self/ns/mnt') != os.environ['GXDE_OUTER_MNTNS']
            and not any(row['propagation'] for row in mount_rows()), 'Refusing a host mount')
    sp.run(['mount', '-t', 'tmpfs', '-o', 'size=65536,nr_inodes=32,mode=0700,nodev,nosuid,noexec',
            'tmpfs', str(directory)], check=True, timeout=5)
    mounts = [row for row in mount_rows() if row['mountpoint'] == str(directory)]
    info = os.statvfs(directory)
    capacity, free = info.f_blocks * info.f_frsize, info.f_bavail * info.f_frsize
    require(len(mounts) == 1 and mounts[0]['filesystem'] == 'tmpfs' and not mounts[0]['propagation']
            and directory.stat().st_dev != directory.parent.stat().st_dev
            and 0 < free <= capacity <= 65536 < image_bytes, 'No independently bounded destination')
    return {'filesystem': 'tmpfs', 'capacityBytes': capacity, 'availableBytes': free, 'mountId': mounts[0]['id']}


def visible_status(ui, predicate, shot):
    def find():
        for node in ui.nodes():
            text = node.text or node.name
            if text and predicate(text):
                return {'text': text, 'rect': node.rect}
    result = ui.wait('visible Portal status: ' + shot, find, 6)
    result['screen'] = ui.capture(shot)
    return result


def exercise_image_save(args, root):
    out = args.artifacts
    proof = {'feature': 'F048', 'status': 'incomplete', 'phase': 'setup'}
    ui = None
    try:
        ui = FactoryPortal(args, root)
        retained = out / 'source-reference.png'
        specimen(retained, args.fixture)
        original = retained.read_bytes()
        source = root / 'e1-image.png'
        shutil.copyfile(retained, source)
        proof['sample'] = {'file': retained.name, 'bytes': len(original), 'sha256': digest(retained)}
        limited = out / 'limited'
        proof['destination'] = small_destination(limited, len(original))
        ui.launch()
        proof['desktop'] = process_identity(ui, args)
        proof['phase'] = 'manual-drop'
        proof['dragSource'] = ui.start_file_source(source, 'image')
        proof['drag'] = ui.drag_file(source, '暂存区放置区')
        require(proof['drag']['returned']['dropAction'] == 'copy', 'Image drop did not return Copy')
        ui.find('内容操作 ' + source.name, action=True)

        def staged():
            state = ui.saved()
            if state and len(state[1]) == 1 and state[1][0]['name'] == source.name:
                return state[0], state[1][0]
        state_path, row = ui.wait('one persisted image from the URI drop', staged, 5)
        require(row['kind'] == 'image' and row['mime'] == 'image/png' and row['url'] == source.as_uri()
                and row['id'] and row['blob'] and Path(row['blob']).name == row['blob'], 'Not the staged image')
        blob = state_path.parent / 'originals' / row['blob']
        before = identity(blob)
        require(blob.read_bytes() == original and not os.path.samefile(blob, source), 'No independent original')
        source.unlink()  # Only the disposable drag source; subsequent saves must read the staged original.
        ui.stop(ui.drag_source)
        ui.drag_source = None

        def retained_row():
            current_path, current = staged()
            require(current_path == state_path and all(current[k] == row[k] for k in ('id', 'blob', 'name', 'kind', 'mime', 'url'))
                    and not source.exists() and identity(blob) == before and blob.read_bytes() == original,
                    'Save changed the retained original or replaced the staging item')
            ui.find('内容操作 ' + source.name, action=True)
            return {'id': current['id'], 'blob': current['blob'], 'bytes': before['byteLength'], 'sha256': digest(blob)}

        proof['before'] = retained_row()
        proof['phase'] = 'write-failure'
        failed = limited / 'full.png'
        proof['failurePicker'] = ui.picker(source, failed, 'failure-picker', action_label='图片另存为')
        proof['failure'] = visible_status(ui, lambda text: '写入' in text and '未保存' in text
                                         and '可更换路径重试' in text, 'write-failed')
        require(not list(limited.iterdir()), 'Failed write published a file or left a partial')
        proof['failedDirectoryEntries'] = []
        proof['afterFailure'] = retained_row()
        shutil.copyfile(blob, out / 'retained-after-failure.png')
        proof['phase'] = 'retry-different-path'
        dest = out / 'retry' / 'saved.png'
        dest.parent.mkdir(mode=0o700)
        proof['retryPicker'] = ui.picker(source, dest, 'retry-picker', action_label='图片另存为')
        proof['success'] = visible_status(ui, lambda text: text == '已另存图片：' + str(dest), 'saved')
        require(dest.read_bytes() == original and not os.path.samefile(dest, blob)
                and not list(limited.iterdir()), 'Retry did not publish an independent byte-identical image')
        proof['output'] = {'file': str(dest.relative_to(out)), 'bytes': dest.stat().st_size, 'sha256': digest(dest)}
        proof['afterRetry'] = retained_row()
        proof.update(status='passed', phase='complete')
    except Exception as error:
        proof.update(status='failed', error={'type': type(error).__name__, 'message': str(error)})
        raise
    finally:
        if ui is not None:
            ui.close()
        write_result(out, proof)
        print('F048 desktop result:', out / 'result.json', flush=True)
