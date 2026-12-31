"""Reads Slippi replays: who's playing, how long it is, and the Gecko codes saved in it, which can be repaired and added to."""
from dataclasses import dataclass, field
from pathlib import Path
import re
import struct
import unicodedata

RAW = b'raw[$U#l'
SPLIT, GECKO = 0x10, 0x3D  # The event the code list is split up in, and what it says it holds.
LIST = 0x8065CC88  # Where Slippi's netplay keeps the codes in a match.
FIRST_FRAME = -123  # The game clock starts at 0, GO!.
WIDESCREEN = (0xC2, 0x8036A4A8)  # The hook every 16:9 code has.
CHARACTERS = ('Captain Falcon', 'Donkey Kong', 'Fox', 'Game & Watch', 'Kirby', 'Bowser', 'Link', 'Luigi', 'Mario', 'Marth',
              'Mewtwo', 'Ness', 'Peach', 'Pikachu', 'Ice Climbers', 'Jigglypuff', 'Samus', 'Yoshi', 'Zelda', 'Sheik', 'Falco',
              'Young Link', 'Dr. Mario', 'Roy', 'Pichu', 'Ganondorf')
# Each character's costumes in the game's order, after the first, their usual one.
COLORS = ('Black Red White Green Blue', 'Black Red Blue Green', 'Red Blue Green', 'Red Blue Green', 'Yellow Blue Red Green White',
          'Red Blue Black', 'Red Blue Black White', 'White Blue Pink', 'Yellow Black Blue Green', 'Red Green Black White',
          'Red Blue Green', 'Yellow Blue Green', 'Yellow White Blue Green', 'Red Blue Green', 'Green Orange Red',
          'Red Blue Green Yellow', 'Pink Black Green Purple', 'Red Blue Yellow Pink Cyan', 'Red Blue Green White',
          'Red Blue Green White', 'Red Blue Green', 'Red Blue White Black', 'Red Blue Green Black', 'Red Blue Green Yellow',
          'Red Blue Green', 'Red Blue Green Purple')
TEAMS = ('Red', 'Blue', 'Green')
STAGES = {2: 'Fountain of Dreams', 3: 'Pokémon Stadium', 4: "Peach's Castle", 5: 'Kongo Jungle', 6: 'Brinstar', 7: 'Corneria',
          8: "Yoshi's Story", 9: 'Onett', 10: 'Mute City', 11: 'Rainbow Cruise', 12: 'Jungle Japes', 13: 'Great Bay',
          14: 'Hyrule Temple', 15: 'Brinstar Depths', 16: "Yoshi's Island", 17: 'Green Greens', 18: 'Fourside',
          19: 'Mushroom Kingdom', 20: 'Mushroom Kingdom II', 22: 'Venom', 23: 'Poké Floats', 24: 'Big Blue',
          25: 'Icicle Mountain', 27: 'Flat Zone', 28: 'Dream Land', 29: "Yoshi's Island 64", 30: 'Kongo Jungle 64',
          31: 'Battlefield', 32: 'Final Destination'}


@dataclass
class Player:
    port: int  # 0 to 3.
    name: str
    character: str
    color: str
    team: int | None = None  # In TEAMS, or None if it isn't a team game.


@dataclass
class Info:
    path: Path
    stage: str
    players: list = field(default_factory=list)
    limit: int = 0  # The match's time limit in seconds, 0 without one.
    last: int = 0  # The last frame.

    @property
    def seconds(self):
        return max(0, self.last) / 60


def _events(data):
    """Where the events start, where they end, and each one's size."""
    start = data.index(RAW) + len(RAW) + 4
    length, = struct.unpack_from('>I', data, start - 4)
    if data[start] != 0x35:
        raise ValueError("This isn't a Slippi replay.")
    sizes = {data[start + 2 + i]: struct.unpack_from('>H', data, start + 3 + i)[0] for i in range(0, data[start + 1] - 1, 3)}
    return start, start + length if length else None, sizes  # No length if the game was cut off.


def _text(raw):
    return unicodedata.normalize('NFKC', raw.split(b'\0')[0].decode('shift_jis', 'replace')).strip()  # Slippi's are full width.


def read_info(path):
    """What the list shows, from just the two ends of the file."""
    path = Path(path)
    with path.open('rb') as file:
        head = file.read(4096)
        file.seek(max(0, path.stat().st_size - 4096))
        tail = file.read()
    start, _, sizes = _events(head)
    at = start + 1 + head[start + 1]
    if head[at] != 0x36:
        raise ValueError("This isn't a Slippi replay.")
    game = head[at:at + 1 + sizes[0x36]]
    players = []
    for port in range(4):
        character, kind = game[0x65 + 0x24 * port], game[0x66 + 0x24 * port]
        if kind == 3:
            continue
        name = _text(game[0x1A5 + 0x1F * port:0x1A5 + 0x1F * (port + 1)]) if len(game) >= 0x221 else ''
        name = name or (_text(game[0x161 + 0x10 * port:0x161 + 0x10 * (port + 1)]) if len(game) >= 0x1A1 else '')  # Offline tags.
        costume = game[0x68 + 0x24 * port]
        known = character < len(CHARACTERS)
        colors = ['Default', *COLORS[character].split()] if known else []
        players.append(Player(port, name or ('CPU' if kind == 1 else 'No tag'), CHARACTERS[character] if known else '?',
                              colors[costume] if costume < len(colors) else '?',
                              game[0x6E + 0x24 * port] if game[0xD] and game[0x6E + 0x24 * port] < len(TEAMS) else None))
    stage, = struct.unpack_from('>H', game, 0x13)
    limit, = struct.unpack_from('>I', game, 0x15)
    found = re.search(rb'lastFramel(....)', tail, re.S)
    last = struct.unpack('>i', found[1])[0] if found else _last_frame(path.read_bytes())
    return Info(path, STAGES.get(stage, f'Stage {stage}'), players, limit, last)


def _last_frame(data):
    """For a replay that was cut off before it could say."""
    at, end, sizes = _events(data)
    at, end, last = at + 1 + data[at + 1], min(end or len(data), len(data)), 0
    while at < end and data[at] in sizes and at + 5 <= len(data):
        if data[at] == 0x38:
            last, = struct.unpack_from('>i', data, at + 1)
        at += 1 + sizes[data[at]]
    return last


def clock(frame, limit):
    """A frame as the time on screen: counting down from the limit, or up without one. Tenths, since frames are too fine."""
    seconds = max(0, limit - frame / 60 if limit else frame / 60)
    tenths = round(seconds * 10)
    return f'{tenths // 600}:{tenths // 10 % 60:02}.{tenths % 10}'


def frame_at(text, limit):
    """The frame a time like 7:43, 7:43.5 or 463 is."""
    found = re.fullmatch(r'\s*(?:(\d+):)?(\d+(?:\.\d*)?)\s*', text)
    if not found:
        raise ValueError(f"I can't read “{text}” as a time. Try one like 7:43 or 7:43.5.")
    seconds = 60 * int(found[1] or 0) + float(found[2])
    return max(FIRST_FRAME, round(60 * (limit - seconds if limit else seconds)))


# The codes in it.

def split_codes(codes):
    """[((kind, address), code)] of a list of codes."""
    found, at = [], 0
    while at + 8 <= len(codes):
        first, second = struct.unpack_from('>II', codes, at)
        kind = first >> 24
        end = at + 8 + (8 * second if kind in (0xC2, 0xC3) else (second + 7) // 8 * 8 if kind in (6, 7) else 0)
        found.append(((kind & 0xFE, 0x80000000 | first & 0x1FFFFFF), codes[at:end]))
        at = end
    return found


def _pointers(code):
    """Where one of Training Mode - Tyro Edition's C codes keeps its pointers: (whether they're set, the table's place, how
    many, where the first of those is), from its body on. None for any other code."""
    body, at = code[8:], 0
    while at < 16 and body[at:at + 1] == b'\x48':
        at += 4
    if not at or at + 12 > len(body):
        return None
    done, place, count = struct.unpack_from('>3I', body, at)
    if not 0 < count < 4000 or not place + 4 * count <= len(body) <= place + 4 * count + 12:
        return None
    return done, place, count, at


def repair_codes(codes):
    """The list with the older Tyro overlay codes' pointers put back, which crash playback otherwise, and how many needed it.

    Slippi saves the codes as they are in memory once the match starts, and those had already pointed their data at where
    they were by then. Playback runs them from somewhere else. The same as Training Mode's scripts/fix_replays.py."""
    fixed, at, count = [], LIST, 0
    for (kind, _), code in split_codes(codes):
        found = _pointers(code) if kind == 0xC2 else None
        if found and found[0] == 1:
            body = bytearray(code)
            for place in struct.unpack_from(f'>{found[2]}I', code, 8 + found[1]):
                pointer = struct.unpack_from('>I', code, 8 + place)[0] - (at + 8)
                if not 0 <= pointer <= len(code):
                    raise ValueError("This replay's overlay codes can't be repaired, so it can't be played back.")
                struct.pack_into('>I', body, 8 + place, pointer)
            struct.pack_into('>I', body, 8 + found[3], 0)
            code, count = bytes(body), count + 1
        fixed.append(code)
        at += len(code)
    return b''.join(fixed), count


def _code_events(data):
    """[(where, how much of the list)] of the events that hold it."""
    at, end, sizes = _events(data)
    at, end, parts = at + 1 + data[at + 1], min(end or len(data), len(data)), []
    while at < end and data[at] in sizes:
        if data[at] == SPLIT and data[at + 515] == GECKO:
            parts.append((at, struct.unpack_from('>H', data, at + 513)[0]))
        elif parts:
            break  # They're all together, before the first frame.
        at += 1 + sizes[data[at]]
    return parts


def read_codes(data):
    return b''.join(data[at + 1:at + 1 + size] for at, size in _code_events(data))


def write_codes(data, codes):
    """The replay with another list of codes in it."""
    parts = _code_events(data)
    if not parts:
        raise ValueError('This replay is too old to have its codes in it, so none can be added.')
    size = len(data[parts[0][0]:parts[0][0] + 517])
    if any(b[0] - a[0] != size for a, b in zip(parts, parts[1:])):
        raise ValueError("This replay's codes aren't laid out as expected.")
    blocks = []
    for at in range(0, len(codes), 512):
        piece = codes[at:at + 512]
        blocks.append(bytes([SPLIT]) + piece.ljust(512, b'\0') + struct.pack('>HBB', len(piece), GECKO, at + 512 >= len(codes)))
    new = b''.join(blocks)
    first, last = parts[0][0], parts[-1][0] + size
    out = bytearray(data[:first] + new + data[last:])
    raw = data.index(RAW) + len(RAW)
    length, = struct.unpack_from('>I', data, raw)
    if length:
        struct.pack_into('>I', out, raw, length + len(new) - (last - first))
    table = raw + 4
    for i in range(0, data[table + 1] - 1, 3):
        if data[table + 2 + i] == GECKO:
            struct.pack_into('>H', out, table + 3 + i, len(codes) & 0xFFFF)
    return bytes(out)


def add_codes(codes, extra):
    """The list with more codes in it. One on the same hook as a new one is replaced, since only one of them would run."""
    new = split_codes(extra)
    taken = {hook for hook, _ in new}
    kept = [(hook, code) for hook, code in split_codes(codes) if hook not in taken]
    ends = next((i for i, (hook, _) in enumerate(kept) if hook[0] in (0xF0, 0xFE)), len(kept))
    return b''.join(code for _, code in kept[:ends] + new + kept[ends:])


def is_widescreen(codes):
    return any(hook == WIDESCREEN for hook, _ in split_codes(codes))


def read_ini(path):
    """A Dolphin game ini's Gecko codes: [(name, code, whether it's on)], those that are on first."""
    codes, on, section, name = {}, set(), '', None
    for line in Path(path).read_text(encoding='utf-8', errors='replace').splitlines():
        line = line.strip()
        if line.startswith('['):
            section, name = line, None
        elif section == '[Gecko]' and line.startswith('$'):
            name = re.sub(r'\s*\[[^\]]*\]?$', '', line[1:]).strip()
            codes[name] = b''
        elif section == '[Gecko]' and name:
            found = re.match(r'([0-9A-Fa-f]{8})\s+([0-9A-Fa-f]{8})\b', line)
            if found:
                codes[name] += bytes.fromhex(found[1] + found[2])
        elif section == '[Gecko_Enabled]' and line.startswith('$'):
            on.add(line[1:].strip())
    return sorted(((name, code, name in on) for name, code in codes.items() if code), key=lambda c: not c[2])
