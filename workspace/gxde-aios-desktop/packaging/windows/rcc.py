"""Bind compiled Qt RCC v2/v3 tree entries to payloads in mapped PE data.

Qt 6 RCC emits 22-byte tree nodes and separate name/data arrays. Native
qRegisterResourceData call arguments bind each triple before tree traversal;
PE overlays/certificate bytes are never resource providers. Static call-site
decoding does not establish that an initializer or the QML engine ran.
"""
import hashlib
import mmap
from pathlib import PurePosixPath
import struct
import zlib

from pe import _PE
from pe_resources import registration_arguments
from qt_layout import _relative, _rcc_name, _qml_imports

_NODE = struct.Struct('>IHIIQ')
_U32 = struct.Struct('>I')
_U16 = struct.Struct('>H')
_MAX_RESOURCE = 64 * 1024 * 1024


class _CandidateError(ValueError):
    """An explicitly registered collection failed structural/content validation."""


class _RCC:
    def __init__(self, image, ranges, entries):
        self.image = image
        self.ranges = ranges
        self.entries = {entry['url']: entry for entry in entries}

    def span(self, offset, size):
        for start, end, rva in self.ranges:
            if start <= offset and size >= 0 and offset + size <= end:
                return start, end, rva
        raise _CandidateError('RCC offset/length escapes mapped initialized PE data')

    def rva(self, offset):
        start, _, rva = self.span(offset, 1)
        return rva + offset - start


    def name(self, base, offset):
        position = base + offset
        self.span(position, 6)
        length = _U16.unpack_from(self.image, position)[0]
        size = 6 + length * 2
        self.span(position, size)
        try:
            name = self.image[position + 6:position + size].decode('utf-16-be')
            if not name or _relative(name, 'RCC name') != name or len(PurePosixPath(name).parts) != 1 or name == '.':
                raise _CandidateError('invalid RCC path component')
        except (UnicodeError, ValueError) as error:
            raise _CandidateError(f'invalid RCC name: {error}') from error
        record = _rcc_name(name)
        if self.image[position:position + size] != record:
            raise _CandidateError('invalid RCC name-table hash')
        return name, size, _U32.unpack_from(record, 2)[0]

    def tree(self, base, names):
        _, end, _ = self.span(base, _NODE.size)
        limit = min((end - base) // _NODE.size, 65536)
        root_name, flags, count, first, _ = _NODE.unpack_from(self.image, base)
        if root_name != 0 or flags != 2 or not 0 < count < limit or first != 1:
            raise _CandidateError('invalid RCC root')
        todo, seen, names_used, files = [(0, ())], set(), {}, []
        while todo:
            index, path = todo.pop()
            if index in seen or index >= limit:
                raise _CandidateError('cyclic, overlapping or oversized RCC tree')
            seen.add(index)
            node = base + index * _NODE.size
            name_offset, flags, value, offset, _ = _NODE.unpack_from(self.image, node)
            if flags == 2:
                if offset <= index or offset + value > limit:
                    raise _CandidateError('RCC child range escapes the tree')
                previous_hash = -1
                for child in range(offset, offset + value):
                    child_name_offset = _U32.unpack_from(self.image, base + child * _NODE.size)[0]
                    name, size, name_hash = self.name(names, child_name_offset)
                    names_used[child_name_offset] = size
                    if name_hash < previous_hash:
                        raise _CandidateError('RCC children are not sorted by resource-name hash')
                    previous_hash = name_hash
                    todo.append((child, (*path, name)))
            elif flags in (0, 1, 4):
                url = ':/' + '/'.join(path)
                territory, language = value >> 16, value & 0xffff
                if url in self.entries and (territory, language) != (0, 1):
                    raise _CandidateError(f'{url}: unexpected localized RCC entry')
                files.append({'url': url, 'node': node, 'offset': offset, 'flags': flags})
            else:
                raise _CandidateError('unsupported RCC node flags')
        if seen != set(range(len(seen))):
            raise _CandidateError('RCC tree contains unreferenced node gaps')
        names_size = 0
        for offset, size in sorted(names_used.items()):
            if offset != names_size:
                raise _CandidateError('RCC name table is not a complete contiguous array')
            names_size += size
        tree_end = base + len(seen) * _NODE.size
        if base < names + names_size and names < tree_end:
            raise _CandidateError('RCC tree and name arrays overlap')
        urls = [entry['url'] for entry in files]
        if len(urls) != len(set(urls)):
            raise _CandidateError('duplicate RCC URL entries are ambiguous')
        return files, tree_end, names_size


    def payload(self, node, position, stored):
        entry = self.entries[node['url']]
        expected = entry['bytes']
        origin = node['url']

        def inspect(content):
            if len(content) != expected:
                raise _CandidateError(f'{origin}: RCC tree-mapped payload size mismatch')
            digest = hashlib.sha256(content).hexdigest()
            if digest != entry['sha256']:
                raise _CandidateError(f'{origin}: RCC tree-mapped payload size/SHA-256 mismatch')
            imports = _qml_imports(content) if origin.endswith('.qml') else set()
            return digest, imports

        with memoryview(self.image)[position + 4:position + 4 + stored] as block:
            if node['flags'] == 0:
                return inspect(block)
            if node['flags'] == 1:
                if stored < 5 or _U32.unpack_from(block)[0] != expected:
                    raise _CandidateError(f'{origin}: invalid RCC zlib uncompressed size')
                decoder = zlib.decompressobj()
                try:
                    content = decoder.decompress(block[4:], expected + 1)
                except zlib.error as error:
                    raise _CandidateError(f'{origin}: invalid RCC zlib payload') from error
                if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
                    raise _CandidateError(f'{origin}: incomplete or trailing RCC zlib data')
            else:
                try:
                    import zstandard
                except ImportError as error:
                    raise ValueError(f'{origin}: zstd RCC contents require the host Python zstandard package; no target code is loaded') from error
                try:
                    size = zstandard.frame_content_size(block)
                    if size not in (expected, zstandard.CONTENTSIZE_UNKNOWN):
                        raise _CandidateError(f'{origin}: RCC zstd frame size differs from the manifest')
                    content = zstandard.ZstdDecompressor().decompress(block, max_output_size=expected, allow_extra_data=False)
                except zstandard.ZstdError as error:
                    raise _CandidateError(f'{origin}: invalid RCC zstd payload') from error
            return inspect(content)

    def bind(self, tree, tree_end, names, names_size, data, files):
        cursor, imports, members = 0, set(), []
        for node in sorted(files, key=lambda entry: entry['offset']):
            if node['offset'] != cursor:
                raise _CandidateError(f'{node["url"]}: RCC data offsets overlap or leave gaps')
            position = data + cursor
            self.span(position, 4)
            stored = _U32.unpack_from(self.image, position)[0]
            self.span(position, 4 + stored)
            if node['url'] in self.entries:
                digest, dependencies = self.payload(node, position, stored)
                imports.update(dependencies)
                members.append({'url': node['url'], 'treeNodeRva': self.rva(node['node']),
                                'dataRva': self.rva(position), 'sha256': digest,
                                'bytes': self.entries[node['url']]['bytes'],
                                'compression': {0: 'none', 1: 'zlib', 4: 'zstd'}[node['flags']]})
            cursor += 4 + stored
        self.span(data, cursor)
        if ((data < tree_end and tree < data + cursor)
                or (data < names + names_size and names < data + cursor)):
            raise _CandidateError('RCC data overlaps its tree/name arrays')
        return imports, members


def audit_resources(path, entries, architecture):
    if any(entry['bytes'] > _MAX_RESOURCE for entry in entries):
        raise ValueError(f'{path.name}: embedded input exceeds the 64 MiB resource audit limit')
    with path.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as image:
        pe = _PE(image, path, architecture)
        rcc = _RCC(image, pe.readable_data, entries)
        collections = {}
        for registration in registration_arguments(pe):
            key = tuple(registration[field] for field in ('version', 'treeRva', 'namesRva', 'dataRva'))
            collections.setdefault(key, set()).add(registration['callRva'])
        bindings, imports = {}, set()
        for (version, tree_rva, names_rva, data_rva), calls in sorted(collections.items()):
            try:
                tree = pe.mapped_chunk(tree_rva, 'registered RCC tree')[0]
                names = pe.mapped_chunk(names_rva, 'registered RCC names')[0]
                data = pe.mapped_chunk(data_rva, 'registered RCC data')[0]
                files, tree_end, names_size = rcc.tree(tree, names)
                if not any(node['url'] in rcc.entries for node in files):
                    continue
                dependencies, members = rcc.bind(tree, tree_end, names, names_size, data, files)
            except ValueError as error:
                raise ValueError(f'{path.name}: registered RCC collection at RVA 0x{tree_rva:x}: {error}') from error
            imports.update(dependencies)
            for member in members:
                member.update({'treeRva': tree_rva, 'namesRva': names_rva, 'dataArrayRva': data_rva,
                               'rccVersion': version, 'registrationCallRvas': sorted(calls)})
                if member['url'] in bindings:
                    raise ValueError(f'{path.name}: multiple registered RCC providers for {member["url"]}')
                bindings[member['url']] = member
        for entry in entries:
            if entry['url'] not in bindings:
                raise ValueError(f'{path.name}: embedded resource {entry["url"]}: no registered mapped RCC tree/name/data binding')
        return sorted(imports), [bindings[url] for url in sorted(bindings)]
