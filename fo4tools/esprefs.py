# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 fallchildren
"""Bounded Fallout 4 FormID traversal and append-only master editing.

Layouts/conditional-field rules adapted from xEdit's MPL-2.0
Core/wbDefinitionsFO4.pas (see LICENSES/esprefs-NOTICE.txt). No GUI dependency.
This is not a complete xEdit replacement: selected fields in the record families
below and plain VMAD/quest VMAD are supported; unknown families/layouts
raise before any mutation. Opaque bytes/strings/numbers are never searched and
rewritten as if they were references. Callers should independently audit schema
coverage for their input, especially before adding a new record family.
"""
import json
import struct
from pathlib import Path
from . import espwrite as W

SUPPORTED = set('ADDN ARMA ARMO BOOK CELL COBJ ENCH GLOB IMAD INNR KYWD LENS LIGH MGEF MISC MSWP MUSC NOTE OMOD QUST REFR SCEN SNDR SOPM TERM WRLD'.split())
# These are context-specific fields: MODL is a FormID on ARMO, but a filename
# on e.g. BOOK/ADDN. Do not generalize a subrecord signature across record types.
SINGLE = {
    'ADDN': {'LNAM'}, 'ARMO': {'INRD','EITM','PTRN','RNAM','ETYP','YNAM','ZNAM'},
    'ARMA': {'RNAM','ONAM','NAM0','NAM1','NAM2','NAM3','SNDD'}, 'BOOK': {'INAM','PTRN','YNAM','ZNAM'},
    'COBJ': {'CNAM','BNAM'}, 'ENCH': {'EFID'}, 'LIGH': {'LNAM','SNAM'},
    'MISC': {'PTRN','YNAM','ZNAM'}, 'NOTE': {'SNAM','PTRN','YNAM','ZNAM'},
    'OMOD': {'LNAM'}, 'QUST': {'XNAM','ALFR','ALFL','ALCO'},
    'SCEN': {'PNAM','HTID','DMAX'}, 'SNDR': {'GNAM','SNAM','ONAM','DNAM'},
    'SOPM': {'ENAM'}, 'TERM': {'PTRN','TNAM'}, 'REFR': {'NAME','XOWN','XGLB'},
}
ARRAYS = {'ARMO': {'APPR','KWDA','MODL'}, 'ARMA': {'MODL'}, 'COBJ': {'FNAM'},
          'INNR': {'KWDA'}, 'MISC': {'KWDA'}, 'OMOD': {'MNAM','FNAM'}, 'MUSC': {'TNAM'}}
CONDITIONS = json.loads(Path(__file__).with_name('fo4_condition_params.json').read_text())
FORM_PARAMS = set('ptActor ptActorBase ptActorValue ptAssociationType ptBaseEffect ptBaseObject ptCell ptClass ptDamageType ptEffectItem ptEncounterZone ptEquipType ptEventData ptFaction ptFactionNull ptFormList ptFurniture ptGlobal ptIdleForm ptKeyword ptLocation ptLocationRefType ptOwner ptPackage ptPerk ptQuest ptRace ptReference ptRegion ptScene ptVoiceType ptWeather ptWorldSpace'.split())


class Cursor:
    def __init__(self, data): self.data, self.pos = data, 0
    def take(self, n):
        if n < 0 or self.pos + n > len(self.data): raise ValueError('Truncated reference-bearing structure')
        start = self.pos; self.pos += n; return start
    def read(self, fmt):
        return struct.unpack_from('<' + fmt, self.data, self.take(struct.calcsize('<' + fmt)))[0]
    def string(self):
        size = self.read('H'); start = self.take(size); return self.data[start:start+size]
    def done(self):
        if self.pos != len(self.data): raise ValueError('Unsupported trailing structure data')


def _properties(c, count, fmt, refs, depth=0):
    if depth > 16: raise ValueError('VMAD nesting exceeds limit')
    def value(kind):
        if kind == 1:
            start = c.take(8); refs.append(start + (4 if fmt == 2 else 0))
        elif kind == 2: c.string()
        elif kind in (3, 4): c.take(4)
        elif kind == 5: c.take(1)
        elif kind in (0, 6): pass
        elif kind == 7: _properties(c, c.read('I'), fmt, refs, depth + 1)
        elif kind in (11,12,13,14,15,17):
            count = c.read('I')
            if count > len(c.data): raise ValueError('Invalid VMAD array count')
            for _ in range(count): value(kind - 10)
        elif kind == 16:
            if c.read('I'): raise ValueError('Nonempty VMAD variable array unsupported')
        else: raise ValueError('Unknown VMAD value type: ' + str(kind))
    for _ in range(count):
        c.string(); kind = c.read('B'); c.take(1); value(kind)


def _script(c, fmt, refs, optional=False):
    name = c.string()
    if name or not optional:
        c.take(1); _properties(c, c.read('H'), fmt, refs)


def vmad_offsets(data, record_type):
    c = Cursor(data); refs = []
    version, fmt, count = c.read('H'), c.read('H'), c.read('H')
    if version not in (5,6) or fmt not in (1,2): raise ValueError('Unsupported VMAD version/object format')
    for _ in range(count): _script(c, fmt, refs)
    if c.pos < len(data):
        if record_type != 'QUST': raise ValueError('VMAD fragment layout unsupported for ' + record_type)
        if c.read('B') != 3: raise ValueError('Unsupported quest fragment version')
        fragments = c.read('H'); _script(c, fmt, refs, optional=True)
        for _ in range(fragments):
            c.take(9); c.string(); c.string()
        for _ in range(c.read('H')):
            start = c.take(8); refs.append(start + (4 if fmt == 2 else 0))
            alias_version, alias_fmt = c.read('H'), c.read('H')
            if alias_version not in (5,6) or alias_fmt not in (1,2): raise ValueError('Unsupported alias VMAD')
            for _ in range(c.read('H')): _script(c, alias_fmt, refs)
    c.done(); return refs


def condition_offsets(data):
    if len(data) != 32: raise ValueError('Expected 32-byte FO4 CTDA')
    flags = data[0]; func = struct.unpack_from('<H',data,8)[0]
    if str(func) not in CONDITIONS: raise ValueError('Unknown condition function: ' + str(func))
    # Event-dependent polymorphic parameters need their own schema, not guessing.
    params = CONDITIONS[str(func)]
    if 'ptEvent' in params: raise ValueError('Event-dependent condition parameters unsupported')
    refs = [4] if flags & 4 else []
    run_on = struct.unpack_from('<I',data,20)[0]
    for i, kind in enumerate(params):
        if kind in FORM_PARAMS:
            if kind in ('ptReference','ptActor','ptPackage') and flags & 10:
                if not (i == 0 and func == 161 and run_on == 5): continue
            refs.append(12 + 4*i)
    if run_on in (2,4): refs.append(24)
    return refs


def _mod_properties(c, count, refs):
    for _ in range(count):
        start = c.take(24); kind = c.data[start]
        if kind not in range(7) or kind == 3: raise ValueError('Unsupported OMOD property value type')
        if kind in (4,6): refs.append(start + 12)


def mod_offsets(data, template=False):
    c = Cursor(data); refs = []
    includes, props = c.read('I'), c.read('I')
    if template:
        c.take(7)
        for _ in range(c.read('B')): refs.append(c.take(4))
        c.take(2)
    else:
        c.take(8); refs.append(c.take(4))  # flags/type/rank, then attach point
        for _ in range(c.read('I')): refs.append(c.take(4))
        c.take(8 * c.read('I'))  # opaque legacy items, not typed FormIDs
    for _ in range(includes): refs.append(c.take(7))
    _mod_properties(c, props, refs)
    c.done(); return refs


def reference_offsets(record_type, sig, data):
    """Return byte positions of typed FormIDs, never positions found by scanning."""
    if record_type not in SUPPORTED: raise ValueError('Unsupported record family: ' + record_type)
    if sig == 'VMAD': return vmad_offsets(data, record_type)
    if sig == 'CTDA': return condition_offsets(data)
    if sig == 'OBTS': return mod_offsets(data, template=True)
    if record_type == 'OMOD' and sig == 'DATA': return mod_offsets(data)
    if sig == 'KWDA' or sig in ARRAYS.get(record_type, set()):
        if len(data) % 4: raise ValueError('Misaligned FormID array')
        return list(range(0,len(data),4))
    if sig in SINGLE.get(record_type, set()):
        if len(data) != 4: raise ValueError('Expected one FormID: '+record_type+'.'+sig)
        return [0]
    if (record_type, sig) in {('COBJ','FVPA'),('MISC','CVPA')}:
        if len(data) % 8: raise ValueError('Misaligned component/count array')
        return list(range(0,len(data),8))
    if record_type == 'MGEF' and sig == 'SNDD':
        if len(data) % 8: raise ValueError('Misaligned sound/type array')
        return list(range(4,len(data),8))
    return []


def remap_formids(tree, indices):
    """Remap file-relative master indices, preserving all low 24-bit identities.

    All schemas are parsed and edits prepared before mutating the tree. This is
    deliberately bounded traversal; no compacting, sorting, fuzzy ID detection,
    filename rewriting, or rewriting of arbitrary payload integers takes place.
    """
    if any(not 0 <= k <= 253 or not 0 <= v <= 253 for k,v in indices.items()):
        raise ValueError('Expected file-relative master indices, not runtime ESL indices')
    def mapped(fid):
        if fid in (0,0xFFFFFFFF): return fid
        return (indices.get(fid >> 24, fid >> 24) << 24) | (fid & 0xFFFFFF)
    edits = []; ids = []
    for record in tree.walk():
        if record.sig not in SUPPORTED: raise ValueError('Unsupported record family: '+record.sig)
        ids.append(mapped(record.fid)); edits.append((record,'fid',mapped(record.fid)))
        for s in record.subs:
            raw = bytearray(s.payload)
            for offset in reference_offsets(record.sig,s.sig,raw):
                value = struct.unpack_from('<I',raw,offset)[0]
                struct.pack_into('<I',raw,offset,mapped(value))
            edits.append((s,'payload',bytes(raw)))
    if len(ids) != len(set(ids)): raise ValueError('Reference remap would collide record identities')
    def groups(items):
        for it in items:
            if isinstance(it,W.Group):
                if it.group_type in (1,6,7,8,9,10):
                    value = struct.unpack('<I',it.label)[0]
                    edits.append((it,'label',struct.pack('<I',mapped(value))))
                groups(it.items)
    groups(tree.items)
    for obj, attribute, value in edits: setattr(obj,attribute,value)


def add_masters(tree, names):
    """Append missing masters without reordering old ones or changing local IDs."""
    old = tree.masters(); extra = []; seen = {s.casefold() for s in old}
    for name in names:
        if not name or any(c in name for c in '/\\\0') or not name.lower().endswith(('.esm','.esp','.esl')):
            raise ValueError('Expected a plugin filename, not a path')
        name.encode('ascii')
        if name.casefold() not in seen: extra.append(name); seen.add(name.casefold())
    if not extra: return []
    if len(old) + len(extra) > 253: raise ValueError('Too many masters')
    remap_formids(tree,{len(old):len(old)+len(extra)})
    at = max((i+2 for i,s in enumerate(tree.header.subs) if s.sig == 'MAST'),default=len(tree.header.subs))
    subs = []
    for name in extra: subs += [W.Subrecord('MAST',name.encode('ascii')+b'\0'),W.Subrecord('DATA',bytes(8))]
    tree.header.subs[at:at] = subs
    return extra
