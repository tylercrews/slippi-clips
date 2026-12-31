"""python -m unittest discover tests"""
from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / 'src'))
import app
import combos
import slp

SIZES = {0x36: 0x300, 0x38: 0x40, 0x3D: 0, 0x10: 516}
CODE = bytes.fromhex('04000000 60000000'.replace(' ', ''))


def post(frame, port, state, percent=0., attack=0, by=6, stocks=4, age=0.):
    raw = struct.pack('>iBBBH12xffBBBBf', frame, port, 0, 0, state, percent, 0, attack, 0, by, stocks, age)
    return b'\x38' + raw.ljust(SIZES[0x38], b'\0')


def replay(codes=CODE, posts=(), limit=480, last=1000):
    game = bytearray(SIZES[0x36])  # Without its event byte, so everything's a byte sooner.
    struct.pack_into('>HI', game, 0x12, 32, limit)
    for port in range(4):
        game[0x64 + 0x24 * port], game[0x65 + 0x24 * port], game[0x67 + 0x24 * port] = (2, 0, 1) if port < 2 else (0, 3, 0)
    game[0x1A4:0x1A8] = 'Ｔｙ'.encode('shift_jis')
    table = b''.join(struct.pack('>BH', *pair) for pair in SIZES.items())
    events = b'\x35' + bytes([len(table) + 1]) + table + b'\x36' + game
    for at in range(0, len(codes), 512):
        piece = codes[at:at + 512]
        events += b'\x10' + piece.ljust(512, b'\0') + struct.pack('>HBB', len(piece), 0x3D, at + 512 >= len(codes))
    events += b''.join(posts)
    return b'{U\x03raw[$U#l' + struct.pack('>I', len(events)) + events + b'U\x08metadata{U\x09lastFramel' + struct.pack('>i', last) + b'}}'


class Replays(unittest.TestCase):
    def test_info(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'a.slp'
            path.write_bytes(replay())
            info = slp.read_info(path)
        self.assertEqual((info.stage, info.limit, info.last), ('Final Destination', 480, 1000))
        self.assertEqual([(p.port, p.name, p.character, p.color) for p in info.players],
                         [(0, 'Ty', 'Fox', 'Red'), (1, 'No tag', 'Fox', 'Red')])

    def test_clock(self):
        self.assertEqual(slp.clock(1020, 480), '7:43.0')
        self.assertEqual(slp.clock(3590, 480), '7:00.2')
        self.assertEqual(slp.clock(90, 0), '0:01.5')
        for text, frame in (('7:43', 1020), ('7:43.5', 990), (' 463 ', 1020), ('8:00', 0), ('9:00', slp.FIRST_FRAME)):
            self.assertEqual(slp.frame_at(text, 480), frame)
        self.assertEqual(slp.frame_at('0:01.5', 0), 90)
        for text in ('', 'x', '7:4:3', '-5'):
            with self.assertRaises(ValueError):
                slp.frame_at(text, 480)

    def test_codes_round_trip(self):
        for count in (1, 63, 64, 65, 9000):  # Around the size of a block, and past 16 bits.
            codes = b''.join(struct.pack('>II', 0x04000000 + 4 * i, i) for i in range(count))
            for old in (CODE, codes):
                data = slp.write_codes(replay(old, [post(5, 0, 14)]), codes)
                self.assertEqual(data, replay(codes, [post(5, 0, 14)]).replace(
                    b'\x3D\0\0', b'\x3D' + struct.pack('>H', len(codes) & 0xFFFF), 1))
                self.assertEqual(slp.read_codes(data), codes)

    def test_added_code_replaces_its_hook(self):
        def hook(address, value):
            return struct.pack('>IIII', 0xC2000000 | address, 1, value, 0)
        codes = slp.add_codes(hook(0x100, 1) + hook(0x200, 2), hook(0x200, 3) + hook(0x300, 4))
        self.assertEqual(codes, hook(0x100, 1) + hook(0x200, 3) + hook(0x300, 4))

    def test_repair(self):
        body = struct.pack('>I', 0x48000010) + struct.pack('>3I', 0, 20, 1) + struct.pack('>2I', 8, 16)  # A branch, whether it's set, its table's place and size.
        fresh = struct.pack('>II', 0xC2000100, len(body) // 8) + body
        used = bytearray(fresh)
        struct.pack_into('>I', used, 8 + 4, 1)
        struct.pack_into('>I', used, 8 + 16, slp.LIST + len(CODE) + 8 + 8)  # It pointed itself at where it was.
        self.assertEqual(slp.repair_codes(CODE + bytes(used)), (CODE + fresh, 1))
        self.assertEqual(slp.repair_codes(CODE + fresh), (CODE + fresh, 0))

    def test_ini(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'a.ini'
            path.write_text('[Gecko]\n$Off [Me]\n04000000 00000001 #note\n$On v2 (NTSC) [Me, You\n*note\n04000004 00000002\n'
                            '[Gecko_Enabled]\n$On v2 (NTSC)\n', encoding='utf-8')
            self.assertEqual([(name, code[-1], on) for name, code, on in slp.read_ini(path)], [('On v2 (NTSC)', 2, True), ('Off', 1, False)])


class Names(unittest.TestCase):
    def test_stamp(self):
        path = Path('Game_20261229T212239.slp')
        self.assertEqual(app.stamp(path, 11634, 480), '2026-12-29 21-22 at 4m46s')
        self.assertEqual(app.stamp(path, 90, 0), '2026-12-29 21-22 at 0m01s')
        self.assertEqual(app.stamp(path, -123, 480), '2026-12-29 21-22 at 8m00s')

    def test_free_name(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'a.gif').touch()
            self.assertEqual(app.free_name(folder, 'a', ['.mp4', '.gif']), [folder / 'a (2).mp4', folder / 'a (2).gif'])
            self.assertEqual(app.free_name(folder, 'a', ['.mp4']), [folder / 'a.mp4'])


class Combos(unittest.TestCase):
    def play(self, victim, attacker):
        """Frames of (state, percent, attack landed on them) and the attacker's (state, attack, age)."""
        posts = []
        for frame, ((state, percent, stocks), (doing, attack, age)) in enumerate(zip(victim, attacker)):
            posts += [post(frame, 0, doing, 0, attack, 6, 4, age), post(frame, 1, state, percent, 0, 0, stocks, 0)]
        return combos.find(replay(posts=posts), [])[0]

    def test_moves_and_kill(self):
        victim = [(14, 0, 4)] + [(75, 10, 4)] * 5 + [(75, 13, 4)] * 5 + [(75, 23, 4)] * 5 + [(0, 23, 3)] * 5
        attacker = [(68, 0, 0)] + [(68, 16, i) for i in range(10)] + [(68, 16, i) for i in range(10)]
        combo, = self.play(victim, attacker)
        self.assertEqual((combo.side, combo.victim, combo.start, combo.end, combo.damage, combo.kill), (0, 1, 1, 16, 23, True))
        self.assertEqual(combo.moves, ['uair', 'uair'])  # The first hit twice, and the second was another swing.
        self.assertEqual(combos.describe(combo), 'uair ×2')
        self.assertEqual(combo.clip(1000), (0, 136))
        self.assertEqual(combos.best([combo], 0), [combo])
        self.assertEqual(combos.best([combo], 1), [])

    def test_team(self):
        """Ports 0 and 1 are a team, and 2 is hit by one then the other. Then 1 is hit by 0, their own teammate."""
        def swing(by, attack):
            return [(75, by, attack)] * 10
        script = [(14, 6, 0)] + swing(0, 14) + swing(1, 15) + swing(0, 16)
        posts, percent = [], 0
        for frame, (state, by, attack) in enumerate(script):
            percent += 10 if attack and script[frame - 1][2] != attack else 0
            posts += [post(frame, port, 65 + (port == by), 0, attack if port == by else 0, 6, 4, frame % 10) for port in (0, 1)]
            posts.append(post(frame, 2, state, percent, 0, by, 4, 0))
        posts += [post(frame, 1, 75, 40, 0, 0, 4, 0) for frame in range(len(script), len(script) + 5)]
        players = [slp.Player(port, '', '', '', team) for port, team in ((0, 0), (1, 0), (2, 1))]
        solo, team = combos.find(replay(posts=posts), players)
        self.assertEqual([(c.side, c.moves) for c in solo], [(0, ['fair']), (1, ['bair']), (0, ['uair'])])
        whole, = team
        self.assertEqual((whole.side, whole.victim, whole.by, whole.damage), (0, 2, [0, 1, 0], 30))
        self.assertEqual(combos.describe(whole, names={0: 'Fox', 1: 'Marth'}), 'Fox fair → Marth bair → Fox uair')
        self.assertEqual(combos.best(team, 0), [whole])

    def test_ends_after_45_frames(self):
        for wait, count in ((45, 1), (46, 2)):
            victim = [(14, 0, 4), (75, 10, 4)] + [(14, 10, 4)] * wait + [(75, 20, 4)]
            self.assertEqual(len(self.play(victim, [(68, 16, 0)] * len(victim))), count)

    def test_rollback_keeps_the_last(self):
        frames = combos.read_frames(replay(posts=[post(1, 0, 14, 5), post(1, 0, 14, 7)]))
        self.assertEqual(frames[0][1][1], 7)


if __name__ == '__main__':
    unittest.main()
