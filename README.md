# Slippi Clips

Makes videos and GIFs of moments in Slippi replays with your overlays in them, since it films the real game in Slippi's playback Dolphin. Windows only.

## Install

1. Install the [Slippi Launcher](https://slippi.gg), set your Melee ISO in its settings, and play a replay from it once.
2. Install ffmpeg: in PowerShell, `winget install Gyan.FFmpeg`.
3. Download `Slippi.Clips.exe` from [Releases](https://github.com/tylercrews/slippi-clips/releases) and open it. It isn't signed, so Windows may warn you about it.

## Make a clip

1. **Pick a replay.** They're newest first. Type in Find to narrow them down by player, character, stage or date.
2. **Pick a moment.** Each player has a column of their best combos, and in doubles each team has one of the combos both teammates hit in. Clicking one sets the start and stop. Or type the times as they are on the game's clock, or click **Watch**, which opens the replay at the start you have, and then **Start here** and **Stop here** as it plays.
3. **Make clip.** You get a 1080p, 60 fps MP4 with sound, a GIF (480 wide, 25 fps), or both. **Save to…** changes where they go. Names start with when the game was played and where the clip starts, like `2026-12-29 21-22 at 4m46s`, unless you untick **Start with timestamp**.

**Add overlays…** turns on codes from your Slippi Gecko code list that you didn't have on in that game. One that uses the same hook as a code already in the replay replaces it.

## Good to know

- Your replays and Slippi's own Dolphins are never changed. It uses its own copies in `%LOCALAPPDATA%\Slippi Clips`, which you can delete whenever the app is closed.
- Replays from before Training Mode - Tyro Edition's overlay code fix (T14) crash playback. It repairs a temporary copy of those on its own, the way that project's `scripts/fix_replays.py` does.
- GIFs get big fast. Keep them to a few seconds, or use the MP4.

## Combos

The app works them out itself from what's in the replay, by Slippi's rule: a combo goes on until 45 frames after the last hitstun, grab, knockdown, tech, ledge or death. The columns have the ones with two moves or more that killed or did 25%, best first by damage, moves and KOs. Hits on a teammate don't count. The rules are at the top of `src/combos.py`, and the ranking is `score` and `best`.

## Working on it

    .\build.ps1                          # Makes the exe.
    python src\app.py                    # Runs it without building.
    python -m unittest discover tests    # The tests, which don't need Dolphin.
    python src\film.py GAME.slp 7:43 7:39 clip.mp4 clip.gif    # The exe takes these too.

- `src/slp.py` reads replays and their Gecko codes, `src/combos.py` finds combos, `src/film.py` runs Dolphin and ffmpeg, and `src/app.py` is the window.
- Playback Dolphin has to be set just so to record every frame, in the right shape. The reasons are in the comments in `src/film.py`.
- Its spectator server is off in the copies. It listens on the network, and Windows asks about the firewall for each new copy that does.

## License

[MIT](LICENSE)
