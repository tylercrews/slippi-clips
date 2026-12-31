"""Finds each player's best combos in a replay.

A combo is the same as Slippi's own: it goes on while whoever's being hit is in hitstun, grabbed, down, teching, on the ledge
or dying, and ends 45 frames after the last of those, or when they lose the stock.
"""
from dataclasses import dataclass, field
import struct

import slp

RESET = 45
BEFORE, AFTER, AFTER_KILL = 90, 75, 120  # Frames of a clip around the combo.
MOVES = {2: 'jab', 3: 'jab', 4: 'jab', 5: 'jab', 6: 'dash attack', 7: 'ftilt', 8: 'utilt', 9: 'dtilt', 10: 'fsmash',
         11: 'usmash', 12: 'dsmash', 13: 'nair', 14: 'fair', 15: 'bair', 16: 'uair', 17: 'dair', 18: 'neutral b', 19: 'side b',
         20: 'up b', 21: 'down b', 50: 'getup attack', 51: 'getup attack', 52: 'pummel', 53: 'fthrow', 54: 'bthrow', 55: 'uthrow',
         56: 'dthrow', 57: 'cargo fthrow', 58: 'cargo bthrow', 59: 'cargo uthrow', 60: 'cargo dthrow',
         61: 'ledge attack', 62: 'ledge attack'}


@dataclass
class Combo:
    player: int  # The ports of who did it and who it was done to.
    victim: int
    start: int  # The first hit's frame, and the last thing's.
    end: int
    damage: float = 0
    moves: list = field(default_factory=list)  # What landed, in order. A move that hits a few times is only here once.
    kill: bool = False

    @property
    def score(self):
        return self.damage + 12 * len(self.moves) + (45 if self.kill else 0)

    def clip(self, last):
        """The frames to film for it."""
        return max(0, self.start - BEFORE), min(last, self.end + (AFTER_KILL if self.kill else AFTER))


def _held(state):
    """Whether someone in this action state is still being comboed."""
    return (state <= 10 or 75 <= state <= 91 or 183 <= state <= 204 or 223 <= state <= 232 or 252 <= state <= 263
            or 239 <= state <= 243 or 266 <= state <= 304 and state != 293 or 327 <= state <= 340)


def _hurt(state):
    return 75 <= state <= 91 or state in (185, 193) or 223 <= state <= 232 or 266 <= state <= 304 and state != 293 or 327 <= state <= 340


def read_frames(data):
    """{port: {frame: (state, percent, last attack landed, last hit by, stocks, which action)}}, where a new action has
    a new number. A rolled back frame's last one is right."""
    at, end, sizes = slp._events(data)
    at, end, ports = at + 1 + data[at + 1], min(end or len(data), len(data)), {}
    post = struct.Struct('>iBBxH12xf4xBxBBf')
    while at < end and data[at] in sizes:
        size = 1 + sizes[data[at]]
        if data[at] == 0x38 and at + size <= len(data):
            frame, port, follower, state, percent, attack, by, stocks, age = post.unpack_from(data, at + 1)
            if not follower:  # Nana's.
                ports.setdefault(port, {})[frame] = state, percent, attack, by, stocks, age
        at += size
    for port, frames in ports.items():
        old, action = (None, 0), 0
        for frame in sorted(frames):
            *rest, age = frames[frame]
            action += rest[0] != old[0] or age < old[1]
            old, frames[frame] = (rest[0], age), (*rest, action)
    return ports


def find(data):
    """Every combo in a replay, in order."""
    ports, found = read_frames(data), []
    for victim, frames in ports.items():
        others = [port for port in ports if port != victim]
        going, before, clear, swing = None, None, 0, None
        for frame in sorted(frames):
            state, percent, _, by, stocks, _ = now = frames[frame]
            if before is None:
                before = now
                continue
            died = stocks < before[4]
            gained = percent - before[1]
            who = by if by in others else others[0] if len(others) == 1 else None
            if gained > 0 and who is not None and _hurt(state):
                if going and going.player != who:  # Someone else took over, in teams.
                    found.append(going)
                    going = None
                if not going:
                    going = Combo(who, victim, frame, frame)
                going.damage += gained
                going.end = frame
                _, _, attack, _, _, action = ports[who].get(frame, (0,) * 6)
                if not going.moves or swing != (attack, action):
                    going.moves.append(MOVES.get(attack, 'other'))
                swing = attack, action
            if going:
                clear = 0 if _held(state) else clear + 1
                if died:
                    going.kill, going.end = True, frame
                if died or clear > RESET:
                    found.append(going)
                    going, clear = None, 0
            before = now
        if going:
            found.append(going)
    return sorted(found, key=lambda c: c.start)


def best(found, port, most=12):
    """A player's best ones, best first: two moves or more, and either a kill or real damage."""
    mine = [c for c in found if c.player == port and len(c.moves) > 1 and (c.kill or c.damage >= 25)]
    return sorted(mine, key=lambda c: -c.score)[:most]


def describe(combo, most=5):
    """Its moves, like uthrow → uair ×2 → bair."""
    runs = []
    for move in combo.moves:
        if runs and runs[-1][0] == move:
            runs[-1][1] += 1
        else:
            runs.append([move, 1])
    names = [move if count == 1 else f'{move} ×{count}' for move, count in runs]
    return ' → '.join(names if len(names) <= most else [*names[:most - 2], '…', names[-1]])
