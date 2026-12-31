"""Plays replays in a private copy of Slippi's playback Dolphin, and films clips of them.

From the command line: python film.py REPLAY START STOP OUT.mp4 [OUT.gif], with the times as on the game's clock (7:43.5).
"""
from pathlib import Path
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

import slp

LAUNCHER = Path(os.environ.get('APPDATA', '')) / 'Slippi Launcher'
HOME = Path(os.environ.get('LOCALAPPDATA', tempfile.gettempdir())) / 'Slippi Clips'
QUIET = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
BEFORE = 30  # Frames filmed before the clip. The first few of a recording are uneven.
AFTER = 30  # And after it, so the last ones are written by the time Dolphin's closed.
STUCK = 60  # Seconds without a new frame before giving up. Dolphin sometimes pauses for a while and carries on.
SKIPPING = 150  # And before the first one: it plays through the match to get there, about 15 seconds for 3 minutes in.
LAG_REDUCTION = (0x803761EC, 0x80376238)
# Slippi's spectator server listens on the network, which has Windows ask about the firewall. A replay doesn't need it.
ALWAYS = dict(SlippiEnableSpectator=False)
FILMING = {'Dolphin.ini': dict(EmulationSpeed=0, DumpFrames=True, DumpFramesSilent=True, DumpAudio=True, DumpAudioSilent=True,
                               RenderToMain=True, Backend='No audio output',  # Still recorded.
                               GFXBackend='OGL'),  # Films twice as fast as DX11.
           # XFB shows each frame on the console's own video clock. Without it about one in six is dropped, since they're
           # stamped with when the game finished drawing them and two often round to the same 60th.
           'GFX.ini': dict(UseXFB=True, UseRealXFB=False, EFBScale=5, VSync=False, InternalResolutionFrameDumps=True, UseFFV1=False,
                           BitrateKbps=200000, DumpFramesAsImages=False, DumpFormat='avi', DumpCodec='', DumpPath='')}
WATCHING = {'Dolphin.ini': dict(EmulationSpeed=1, DumpFrames=False, DumpAudio=False, RenderToMain=True, MainWindowPosX=60,
                                MainWindowPosY=60, MainWindowWidth=1120, MainWindowHeight=760),
            'GFX.ini': {}}


class Problem(Exception):
    """Something to tell the user."""


class Cancelled(Exception):
    pass


def launcher_settings():
    try:
        return json.loads((LAUNCHER / 'Settings').read_text(encoding='utf-8')).get('settings', {})
    except (OSError, ValueError):
        return {}


def replay_folder():
    return Path(launcher_settings().get('rootSlpPath') or Path.home() / 'Documents/Slippi')


def my_codes():
    """The codes you've added to Slippi: [(name, code, whether it's on)]."""
    ini = LAUNCHER / 'netplay/User/GameSettings/GALE01.ini'
    return [c for c in slp.read_ini(ini) if not c[0].startswith('Boot to')] if ini.exists() else []


def ffmpeg():
    found = shutil.which('ffmpeg')
    links = Path(os.environ.get('LOCALAPPDATA', '')) / 'Microsoft/WinGet/Links/ffmpeg.exe'
    if not found and links.exists():
        found = str(links)
    if not found:
        raise Problem('ffmpeg is missing. Install it with “winget install Gyan.FFmpeg”, then try again.')
    return found


def _set(file, values):
    text = file.read_text(encoding='utf-8')
    for key, value in values.items():
        text, count = re.subn(rf'(?m)^{key} = .*$', lambda _: f'{key} = {value}', text)
        if not count:
            raise Problem(f"Slippi's playback Dolphin has no {key} setting. Its version may have changed.")
    file.write_text(text, encoding='utf-8')


def _dolphin(name, settings, widescreen):
    """A private copy of playback Dolphin, set up. Slippi's own is never changed."""
    source, copy = LAUNCHER / 'playback', HOME / name
    program = source / 'Slippi Dolphin.exe'
    if not program.exists():
        raise Problem("I can't find Slippi's playback Dolphin. Play a replay from the Slippi Launcher once, then try again.")
    stamp, mark = f'{program.stat().st_mtime_ns} {program.stat().st_size}', copy / 'copied.txt'
    try:
        if not mark.exists() or mark.read_text() != stamp:
            shutil.rmtree(copy, ignore_errors=True)
            shutil.copytree(source, copy, ignore=shutil.ignore_patterns('Dump', 'Logs', 'StateSaves', 'ScreenShots'))
            mark.write_text(stamp)
        shutil.rmtree(copy / 'User/Dump', ignore_errors=True)
        for kind in ('Frames', 'Audio'):  # Dolphin writes nothing if these aren't there.
            (copy / 'User/Dump' / kind).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / 'User/Config/GFX.ini', copy / 'User/Config/GFX.ini')
        shutil.copyfile(source / 'User/Config/Dolphin.ini', copy / 'User/Config/Dolphin.ini')
    except OSError as why:
        raise Problem(f"I couldn't set up Dolphin. Is a clip or replay from here still open? ({why})")
    for file, values in settings.items():
        _set(copy / 'User/Config' / file, values)
    cards = {f'Memcard{slot}Path': (copy / f'User/GC/MemoryCard{slot}.USA.raw').as_posix() for slot in 'AB'}  # Not Slippi's own.
    _set(copy / 'User/Config/Dolphin.ini', ALWAYS | cards)
    # 16:9 or 4:3. On auto it changes once the match starts, and Dolphin starts another video when the shape changes.
    _set(copy / 'User/Config/GFX.ini', dict(AspectRatio=1 if widescreen else 2))
    (copy / 'User/GameSettings').mkdir(exist_ok=True)
    (copy / 'User/GameSettings/GALE01.ini').write_text(
        f'[Gecko]\n{_widescreen(source) if widescreen else ""}[Gecko_Enabled]\n$Optional: Lagless FoD\n'
        + ('$Clip Widescreen\n' if widescreen else ''), encoding='utf-8')
    return copy


def _widescreen(source):
    """Slippi's 16:9 code, for playback to have on from the start: the replay's own starts too late for the match's first
    camera. Without its lag reduction, since nothing's recorded with XFB and that both on."""
    codes = {name: code for name, code, _ in slp.read_ini(source / 'Sys/GameSettings/GALE01r2.ini')}
    code = codes.get('Optional: Widescreen 16:9')
    if not code:
        raise Problem("Slippi's playback Dolphin doesn't have its 16:9 code anymore. Its version may have changed.")
    lines = b''.join(part for (_, address), part in slp.split_codes(code) if address not in LAG_REDUCTION).hex().upper()
    return '$Clip Widescreen\n' + ''.join(f'{lines[i:i + 8]} {lines[i + 8:i + 16]}\n' for i in range(0, len(lines), 16))


def _windows(process):
    """A program's visible windows."""
    user, found = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def each(window, _):
        owner = ctypes.c_ulong()
        user.GetWindowThreadProcessId(ctypes.c_void_p(window), ctypes.byref(owner))
        if owner.value == process.pid and user.IsWindowVisible(ctypes.c_void_p(window)):
            found.append(window)
        return True
    user.EnumWindows(each, None)
    return found


def _hide(process):
    """Moves a Dolphin's window off the screen, without taking focus. It stops drawing if it's minimized, and puts itself
    back on the screen if its settings say to start off it."""
    for window in _windows(process):  # The same size, order and focus.
        ctypes.windll.user32.SetWindowPos(ctypes.c_void_p(window), None, -6000, 0, 0, 0, 0x0001 | 0x0004 | 0x0010)


def _ask(window, message, first=0, second=0):
    """Sends a window a message and gives its answer, or None if it's not answering."""
    send, answer = ctypes.windll.user32.SendMessageTimeoutW, ctypes.c_ssize_t()
    send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
    return answer.value if send(window, message, first, second, 2, 1000, ctypes.byref(answer)) else None


def _seek_bar(process):
    """The replay's seek bar in a Dolphin's window, or None. Its values are the replay's frames."""
    user, found = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def each(window, _):
        name = ctypes.create_unicode_buffer(40)
        user.GetClassNameW(ctypes.c_void_p(window), name, 40)
        if name.value == 'msctls_trackbar32' and user.IsWindowVisible(ctypes.c_void_p(window)):
            found.append(window)
        return True
    for window in _windows(process):
        user.EnumChildWindows(ctypes.c_void_p(window), each, None)
    return next((bar for bar in found if (_ask(bar, 0x0401) or 0) < 0), None)  # TBM_GETRANGEMIN: before GO!.


class Player:
    """Dolphin playing a replay, with any repairs its codes need and any codes added."""

    def __init__(self, name, settings, replay, start=slp.FIRST_FRAME, end=None, extra=b''):
        iso = launcher_settings().get('isoPath')
        if not iso or not Path(iso).exists():
            raise Problem("I can't find your Melee ISO. Set it in the Slippi Launcher's settings.")
        data = Path(replay).read_bytes()
        old = slp.read_codes(data)
        codes, self.repaired = slp.repair_codes(old)
        if extra:
            codes = slp.add_codes(codes, extra)
        self.widescreen = slp.is_widescreen(codes)
        self.folder = _dolphin(name, settings, self.widescreen)
        if codes != old:
            replay = self.folder / 'replay.slp'  # Yours is never changed.
            replay.write_bytes(slp.write_codes(data, codes))
        job = dict(mode='normal', replay=str(replay), startFrame=start, isRealTimeMode=False, commandId=str(time.time_ns()))
        if end is not None:
            job['endFrame'] = end
        (self.folder / 'job.json').write_text(json.dumps(job), encoding='utf-8')
        self.log = self.folder / 'out.txt'
        with self.log.open('wb') as out:
            self.process = subprocess.Popen(
                [str(self.folder / 'Slippi Dolphin.exe'), '-i', str(self.folder / 'job.json'), '-b', '-e', iso, '--cout'],
                stdout=out, stderr=subprocess.STDOUT, cwd=self.folder)

    def look(self):
        """(the frame it's on or None, whether it's done, whether the game crashed)"""
        with self.log.open('rb') as file:
            file.seek(max(0, self.log.stat().st_size - 8192))
            tail = file.read()
        frames = re.findall(rb'\[CURRENT_FRAME\] (-?\d+)\s', tail)
        return int(frames[-1]) if frames else None, b'[NO_GAME]' in tail, b'STACK TRACE' in tail

    def seek(self, frame):
        """Goes to a frame with Dolphin's seek bar, and gives whether there was one to use.

        Starting the replay there instead leaves no way to rewind past it. The bar only goes somewhere when the mouse lets go
        of it, and then to the last place it was dragged to, so it's sent a press, a drag to the frame and a release."""
        bar = _seek_bar(self.process)
        if bar is None:
            return False
        user = ctypes.windll.user32
        user.GetParent.restype = ctypes.c_void_p
        size = (ctypes.c_long * 4)()
        user.GetClientRect(ctypes.c_void_p(bar), size)
        low, high = _ask(bar, 0x0401) or 0, _ask(bar, 0x0402) or 1
        spot = round(size[2] * (frame - low) / max(1, high - low)) | size[3] // 2 << 16
        user.PostMessageW(ctypes.c_void_p(bar), 0x0201, 1, spot)  # WM_LBUTTONDOWN
        time.sleep(.05)
        _ask(bar, 0x0405, 1, frame)  # TBM_SETPOS
        _ask(user.GetParent(ctypes.c_void_p(bar)), 0x0114, 5 | frame << 16, bar)  # WM_HSCROLL, SB_THUMBTRACK
        user.PostMessageW(ctypes.c_void_p(bar), 0x0202, 0, spot)  # WM_LBUTTONUP
        return True

    def running(self):
        return self.process.poll() is None

    def close(self):
        if self.running():
            self.process.terminate()
            self.process.wait(10)


def watch(replay, extra=b''):
    return Player('watch', WATCHING, replay, extra=extra)


def _run(command, cancelled):
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=errors, stderr=errors, creationflags=QUIET)
        while process.poll() is None:
            if cancelled():
                process.kill()
                process.wait()
                raise Cancelled
            time.sleep(.1)
        if process.returncode:
            errors.seek(0)
            raise Problem('ffmpeg failed: ' + errors.read().decode('utf-8', 'replace')[-400:])


def film(replay, start, end, outs, extra=b'', progress=lambda part, text: None, cancelled=lambda: False):
    """Films frames start to end of a replay into each of outs, .mp4 or .gif."""
    encoder, info = ffmpeg(), slp.read_info(replay)
    end = min(end, info.last)
    if end <= start:
        raise Problem('The stop has to be after the start, and before the end of the game.')
    first = max(slp.FIRST_FRAME, start - BEFORE)
    progress(0, 'Skipping ahead to your moment…')
    player = Player('film', FILMING, replay, first, end + AFTER, extra)
    try:
        seen, moved = None, time.monotonic()
        while True:
            if cancelled():
                raise Cancelled
            frame, done, crashed = player.look()
            if frame is None:
                _hide(player.process)
            if crashed:
                raise Problem('The game crashed playing this replay. One of its overlay codes may not work in playback.')
            if frame is not None and (frame >= min(end + AFTER, info.last) or done):
                time.sleep(1)  # For the last ones to be written.
                break
            if not player.running():
                raise Problem('Dolphin closed before the clip was done.')
            if frame != seen:
                seen, moved = frame, time.monotonic()
                progress(.8 * max(0, frame - first) / (end + AFTER - first), 'Filming…')
            elif time.monotonic() - moved > (SKIPPING if frame is None else STUCK):
                raise Problem('Dolphin stopped partway through the replay.')
            time.sleep(.1)
    finally:
        player.close()

    progress(.8, 'Saving…')
    dump = player.folder / 'User/Dump'
    video, sound = dump / 'Frames/framedump0.avi', dump / 'Audio/dspdump.wav'
    if not video.exists() or not sound.exists():
        raise Problem("Dolphin didn't record anything.")
    if (dump / 'Frames/framedump1.avi').exists():
        raise Problem('The picture changed shape partway through, so the recording is in pieces.')
    # Its header isn't finished until Dolphin closes on its own, so ffmpeg gets the sound without it.
    raw = dump / 'sound.raw'
    with sound.open('rb') as file, raw.open('wb') as out:
        file.seek(44)
        shutil.copyfileobj(file, out)
    cut = ['-ss', f'{(start - first) / 60:.4f}', '-t', f'{(end - start) / 60:.4f}']
    width, height = (1920, 1080) if player.widescreen else (1440, 1080)
    try:
        for i, out in enumerate(outs):
            out = Path(out)
            out.parent.mkdir(parents=True, exist_ok=True)
            partial = dump / f'clip{out.suffix.lower()}'
            source = [encoder, '-y', '-v', 'error', '-i', str(video)]
            if out.suffix.lower() == '.gif':
                look = (f'fps=25,scale={480 if player.widescreen else 360}:270:flags=lanczos,split[a][b];'
                        '[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=none:diff_mode=rectangle')
                _run([*source, *cut, '-filter_complex', look, '-an', str(partial)], cancelled)
            else:
                _run([*source, '-f', 's16le', '-ar', '32000', '-ac', '2', '-i', str(raw), '-map', '0:v', '-map', '1:a', *cut,
                      '-vf', f'fps=60,scale={width}:{height}:flags=lanczos,setsar=1', '-c:v', 'libx264', '-preset', 'medium',
                      '-crf', '18', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-movflags',
                      '+faststart', str(partial)], cancelled)
            shutil.move(partial, out)
            progress(.8 + .2 * (i + 1) / len(outs), 'Saving…')
    finally:
        shutil.rmtree(dump, ignore_errors=True)  # A minute of video is over a gigabyte.
    return outs


def main():
    if len(sys.argv) < 5:
        raise SystemExit(__doc__)
    limit = slp.read_info(sys.argv[1]).limit
    began = time.time()
    try:
        film(sys.argv[1], *(slp.frame_at(text, limit) for text in sys.argv[2:4]), sys.argv[4:])
    except Problem as why:
        raise SystemExit(str(why))
    print(f'Saved in {time.time() - began:.0f} seconds')


if __name__ == '__main__':
    main()
