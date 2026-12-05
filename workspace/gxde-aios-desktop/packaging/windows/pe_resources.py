"""Read native Windows RCC registration arguments without executing target code.

Capstone decodes only PE exception-table functions that reference the QtCore
qRegisterResourceData import/thunk. Unknown argument values fail closed; array
triples are never assembled from unrelated byte signatures or COFF symbols.
"""
from bisect import bisect_right
import re
import struct

from pe import _DIRECTORY, _IMPORT, _U32, _U64


def _directory(pe, index):
    if index >= pe.directory_count:
        return 0, 0
    return pe.file_fields(_DIRECTORY, pe.directory_offset + index * _DIRECTORY.size, 'PE directory')


def _import_slots(pe):
    rva, size = _directory(pe, 1)
    slots = set()
    for offset in range(0, size - _IMPORT.size + 1, _IMPORT.size):
        lookup, _, _, name, iat = pe.rva_fields(_IMPORT, rva + offset, 'import descriptor')
        if not any((lookup, name, iat)):
            break
        if pe.dll_name(name) != 'qt6core.dll':
            continue
        for index in range(65536):
            entry = pe.rva_fields(_U64, (lookup or iat) + index * 8, 'import lookup')[0]
            if not entry:
                break
            if entry & (1 << 63):
                continue
            position, available = pe.mapped_chunk(entry + 2, 'import symbol')
            end = pe.data.find(b'\0', position, position + min(available, 1024))
            if end < 0:
                raise pe.error('unterminated import symbol')
            symbol = pe.data[position:end]
            if b'qRegisterResourceData' in symbol:
                slots.add(pe.image_base + iat + index * 8)
        else:
            raise pe.error('unterminated QtCore import lookup table')
    if not slots:
        raise pe.error('missing Qt6Core qRegisterResourceData import; cannot bind embedded RCC arrays')
    return slots


def _functions(pe):
    rva, size = _directory(pe, 3)
    stride = 12 if pe.architecture == 'x64' else 8
    if not rva or not size or size % stride:
        raise pe.error('RCC argument decoding requires a valid native PE exception-function table')
    result = []
    layout = struct.Struct('<III' if stride == 12 else '<II')
    for offset in range(0, size, stride):
        fields = pe.rva_fields(layout, rva + offset, 'exception function')
        if not any(fields):
            continue
        begin = fields[0]
        if stride == 12:
            end = fields[1]
        else:
            unwind = fields[1]
            flag = unwind & 3
            if flag in (1, 2):
                length = (unwind >> 2) & 0x7ff
            elif flag == 0:
                length = pe.rva_fields(_U32, unwind, 'ARM64 unwind header')[0] & 0x3ffff
            else:
                raise pe.error('reserved ARM64 unwind flag')
            end = begin + 4 * length
        if end <= begin or end > pe.image_size:
            raise pe.error('invalid exception-function code range')
        result.append((pe.image_base + begin, pe.image_base + end))
    return sorted(result)


def _register(name):
    if name in ('xzr', 'wzr'):
        return 'zero', 64
    if name in ('fp', 'lr'):
        return ('x29' if name == 'fp' else 'x30'), 64
    if re.fullmatch(r'[xw]\d+', name):
        return 'x' + name[1:], 32 if name[0] == 'w' else 64
    if re.fullmatch(r'r\d+[dwb]?', name):
        suffix = name[-1]
        return (name[:-1], {'d': 32, 'w': 16, 'b': 8}[suffix]) if suffix in 'dwb' else (name, 64)
    if name in ('eax', 'ebx', 'ecx', 'edx', 'esi', 'edi', 'ebp', 'esp'):
        return 'r' + name[1:], 32
    for stem, names in (('rax', ('ax', 'al', 'ah')), ('rbx', ('bx', 'bl', 'bh')),
                        ('rcx', ('cx', 'cl', 'ch')), ('rdx', ('dx', 'dl', 'dh')),
                        ('rsi', ('si', 'sil')), ('rdi', ('di', 'dil')),
                        ('rbp', ('bp', 'bpl')), ('rsp', ('sp', 'spl'))):
        if name in names:
            return stem, 16 if name == names[0] else 8
    return name, 64


def _reg_value(instruction, register, state):
    key, _ = _register(instruction.reg_name(register))
    return 0 if key == 'zero' else state.get(key)


def _address(instruction, memory, state):
    base_name = instruction.reg_name(memory.base) if memory.base else ''
    if base_name in ('rip', 'eip'):
        base = instruction.address + instruction.size
    else:
        base = _reg_value(instruction, memory.base, state) if memory.base else 0
    index = _reg_value(instruction, memory.index, state) if memory.index else 0
    if not isinstance(base, int) or not isinstance(index, int):
        return None
    return base + index * getattr(memory, 'scale', 1) + memory.disp


def _load(pe, address, slots, width=8):
    if not isinstance(address, int):
        return None
    if address in slots:
        return ('import', address)
    rva = address - pe.image_base
    if not 0 <= rva < pe.image_size:
        return None
    try:
        return pe.rva_fields(_U32 if width == 4 else _U64, rva, 'constant pointer')[0]
    except ValueError:
        return None  # An unresolved runtime value is not a resource-array address.


def _advance(pe, instruction, state, slots, cs):
    operands, mnemonic = instruction.operands, instruction.mnemonic
    value, destination = None, None
    if operands and operands[0].type == cs.CS_OP_REG:
        destination = operands[0].reg

    def operand_value(operand):
        if operand.type == cs.CS_OP_IMM:
            shift = getattr(getattr(operand, 'shift', None), 'value', 0)
            return operand.imm << shift
        if operand.type == cs.CS_OP_REG:
            return _reg_value(instruction, operand.reg, state)
        if operand.type == cs.CS_OP_MEM:
            width = 4 if destination and _register(instruction.reg_name(destination))[1] == 32 else 8
            return _load(pe, _address(instruction, operand.mem, state), slots, width)
        return None

    if len(operands) == 2 and mnemonic in ('mov', 'movz', 'movabs'):
        value = operand_value(operands[1])
    elif len(operands) == 2 and mnemonic in ('adr', 'adrp'):
        value = operands[1].imm
    elif len(operands) == 2 and mnemonic == 'lea' and operands[1].type == cs.CS_OP_MEM:
        value = _address(instruction, operands[1].mem, state)
    elif len(operands) == 2 and mnemonic in ('ldr', 'ldur'):
        value = operand_value(operands[1]) if operands[1].type == cs.CS_OP_MEM else _load(pe, operands[1].imm, slots)
    elif mnemonic in ('add', 'sub') and len(operands) in (2, 3):
        left = operand_value(operands[0 if len(operands) == 2 else 1])
        right = operand_value(operands[-1])
        if isinstance(left, int) and isinstance(right, int):
            value = left + right if mnemonic == 'add' else left - right
    elif mnemonic == 'movk' and len(operands) == 2:
        old = _reg_value(instruction, destination, state)
        shift = operands[1].shift.value
        if isinstance(old, int):
            value = (old & ~(0xffff << shift)) | (operands[1].imm << shift)
    elif mnemonic == 'xor' and len(operands) == 2 and operands[0].type == operands[1].type == cs.CS_OP_REG and operands[0].reg == operands[1].reg:
        value = 0
    for register in instruction.regs_access()[1]:
        state.pop(_register(instruction.reg_name(register))[0], None)
    if destination is not None and value is not None:
        key, bits = _register(instruction.reg_name(destination))
        if bits >= 32:
            state[key] = value & ((1 << bits) - 1) if isinstance(value, int) else value


def registration_arguments(pe):
    try:
        import capstone as cs
    except ImportError as error:
        raise pe.error('RCC registration decoding requires the host Python capstone package; no target code is executed') from error
    architecture = cs.CS_ARCH_X86 if pe.architecture == 'x64' else cs.CS_ARCH_ARM64
    decoder = cs.Cs(architecture, cs.CS_MODE_64 if pe.architecture == 'x64' else cs.CS_MODE_ARM)
    decoder.detail = True
    slots = _import_slots(pe)
    functions = _functions(pe)
    starts = [begin for begin, _ in functions]
    thunks, candidates = set(), set()

    def add_function(address, *, required=True):
        index = bisect_right(starts, address) - 1
        if index >= 0 and address < functions[index][1]:
            candidates.add(functions[index])
        elif required:
            raise pe.error(f'RCC reference at RVA 0x{address - pe.image_base:x} has no native exception-function boundary')

    def code_address(start, rva, offset):
        return pe.image_base + rva + offset - start

    for start, end, rva in pe.executable_code:
        if pe.architecture == 'x64':
            position = pe.data.find(b'\xff\x25', start, end)
            while position >= 0:
                if position + 6 <= end:
                    address = code_address(start, rva, position)
                    pointer = address + 6 + struct.unpack_from('<i', pe.data, position + 2)[0]
                    if pointer in slots:
                        thunks.add(address)
                        if position > start and pe.data[position - 1] == 0x48:
                            thunks.add(address - 1)
                        if pe.data[max(start, position - 4):position] == b'\xf3\x0f\x1e\xfa':
                            thunks.add(address - 4)
                position = pe.data.find(b'\xff\x25', position + 1, end)
        else:
            for position in range(start + 8, end - 3, 4):
                word = _U32.unpack_from(pe.data, position)[0]
                if word & 0xfffffc1f != 0xd61f0000:  # BR Xn import veneer
                    continue
                address = code_address(start, rva, position - 8)
                instructions = list(decoder.disasm(pe.data[position - 8:position + 4], address))
                if len(instructions) != 3 or instructions[-1].mnemonic != 'br':
                    continue
                state = {}
                for instruction in instructions[:-1]:
                    _advance(pe, instruction, state, slots, cs)
                target = _reg_value(instructions[-1], instructions[-1].operands[0].reg, state)
                if target in {('import', slot) for slot in slots}:
                    thunks.add(address)
    for start, end, rva in pe.executable_code:
        if pe.architecture == 'x64':
            for pattern in (b'\xe8', b'\xff\x15', b'\x8b'):
                position = pe.data.find(pattern, start, end)
                while position >= 0:
                    address = code_address(start, rva, position)
                    referenced = False
                    if pattern == b'\xe8' and position + 5 <= end:
                        referenced = address + 5 + struct.unpack_from('<i', pe.data, position + 1)[0] in thunks
                    elif pattern == b'\xff\x15' and position + 6 <= end:
                        referenced = address + 6 + struct.unpack_from('<i', pe.data, position + 2)[0] in slots
                    elif pattern == b'\x8b' and position + 6 <= end and pe.data[position + 1] & 0xc7 == 5:
                        referenced = address + 6 + struct.unpack_from('<i', pe.data, position + 2)[0] in slots
                    if referenced:
                        add_function(address)
                    position = pe.data.find(pattern, position + 1, end)
        else:
            pages = {slot & ~0xfff for slot in slots}
            for position in range(start, end - 3, 4):
                word = _U32.unpack_from(pe.data, position)[0]
                address = code_address(start, rva, position)
                if word & 0xfc000000 == 0x94000000:  # BL immediate
                    displacement = word & 0x3ffffff
                    if displacement & 0x2000000:
                        displacement -= 0x4000000
                    if address + 4 * displacement in thunks:
                        add_function(address)
                elif word & 0x9f000000 == 0x90000000:  # ADRP of the import page
                    immediate = ((word >> 5) & 0x7ffff) << 2 | ((word >> 29) & 3)
                    if immediate & 0x100000:
                        immediate -= 0x200000
                    if (address & ~0xfff) + (immediate << 12) in pages:
                        # Import veneers themselves do not need unwind metadata.
                        if address not in thunks:
                            add_function(address, required=False)
    bindings = []
    for begin, end in sorted(candidates):
        if not any(pe.image_base + rva <= begin and end <= pe.image_base + rva + stop - start
                   for start, stop, rva in pe.executable_code):
            raise pe.error('RCC initializer is not contained in mapped executable PE data')
        offset, available = pe.mapped_chunk(begin - pe.image_base, 'RCC initializer code')
        if end - begin > available:
            raise pe.error('RCC initializer crosses unbacked code data')
        state = {}
        for instruction in decoder.disasm(pe.data[offset:offset + end - begin], begin):
            if instruction.group(cs.CS_GRP_CALL):
                operand = instruction.operands[0]
                if operand.type == cs.CS_OP_IMM:
                    matched = operand.imm in thunks
                elif operand.type == cs.CS_OP_MEM:
                    matched = _address(instruction, operand.mem, state) in slots
                else:
                    matched = _reg_value(instruction, operand.reg, state) in {('import', slot) for slot in slots}
                if matched:
                    arguments = ('rcx', 'rdx', 'r8', 'r9') if pe.architecture == 'x64' else ('x0', 'x1', 'x2', 'x3')
                    values = [state.get(register) for register in arguments]
                    if values[0] not in (2, 3) or any(not isinstance(value, int) for value in values):
                        raise pe.error(f'cannot resolve RCC registration arguments at RVA 0x{instruction.address - pe.image_base:x}')
                    bindings.append({'version': values[0], 'callRva': instruction.address - pe.image_base,
                                     'treeRva': values[1] - pe.image_base, 'namesRva': values[2] - pe.image_base,
                                     'dataRva': values[3] - pe.image_base})
                volatile = ('rax', 'rcx', 'rdx', 'r8', 'r9', 'r10', 'r11') if pe.architecture == 'x64' else tuple(f'x{i}' for i in range(19))
                for register in volatile:
                    state.pop(register, None)
            elif instruction.group(cs.CS_GRP_JUMP) or instruction.group(cs.CS_GRP_RET):
                state.clear()
            else:
                _advance(pe, instruction, state, slots, cs)
    if not bindings:
        raise pe.error('no statically resolved native qRegisterResourceData call sites')
    return bindings
