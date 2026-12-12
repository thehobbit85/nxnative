"""shader_split: Team Ninja's .lnk archives (DEAD OR ALIVE Xtreme 3 Scarlet: a header, 32-byte entries, 16 KB chunks stored or zlib) are split into jobs by entry range, each entry is
inflated and scanned on its own, and an entry that does not inflate to its length is scanned as far as it reads and reported, without costing the others. Synthetic archives, no game files needed."""
import collections
import contextlib
import io
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / 'dm/gfx/tools'))
_had = os.environ.get('DM_GAME'); os.environ['DM_GAME'] = '01007BB017812000'   # shader_split loads a profile at import; other tests expect no default game
import shader_split as ss
if _had is None: del os.environ['DM_GAME']
else: os.environ['DM_GAME'] = _had

CHUNK, ALIGN = 0x4000, 0x800


def glslc(seed, ncode=0x200):
    """A one-stage compute GLSLC output whose code depends on seed: the control section at 0x2d0 (length 0x880), then the code area"""
    c, k = 0x2d0, 0x2d0 + 0x880
    d = bytearray(k + ncode)
    d[:4] = ss.GLSLC_MAGIC
    struct.pack_into('<I', d, 0x44, len(d))
    d[c:c + 4] = ss.CTL_MAGIC
    struct.pack_into('<I', d, c + 0x20, 0x880)
    struct.pack_into('<I', d, c + 0x704, ncode)
    struct.pack_into('<3I', d, c + 0x748, 8, 8, 1)
    d[k:k + 4] = ss.CS_MAGIC
    d[k + 0x100:] = bytes((seed + i) & 0xff for i in range(ncode - 0x100))
    return bytes(d)


def packed(data, stored=()):
    """data in the archive's compressed form; stored: the indices of the chunks kept as plain bytes"""
    out = bytearray()
    for i, o in enumerate(range(0, len(data), CHUNK)):
        c = data[o:o + CHUNK]
        if i not in stored: c = zlib.compress(c); out += struct.pack('<I', 0x8000 | len(c))
        else: out += struct.pack('<I', len(c))
        out += c
        out += bytes(-len(out) % 16)
    return bytes(out)


def archive(entries, magic=b'b000'):
    """entries: [(stored bytes, inflated length, compressed)]; a plain entry's stored length is 0 in the table, as only its inflated length counts"""
    at = (0x20 + 0x20 * len(entries) + ALIGN - 1) & -ALIGN
    table, body = b'', b''
    for d, n, comp in entries:
        table += struct.pack('<4Q', at + len(body), n, len(d) if comp else 0, comp)
        body += d + bytes(-len(d) % ALIGN)
    head = struct.pack('<8s3Q', magic, len(entries), at + len(body), ALIGN) + table
    return head + bytes(at - len(head)) + body


def plain(d): return d, len(d), 0
def comp(d, stored=()): return packed(d, stored), len(d), 1


class Lnk(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup); self.tmp = Path(tmp.name)

    def split(self, data, name='data_00.lnk', parts=None):
        """data: the archive, or {name: archive} → (the jobs, the files left to the loose scan, [scan_file's result of each job], the output)"""
        archives = data if isinstance(data, dict) else {name: data}
        for n, d in archives.items(): (self.tmp / n).write_bytes(d)
        files = [(str(self.tmp / n), '00/' + n) for n in archives]
        heads = {p: ss.file_heads([p])[0] for p, _ in files}
        jobs, rest = ss.plan_jobs(files, heads, [], []) if parts is None else (ss.lnk_jobs(files, heads, parts)[0], [])
        out = io.StringIO()
        with contextlib.redirect_stdout(out): results = [ss.scan_file(j) for j in jobs]
        return jobs, rest, results, out.getvalue()

    def test_stored_and_compressed_entries(self):
        a, b, c = glslc(1), glslc(2), glslc(3)
        data = archive([plain(b'no shader' * 40), comp(b'tdpack\0\0' + a), plain(b''), comp(bytes(range(256)) * 90 + b + bytes(CHUNK), stored=(1,)), plain(b'_S2G3000' + c)], b'b049')
        jobs, rest, results, out = self.split(data)
        self.assertEqual(rest, [])   # the archive is not read whole by the loose-file scan too
        self.assertEqual(out, '')
        found = {where: (stage, code) for _, keys, _, _ in results for where, stage, _, code in keys.values()}
        self.assertEqual(found, {'/00/data_00.lnk#1#GLSLC@0x8': ('cs', a[0xb50:]), f'/00/data_00.lnk#3#GLSLC@{256 * 90:#x}': ('cs', b[0xb50:]), '/00/data_00.lnk#4#GLSLC@0x8': ('cs', c[0xb50:])})
        self.assertTrue(all(extra == {} for *_, extra in results))

    def test_containers_in_entries(self):   # the Nintendo formats a KTGL entry can carry go to scan_blob, as in LINKDATA
        for name, inner in (('BNSH', b'tdpack\0\0' + b'BNSH\0\0\0\0' + bytes(64)), ('SARC', b'SARC' + bytes(64))):
            with self.subTest(name), mock.patch.object(ss, 'scan_blob') as scan_blob:
                self.split(archive([plain(bytes(64)), comp(inner)]))
                self.assertEqual([(bytes(c.args[0]), c.args[1]) for c in scan_blob.call_args_list], [(inner, '/00/data_00.lnk#1')])

    def test_jobs_cover_every_entry_once(self):
        shaders = [glslc(i) for i in range(12)]
        small, big = [comp(s) for s in shaders[:3]], [comp(s) for s in shaders[3:]]
        jobs, _, results, _ = self.split({'data_00.lnk': archive(small), 'DATA_01.LNK': archive(big)}, parts=4)
        ranges = collections.defaultdict(list)
        for _, rel, (_, a, b) in jobs: ranges[rel].append((a, b))
        self.assertEqual({rel: [i for a, b in r for i in range(a, b)] for rel, r in ranges.items()}, {'00/data_00.lnk': list(range(3)), '00/DATA_01.LNK': list(range(9))})
        self.assertEqual((len(ranges['00/data_00.lnk']), len(ranges['00/DATA_01.LNK'])), (1, 3))   # sized over all archives, not per archive
        self.assertEqual({code for _, keys, _, _ in results for _, _, _, code in keys.values()}, {s[0xb50:] for s in shaders})

    def test_one_damaged_length_does_not_undo_the_ranges(self):
        data = bytearray(archive([comp(glslc(i)) for i in range(40)]))
        struct.pack_into('<Q', data, 0x20 + 0x10, 1 << 60)
        jobs, _, results, _ = self.split(bytes(data), parts=64)
        self.assertGreater(len(jobs), 3)   # the damaged entry's own, and more than one for the other 39
        self.assertEqual(sum(len(keys) for _, keys, _, _ in results), 40)   # its chunks say where it ends
        self.assertEqual([extra[2] for *_, extra in results if isinstance(extra, tuple)], [1])

    def test_a_bad_entry_costs_only_itself(self):
        good, bad, n = glslc(1), packed(glslc(2)), len(glslc(2))
        broken = {'zlib': (bad[:8] + bytes(8) + bad[16:], n, 1), 'cut': (bad[:0x40], n, 1), 'no chunk': (bytes(0x40), n, 1), 'chunk word': (bad[:2] + b'\1' + bad[3:], n, 1)}
        for name, entry in broken.items():
            with self.subTest(name): self.lost_one(archive([entry, comp(good)]), ['/00/data_00.lnk#1#GLSLC@0x0'])

    def lost_one(self, data, sources):
        _, _, results, out = self.split(data)
        self.assertEqual([where for _, keys, _, _ in results for where, *_ in keys.values()], sources)
        lost = [extra for *_, extra in results if isinstance(extra, tuple)]
        self.assertEqual([(e[0], e[2]) for e in lost], [('unreadable', 1)])
        self.assertTrue(lost[0][1].startswith('/00/data_00.lnk#0: '), lost)
        self.assertEqual(out.count('[RED] /00/data_00.lnk#0: '), 1)

    def test_a_wrong_length_is_reported_and_its_shaders_kept(self):
        one, late = glslc(2), packed(glslc(2) + bytes(2 * CHUNK))
        second = struct.unpack_from('<I', late)[0] & 0x7fff   # the second chunk starts after the first, at 16-byte alignment
        at = (4 + second + 15) & ~15
        for name, entry in (('longer', (packed(one), len(one) + 1, 1)), ('shorter', (packed(one), len(one) - 1, 1)),
                            ('a later chunk is damaged', (late[:at + 4] + bytes(8) + late[at + 12:], len(one) + 2 * CHUNK, 1))):
            with self.subTest(name): self.lost_one(archive([entry, comp(glslc(1))]), ['/00/data_00.lnk#0#GLSLC@0x0', '/00/data_00.lnk#1#GLSLC@0x0'])

    def test_a_container_that_does_not_read_is_reported(self):   # it inflates whole, and the container reader rejects it: the shader before it is kept
        with mock.patch.object(ss, 'scan_blob', side_effect=SystemExit('[RED] a BNSH cut short')):
            self.lost_one(archive([comp(glslc(2) + b'BNSH\0\0\0\0'), comp(glslc(1))]), ['/00/data_00.lnk#0#GLSLC@0x0', '/00/data_00.lnk#1#GLSLC@0x0'])

    def test_an_entry_with_nothing_stored(self):
        _, _, results, out = self.split(archive([(b'', 0x100, 1), comp(glslc(1))]))
        self.assertEqual((out, [extra for *_, extra in results]), ('', [{}] * len(results)))

    def test_an_entry_outside_the_file(self):
        data = bytearray(archive([plain(glslc(1)), plain(glslc(2))]))
        struct.pack_into('<Q', data, 0x20, 1 << 60)
        _, _, results, _ = self.split(bytes(data))
        self.assertEqual([where for _, keys, _, _ in results for where, *_ in keys.values()], ['/00/data_00.lnk#1#GLSLC@0x0'])
        self.assertEqual([extra[2] for *_, extra in results if isinstance(extra, tuple)], [1])

    def test_an_archive_cut_short(self):   # the last entry keeps the shader that is still there
        data = archive([plain(glslc(1)), plain(glslc(2) + bytes(0x1000))])
        _, _, results, out = self.split(data[:-0x1000])
        self.assertEqual([where for _, keys, _, _ in results for where, *_ in keys.values()], ['/00/data_00.lnk#0#GLSLC@0x0', '/00/data_00.lnk#1#GLSLC@0x0'])
        self.assertEqual([extra[2] for *_, extra in results if isinstance(extra, tuple)], [1])
        self.assertIn('[RED] /00/data_00.lnk#1: ', out)

    def test_a_table_outside_the_file_is_reported(self):
        data = bytearray(archive([plain(glslc(1))]))
        struct.pack_into('<Q', data, 8, 1 << 40)
        for name, d in (('count', bytes(data)), ('cut header', b'b000\0\0\0\0' + bytes(8))):
            with self.subTest(name):
                jobs, rest, results, out = self.split(d)
                self.assertEqual((len(jobs), rest), (1, []))
                (_, keys, _, extra), = results
                assert isinstance(extra, tuple)
                self.assertEqual((keys, extra[0], extra[2]), ({}, 'unreadable', 1))
                self.assertIn('[RED] /00/data_00.lnk: ', out)

    def test_other_files_stay_loose(self):
        data = archive([plain(glslc(1))])
        for name, d in (('data_00.bin', data), ('a.lnk', b'bABC' + data[4:]), ('b.lnk', b'b000\1' + data[5:]), ('c.lnk', b'L\0\0\0\1\x14\2\0')):
            with self.subTest(name):
                jobs, rest, _, _ = self.split(d, name)
                self.assertEqual((jobs, [r for _, r in rest]), ([], ['00/' + name]))

    def test_the_whole_split(self):
        rom = self.tmp / 'RomFS'; (rom / '00').mkdir(parents=True)
        (rom / '00/data_00.lnk').write_bytes(archive([comp(b'tdpack\0\0' + glslc(1)), comp(glslc(2))]))
        main = self.tmp / 'main'; main.write_bytes(b'NSO0' + bytes(0xfc))   # an NSO header of three empty segments
        out = [self.tmp / n for n in ('pkg', 'map.tsv', 'facts.tsv')]
        r = subprocess.run([sys.executable, REPO / 'dm/gfx/tools/shader_split.py', rom, main, *out], capture_output=True, text=True, env=dict(os.environ, DM_GAME='01007BB017812000', J='2'))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('shaders: 2 (compute 2)', r.stdout)
        self.assertNotIn('[RED]', r.stdout)


if __name__ == '__main__':
    unittest.main()
