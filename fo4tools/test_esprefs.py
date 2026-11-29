"""Synthetic reference-layout tests; no game files or xEdit required."""
import copy
import struct
import unittest
from . import esprefs as R, esptree, espwrite as W

OLD, NEW = 0x02000800, 0x04000800
P = lambda n: struct.pack('<I', n)
S = lambda s: struct.pack('<H', len(s)) + s


def tree(*records):
    header = W.Record('TES4', 0, [('HEDR', struct.pack('<fII', 1, 0, 0x801)),
                                 ('MAST', b'Fallout4.esm\0'), ('DATA', bytes(8)),
                                 ('MAST', b'Other.esp\0'), ('DATA', bytes(8))])
    return esptree.Tree(header, [W.Group('MISC', 0, 0, 0, list(records))])


def condition(func=682, flags=0, run_on=0):
    return struct.pack('<B3sfH2sIIIIi', flags, bytes(3), 0., func, bytes(2), OLD, OLD, run_on, OLD, -1)


def prop(kind, data): return S(b'p') + bytes([kind, 1]) + data

def vmad(properties, fmt=2):
    return struct.pack('<3H',6,fmt,1) + S(b'Test') + b'\0' + struct.pack('<H',len(properties)) + b''.join(properties)


def object_value(fid=OLD, fmt=2):
    return b'\0\0\xff\xff' + P(fid) if fmt == 2 else P(fid) + b'\xff\xff\0\0'


class ReferenceTests(unittest.TestCase):
    def remapped(self, sig, sub, data):
        t = tree(W.Record(sig,OLD,[(sub,data)])); R.remap_formids(t,{2:4})
        return next(t.walk()).get_payload(sub)

    def test_context_sensitive_model_field(self):
        self.assertEqual(self.remapped('ARMO','MODL',P(OLD)),P(NEW))
        self.assertEqual(self.remapped('BOOK','MODL',b'mesh'+P(OLD)+b'\0'),b'mesh'+P(OLD)+b'\0')

    def test_numbers_and_strings_are_not_references(self):
        for sig,sub in [('GLOB','FLTV'),('MISC','DATA'),('MISC','EDID'),('TERM','PNAM'),('QUST','ALNA')]:
            self.assertEqual(self.remapped(sig,sub,P(OLD)),P(OLD))

    def test_arrays_and_component_counts(self):
        self.assertEqual(self.remapped('ARMO','APPR',P(OLD)*2),P(NEW)*2)
        self.assertEqual(self.remapped('COBJ','FVPA',P(OLD)*2),P(NEW)+P(OLD))

    def test_omod_typed_property_not_integer_value(self):
        data = struct.pack('<IIBBIBBIIII',0,2,0,0,int.from_bytes(b'ARMO','little'),0,0,OLD,0,0,0)
        # Header has attach point, parent slots, legacy items; the extra zero is
        # omitted below so the properties start at byte 28.
        data = data[:28]
        data += bytes([4,0,0,0,0,0,0,0])+bytes(4)+P(OLD)+P(OLD)+bytes(4)
        data += bytes([0,0,0,0,0,0,0,0])+bytes(4)+P(OLD)+P(OLD)+bytes(4)
        result = self.remapped('OMOD','DATA',data)
        self.assertEqual(struct.unpack_from('<I',result,16)[0],NEW)
        self.assertEqual(struct.unpack_from('<I',result,40)[0],NEW)
        self.assertEqual(result[44:],data[44:])

    def test_object_template_keywords_and_unaligned_includes(self):
        data=struct.pack('<II',1,0)+bytes(6)+b'\1\1'+P(OLD)+bytes(2)+P(OLD)+b'\0\0\1'
        result=self.remapped('ARMO','OBTS',data)
        self.assertEqual(struct.unpack_from('<I',result,16)[0],NEW)
        self.assertEqual(struct.unpack_from('<I',result,22)[0],NEW)

    def test_vmad_objects_in_both_formats(self):
        for fmt in (1,2):
            data=vmad([prop(1,object_value(fmt=fmt)),prop(3,P(OLD))],fmt)
            result=self.remapped('MGEF','VMAD',data)
            self.assertIn(object_value(NEW,fmt),result)
            self.assertTrue(result.endswith(prop(3,P(OLD))))

    def test_vmad_arrays_and_nested_struct(self):
        nested=P(2)+prop(1,object_value())+prop(3,P(OLD))
        data=vmad([prop(11,P(2)+object_value()*2),prop(7,nested)])
        result=self.remapped('MGEF','VMAD',data)
        self.assertEqual(result.count(object_value(NEW)),3)
        self.assertTrue(result.endswith(prop(3,P(OLD))))

    def test_quest_vmad_aliases(self):
        data=vmad([])+b'\3'+struct.pack('<H',0)+S(b'')+struct.pack('<H',1)
        data+=object_value()+struct.pack('<3H',6,2,1)+S(b'A')+b'\0'+struct.pack('<H',1)+prop(1,object_value())
        result=self.remapped('QUST','VMAD',data)
        self.assertEqual(result.count(object_value(NEW)),2)

    def test_condition_keyword_and_reference_not_unused_parameters(self):
        data=condition(run_on=2);result=self.remapped('ENCH','CTDA',data)
        for offset,expected in [(12,NEW),(16,OLD),(24,NEW)]:
            self.assertEqual(struct.unpack_from('<I',result,offset)[0],expected)

    def test_nullable_faction_idle_and_worldspace_parameters(self):
        for kind in ('ptFactionNull','ptIdleForm','ptWorldSpace'):
            func,params=next((int(k),v) for k,v in R.CONDITIONS.items() if kind in v and 'ptEvent' not in v)
            result=self.remapped('ENCH','CTDA',condition(func))
            for i,p in enumerate(params):
                if p == kind:self.assertEqual(struct.unpack_from('<I',result,12+4*i)[0],NEW)

    def test_condition_alias_is_not_formid(self):
        data=condition(func=1,flags=2,run_on=5)
        self.assertEqual(self.remapped('ENCH','CTDA',data),data)

    def test_condition_comparison_global_not_float(self):
        data=bytearray(condition());data[4:8]=P(OLD)
        self.assertEqual(self.remapped('ENCH','CTDA',data)[4:8],P(OLD))
        data[0]=4
        self.assertEqual(self.remapped('ENCH','CTDA',data)[4:8],P(NEW))

    def test_group_labels_but_not_coordinates(self):
        t=tree(W.Record('MISC',OLD,[]))
        parent=W.Group(P(OLD),10,3,4,t.items)
        coords=W.Group(P(OLD),4,5,6,[parent]);t.items=[coords]
        R.remap_formids(t,{2:4})
        self.assertEqual(parent.label,P(NEW));self.assertEqual(coords.label,P(OLD))
        self.assertEqual((parent.stamp,parent.version),(3,4))

    def test_append_masters_and_repeat_is_noop(self):
        t=tree(W.Record('ARMO',OLD,[('MODL',P(OLD))],flags=0x200,vc=12,unknown=3))
        self.assertEqual(R.add_masters(t,['Redux.esp','Enhanced.esp']),['Redux.esp','Enhanced.esp'])
        self.assertEqual(t.masters(),['Fallout4.esm','Other.esp','Redux.esp','Enhanced.esp'])
        r=next(t.walk());self.assertEqual((r.fid,r.flags,r.vc,r.unknown),(NEW,0x200,12,3))
        first=t.to_bytes();self.assertEqual(R.add_masters(t,['REDUX.ESP']),[]);self.assertEqual(t.to_bytes(),first)

    def test_null_and_sentinel_preserved(self):
        t=tree(W.Record('ARMO',OLD,[('MODL',P(0)+P(0xFFFFFFFF))]))
        R.remap_formids(t,{0:1,2:4})
        self.assertEqual(next(t.walk()).get_payload('MODL'),P(0)+P(0xFFFFFFFF))

    def test_unsupported_layout_fails_before_mutating(self):
        for rec in [W.Record('NPC_',OLD,[]),W.Record('MGEF',OLD,[('VMAD',b'bad')]),
                    W.Record('OMOD',OLD,[('DATA',bytes(3))]),W.Record('ENCH',OLD,[('CTDA',condition(65535))])]:
            t=tree(W.Record('ARMO',OLD+1,[('MODL',P(OLD+1))]),rec);before=t.to_bytes()
            with self.assertRaises(ValueError):R.add_masters(t,['More.esp'])
            self.assertEqual(t.to_bytes(),before)

    def test_invalid_filename_and_collision_fail_without_mutation(self):
        t=tree(W.Record('MISC',OLD,[]),W.Record('MISC',NEW,[]));before=t.to_bytes()
        with self.assertRaises(ValueError):R.add_masters(t,['../bad.esp'])
        with self.assertRaises(ValueError):R.remap_formids(t,{2:4})
        self.assertEqual(t.to_bytes(),before)


if __name__ == '__main__': unittest.main()
