"""Slippi Clips: pick a replay and when to start and stop, and get a video or GIF of it with your overlays."""
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
import datetime
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback

import combos
import film
import slp

SETTINGS = film.HOME / 'settings.json'
COLUMNS = (('date', 'Played', 135), ('players', 'Players', 380), ('stage', 'Stage', 140), ('length', 'Length', 65))
SWATCHES = {'Black': '#2b2b2b', 'Red': '#d43a3a', 'White': '#f4f4f4', 'Green': '#3aa648', 'Blue': '#3a6fd8', 'Yellow': '#e8c832',
            'Pink': '#f08cc0', 'Orange': '#ee8a30', 'Purple': '#8a56c8', 'Cyan': '#58c8dc'}


def load_settings():
    try:
        return json.loads(SETTINGS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def default_folder():
    saved = film.replay_folder() / 'saved clips'
    return saved if saved.is_dir() else Path.home() / 'Videos' / 'Slippi Clips'


def played(path):
    found = re.search(r'(\d{8})T(\d{6})', path.name)
    try:
        return datetime.datetime.strptime(''.join(found.groups()), '%Y%m%d%H%M%S')
    except (AttributeError, ValueError):
        return datetime.datetime.fromtimestamp(path.stat().st_mtime)


def stamp(path, start, limit):
    """What a clip's name starts with: when the game was played, and where in it the clip starts, on its clock."""
    minutes, seconds = slp.clock(max(0, start), limit)[:-2].split(':')
    return f'{played(path):%Y-%m-%d %H-%M} at {minutes}m{seconds}s'


def free_name(folder, stem, kinds):
    """A name none of the clip's files would take from another clip."""
    number = 1
    while True:
        name = stem if number == 1 else f'{stem} ({number})'
        outs = [folder / (name + kind) for kind in kinds]
        if not any(out.exists() for out in outs):
            return outs
        number += 1


class App:
    def __init__(self, root):
        self.root, self.settings, self.news = root, load_settings(), queue.Queue()
        self.infos, self.info, self.player = {}, None, None
        self.going = None  # Where an opened replay is still on its way to: (frame, when it was sent, from where, tries).
        self.busy, self.stop, self.saved = False, threading.Event(), []
        self.folder = Path(self.settings.get('folder') or default_folder())
        root.title('Slippi Clips')
        self.scale = root.winfo_fpixels('1i') / 96
        ttk.Style().configure('Treeview', rowheight=round(21 * self.scale))
        width, height = round(1080 * self.scale), min(round(780 * self.scale), root.winfo_screenheight() - round(90 * self.scale))
        root.geometry(f'{width}x{height}+{(root.winfo_screenwidth() - width) // 2}+{round(10 * self.scale)}')
        root.minsize(round(800 * self.scale), round(560 * self.scale))
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)
        root.rowconfigure(2, weight=1)
        self.build()
        root.protocol('WM_DELETE_WINDOW', self.quit)
        threading.Thread(target=self.read_replays, daemon=True).start()
        self.tick()

    # What's in the window.

    def build(self):
        top = ttk.Frame(self.root, padding=(12, 12, 12, 6))
        top.grid(row=0, sticky='ew')
        top.columnconfigure(1, weight=1)
        ttk.Label(top, text='Find').grid(row=0, column=0, padx=(0, 6))
        self.find = tk.StringVar()
        self.find.trace_add('write', lambda *_: self.fill())
        ttk.Entry(top, textvariable=self.find).grid(row=0, column=1, sticky='ew')
        ttk.Button(top, text='Open a replay…', command=self.open_file).grid(row=0, column=2, padx=(6, 0))

        middle = ttk.Frame(self.root, padding=(12, 0))
        middle.grid(row=1, sticky='nsew')
        middle.columnconfigure(0, weight=1)
        middle.rowconfigure(0, weight=1)
        self.list = ttk.Treeview(middle, columns=[c[0] for c in COLUMNS], show='headings', selectmode='browse', height=7)
        for key, name, width in COLUMNS:
            self.list.heading(key, text=name, anchor='w')
            self.list.column(key, width=round(width * self.scale), stretch=key == 'players')
        self.list.grid(sticky='nsew')
        bar = ttk.Scrollbar(middle, command=self.list.yview)
        bar.grid(row=0, column=1, sticky='ns')
        self.list.configure(yscrollcommand=bar.set)
        self.list.bind('<<TreeviewSelect>>', lambda _: self.picked())
        self.list.bind('<Double-1>', lambda _: self.watch())

        self.columns = ttk.Frame(self.root, padding=(12, 8, 12, 0))  # A column of combos for each player, and team.
        self.columns.grid(row=2, sticky='nsew')
        self.columns.rowconfigure(0, weight=1)
        self.say('Pick a replay to see its best combos.')

        clip = ttk.LabelFrame(self.root, text='Clip', padding=10)
        clip.grid(row=3, sticky='ew', padx=12, pady=8)
        clip.columnconfigure(6, weight=1)
        self.watch_button = ttk.Button(clip, text='Watch', command=self.watch, width=12)
        self.watch_button.grid(row=0, column=0, rowspan=2, sticky='ns', padx=(0, 12))
        self.times, self.marks = [], []
        for row, name in enumerate(('Start', 'Stop')):
            ttk.Label(clip, text=name).grid(row=row, column=1, padx=(0, 6), sticky='w')
            value = tk.StringVar()
            value.trace_add('write', lambda *_: self.show_length())
            ttk.Entry(clip, textvariable=value, width=9).grid(row=row, column=2, pady=2)
            ttk.Button(clip, text='−1s', width=4, command=lambda r=row: self.nudge(r, -60)).grid(row=row, column=3, padx=(6, 0))
            ttk.Button(clip, text='+1s', width=4, command=lambda r=row: self.nudge(r, 60)).grid(row=row, column=4)
            mark = ttk.Button(clip, text=f'{name} here', width=11, command=lambda r=row: self.mark(r), state='disabled')
            mark.grid(row=row, column=5, padx=6)
            self.times.append(value)
            self.marks.append(mark)
        self.hint = ttk.Label(clip, foreground='#555', wraplength=300, justify='left')
        self.hint.grid(row=0, column=6, rowspan=2, sticky='w', padx=(6, 0))

        naming = ttk.Frame(clip)
        naming.grid(row=2, column=0, columnspan=7, sticky='ew', pady=(10, 0))
        naming.columnconfigure(3, weight=1)
        ttk.Label(naming, text='Name').grid(row=0, column=0, padx=(0, 10))
        self.stamped = tk.BooleanVar(value=self.settings.get('stamped', True))
        ttk.Checkbutton(naming, text='Start with timestamp', variable=self.stamped, command=self.show_stamp).grid(row=0, column=1)
        self.stamp_label = ttk.Label(naming, foreground='#555')
        self.stamp_label.grid(row=0, column=2, padx=(10, 0))
        self.name = tk.StringVar()
        ttk.Entry(naming, textvariable=self.name).grid(row=0, column=3, sticky='ew', padx=(6, 0))

        self.extras = extras = ttk.LabelFrame(self.root, text="Add overlays you didn't have on (Ctrl+click for more than one)", padding=10)
        extras.grid(row=4, sticky='ew', padx=12)
        extras.grid_remove()
        extras.columnconfigure(0, weight=1)
        self.codes = [c for c in film.my_codes()]
        self.code_list = tk.Listbox(extras, selectmode='extended', height=5, exportselection=False, activestyle='none')
        self.code_list.bind('<<ListboxSelect>>', lambda _: self.count_extras())
        for name, _, _ in self.codes:
            self.code_list.insert('end', re.sub(r' \(Slippi NTSC 1\.02\)', '', name))
        self.code_list.grid(sticky='ew')
        bar = ttk.Scrollbar(extras, command=self.code_list.yview)
        bar.grid(row=0, column=1, sticky='ns')
        self.code_list.configure(yscrollcommand=bar.set)
        ttk.Button(extras, text='None', width=6, command=self.no_extras).grid(
            row=0, column=2, sticky='n', padx=(6, 0))

        save = ttk.Frame(self.root, padding=12)
        save.grid(row=5, sticky='ew')
        save.columnconfigure(4, weight=1)
        self.video, self.gif = tk.BooleanVar(value=self.settings.get('video', True)), tk.BooleanVar(value=self.settings.get('gif', False))
        ttk.Checkbutton(save, text='Video (MP4)', variable=self.video).grid(row=0, column=0)
        ttk.Checkbutton(save, text='GIF', variable=self.gif).grid(row=0, column=1, padx=10)
        self.extras_button = ttk.Button(save, text='Add overlays…', command=self.toggle_extras)
        self.extras_button.grid(row=0, column=4, sticky='e')
        ttk.Button(save, text='Save to…', command=self.pick_folder).grid(row=0, column=5, padx=6)
        self.make_button = ttk.Button(save, text='Make clip', command=self.make, width=14)
        self.make_button.grid(row=0, column=6)
        self.progress = ttk.Progressbar(save, maximum=1)
        self.progress.grid(row=1, column=0, columnspan=7, sticky='ew', pady=(10, 4))
        self.status = ttk.Label(save, text='Reading your replays…')
        self.status.grid(row=2, column=0, columnspan=5, sticky='w')
        self.show_button = ttk.Button(save, text='Open clip', command=self.open_clip, state='disabled')
        self.show_button.grid(row=2, column=5, padx=6)
        ttk.Button(save, text='Open folder', command=self.open_folder, width=14).grid(row=2, column=6)

    def toggle_extras(self):
        if self.extras.winfo_ismapped():
            self.extras.grid_remove()
        else:
            self.extras.grid()

    def count_extras(self):
        count = len(self.code_list.curselection())
        self.extras_button['text'] = f'Add overlays ({count})' if count else 'Add overlays…'

    def no_extras(self):
        self.code_list.selection_clear(0, 'end')
        self.count_extras()

    # The combos.

    def say(self, text):
        """In place of the columns."""
        for child in self.columns.winfo_children():
            child.destroy()
        self.columns.columnconfigure(0, weight=1)
        ttk.Label(self.columns, text=text, foreground='#555').grid(sticky='w')

    def read_combos(self, info):
        """On its own thread."""
        try:
            found = combos.find(info.path.read_bytes(), info.players)
        except (OSError, ValueError, IndexError, KeyError, slp.struct.error):
            found = None
        self.news.put(('combos', (info, found)))

    def show_combos(self, info, found):
        if info is not self.info:
            return  # Another replay's been picked since.
        if found is None:
            self.say("I couldn't find the combos in this replay. You can still clip it.")
            return
        self.say('')
        self.columns.winfo_children()[0].destroy()
        self.trees = []
        solo, together = found
        teams = {}
        for player in info.players:
            if player.team is not None:
                teams.setdefault(player.team, []).append(player)
        teams = {team: players for team, players in sorted(teams.items()) if len(players) > 1}

        row = ttk.Frame(self.columns)
        row.grid(row=0, column=0, sticky='nsew')
        row.rowconfigure(0, weight=1)
        for column, player in enumerate(info.players):
            mine = [(combo, combos.describe(combo)) for combo in combos.best(solo, player.port)]
            self.add_column(row, column, f'P{player.port + 1}  {player.name}', player.color, f'{player.character}, {player.color}',
                            mine, f'{player.name} {player.character}', 4 if teams else 6)
        self.columns.rowconfigure(1, weight=1 if teams else 0)
        if teams:
            row = ttk.Frame(self.columns)
            row.grid(row=1, column=0, sticky='nsew', pady=(8, 0))
            row.rowconfigure(0, weight=1)
        for column, (team, players) in enumerate(teams.items()):
            characters = [p.character for p in players]
            names = {p.port: p.character if characters.count(p.character) == 1 else p.name for p in players}
            mine = [(combo, combos.describe(combo, 7, names)) for combo in combos.best(together, team)]
            color = slp.TEAMS[team]
            self.add_column(row, column, f'{color} team combos', color, ' + '.join(p.name for p in players), mine,
                            ' + '.join(names.values()), 4)
        self.root.update_idletasks()
        if self.list.exists(str(info.path)):
            self.list.see(str(info.path))  # The list may have gotten shorter.

    def add_column(self, row, column, title, color, detail, mine, who, height):
        """A column of combos: mine is [(combo, its moves)], and who's for the clip's name."""
        row.columnconfigure(column, weight=1, uniform='columns')
        box = ttk.Frame(row)
        box.grid(row=0, column=column, sticky='nsew', padx=(0 if column == 0 else 8, 0))
        box.columnconfigure(0, weight=1)
        box.rowconfigure(1, weight=1)
        head = ttk.Frame(box)
        head.grid(sticky='w', pady=(0, 3))
        head.columnconfigure(1, weight=1)
        ttk.Label(head, text=title, font=('Segoe UI', 11, 'bold')).grid(row=0, column=0, columnspan=2, sticky='w')
        swatch = SWATCHES.get(color)
        if swatch:
            side = round(12 * self.scale)
            tk.Frame(head, width=side, height=side, bg=swatch, highlightthickness=1, highlightbackground='#888').grid(
                row=1, column=0, padx=(0, 5))
        ttk.Label(head, text=detail).grid(row=1, column=1, sticky='w')
        tree = ttk.Treeview(box, columns=('time', 'damage', 'moves'), show='headings', selectmode='browse', height=height)
        for key, name, width in (('time', 'Time', 44), ('damage', 'Damage', 74), ('moves', 'Combo', 110)):
            tree.heading(key, text=name, anchor='w')
            tree.column(key, width=round(width * self.scale), stretch=key == 'moves')
        tree.grid(row=1, column=0, sticky='nsew')
        bar = ttk.Scrollbar(box, command=tree.yview)
        bar.grid(row=1, column=1, sticky='ns')
        tree.configure(yscrollcommand=bar.set)
        for i, (combo, moves) in enumerate(mine):
            tree.insert('', 'end', iid=str(i), values=(slp.clock(combo.start, self.info.limit)[:-2],
                                                       f'{combo.damage:.0f}%' + (' KO' if combo.kill else ''), moves))
        if not mine:
            tree.insert('', 'end', iid='none', values=('', '', 'No big combos'))
        tree.bind('<<TreeviewSelect>>', lambda _: self.pick_combo(tree, mine, who))
        self.trees.append(tree)

    def pick_combo(self, tree, mine, who):
        chosen = tree.selection()
        if not chosen or chosen[0] == 'none':
            return
        for other in self.trees:
            if other is not tree:
                other.selection_remove(*other.selection())
        combo, _ = mine[int(chosen[0])]
        for value, frame in zip(self.times, combo.clip(self.info.last)):
            value.set(slp.clock(frame, self.info.limit))
        victim = next((p.character for p in self.info.players if p.port == combo.victim), '')
        self.name.set(self.clean(f'{who} {combo.damage:.0f}%{" KO" if combo.kill else ""} on {victim}'))

    @staticmethod
    def clean(name):
        """Without what Windows doesn't allow in one."""
        return re.sub(r'[<>:"/\\|?*]', '', name).strip(' .')

    # The replays.

    def read_replays(self):
        """On its own thread, so the window comes up right away."""
        infos = []
        try:
            for path in film.replay_folder().rglob('*.slp'):
                try:
                    infos.append((played(path), slp.read_info(path)))
                except (OSError, ValueError, IndexError, slp.struct.error):
                    continue  # Not a finished replay.
            infos.sort(key=lambda i: i[0], reverse=True)
        except OSError:
            pass
        self.news.put(('replays', infos))

    def add(self, when, info, at='end'):
        key = str(info.path)
        players = ('  vs  ' if len(info.players) == 2 else ', ').join(f'{p.name} ({p.character})' for p in info.players)
        length = int(info.seconds)
        self.infos[key] = (info, (when.strftime('%b %d %Y, %H:%M'), players, info.stage, f'{length // 60}:{length % 60:02}'))
        return key

    def fill(self):
        words = self.find.get().lower().split()
        self.list.delete(*self.list.get_children())
        for key, (_, row) in self.infos.items():
            text = ' '.join(row).lower()
            if all(word in text for word in words):
                self.list.insert('', 'end', iid=key, values=row)
        if self.info and self.list.exists(str(self.info.path)):
            self.list.selection_set(str(self.info.path))

    def open_file(self):
        path = filedialog.askopenfilename(filetypes=[('Slippi replays', '*.slp')], initialdir=film.replay_folder())
        if not path:
            return
        path = Path(path)
        try:
            key = self.add(played(path), slp.read_info(path))
        except (OSError, ValueError, IndexError, slp.struct.error):
            messagebox.showerror('Slippi Clips', "I can't read that replay.")
            return
        self.find.set('')
        self.list.selection_set(key)
        self.list.see(key)

    def picked(self):
        chosen = self.list.selection()
        if not chosen or (self.info and str(self.info.path) == chosen[0]):
            return
        self.close_player()
        self.info = self.infos[chosen[0]][0]
        self.times[0].set(slp.clock(0, self.info.limit))
        self.times[1].set(slp.clock(min(600, self.info.last), self.info.limit))
        self.name.set(self.clean(f"{' vs '.join(p.character for p in self.info.players)} on {self.info.stage}"))
        self.say('Finding combos…')
        threading.Thread(target=self.read_combos, args=(self.info,), daemon=True).start()

    # When it starts and stops.

    def frames(self):
        return [slp.frame_at(value.get(), self.info.limit) for value in self.times]

    def nudge(self, row, frames):
        if not self.info:
            return
        try:
            frame = slp.frame_at(self.times[row].get(), self.info.limit) + frames
        except ValueError:
            return
        self.times[row].set(slp.clock(max(0, min(frame, self.info.last)), self.info.limit))

    def stamp(self):
        """The name's timestamp, or nothing if it's off or there's no start yet."""
        try:
            if self.info and self.stamped.get():
                return stamp(self.info.path, slp.frame_at(self.times[0].get(), self.info.limit), self.info.limit)
        except ValueError:
            pass
        return ''

    def show_stamp(self):
        self.stamp_label['text'] = self.stamp()

    def show_length(self):
        if not self.info:
            return
        self.show_stamp()
        try:
            start, end = self.frames()
            end = min(end, self.info.last)
            clock = 'as on the game clock, which counts down' if self.info.limit else 'from the start of the game'
            text = f'{(end - start) / 60:.1f} seconds long.' if end > start else 'The stop has to be after the start.'
            self.hint['text'] = f'{text}\nTimes are {clock}.'
        except ValueError as why:
            self.hint['text'] = str(why)

    def extra(self):
        return b''.join(self.codes[i][1] for i in self.code_list.curselection())

    def watch(self):
        if self.player:
            self.close_player()
            return
        if not self.info or self.busy:
            return
        try:
            start = min(slp.frame_at(self.times[0].get(), self.info.limit), max(0, self.info.last - 60))
            self.player = film.watch(self.info.path, self.extra())
        except (film.Problem, OSError, ValueError) as why:
            messagebox.showerror('Slippi Clips', str(why))
            return
        self.watch_button['text'] = 'Close replay'
        self.going = (start, 0, 0, 0) if start > 0 else None
        self.status['text'] = 'Opening the replay…'

    def arrived(self, frame):
        """Gets a replay that just opened to the start that was picked, and gives whether it's there."""
        if self.going is None:
            return True
        start, sent, origin, tries = self.going
        waited = time.monotonic() - sent
        if frame >= start or tries and waited > 120:
            self.going = None
        elif not tries or waited > 6 and frame - origin < 600:  # It's still just playing, so the bar didn't take it.
            if tries < 3 and self.player.seek(start):
                self.going = start, time.monotonic(), frame, tries + 1
            elif tries == 3 or frame > 300:  # The bar isn't ready until a bit after the first frame.
                self.going = None
                messagebox.showinfo('Slippi Clips', "I couldn't skip ahead. Use the seek bar at the bottom of Dolphin's window.")
        return self.going is None

    def mark(self, row):
        frame = self.player.look()[0] if self.player else None
        if frame is not None:
            self.times[row].set(slp.clock(max(0, frame), self.info.limit))

    def close_player(self):
        if self.player:
            self.player.close()
        self.player = self.going = None
        self.watch_button['text'] = 'Watch'
        for mark in self.marks:
            mark['state'] = 'disabled'

    # Making it.

    def pick_folder(self):
        folder = filedialog.askdirectory(initialdir=self.folder)
        if folder:
            self.folder = Path(folder)
            self.status['text'] = f'Clips go in {self.folder}'

    def make(self):
        if self.busy:
            self.stop.set()
            self.status['text'] = 'Cancelling…'
            return
        kinds = [kind for kind, on in (('.mp4', self.video), ('.gif', self.gif)) if on.get()]
        if not self.info or not kinds:
            messagebox.showinfo('Slippi Clips', 'Pick Video, GIF or both.' if self.info else 'Pick a replay first.')
            return
        try:
            start, end = self.frames()
            if min(end, self.info.last) <= start:
                raise ValueError('The stop has to be after the start, and before the end of the game.')
        except ValueError as why:
            messagebox.showinfo('Slippi Clips', str(why))
            return
        self.close_player()
        outs = free_name(self.folder, f"{self.stamp()} {self.clean(self.name.get()) or 'Clip'}".strip(), kinds)
        self.busy = True
        self.stop.clear()
        self.make_button['text'] = 'Cancel'
        self.watch_button['state'] = 'disabled'
        work = (self.info.path, start, end, outs, self.extra(), lambda part, text: self.news.put(('progress', (part, text))),
                self.stop.is_set)
        threading.Thread(target=self.film, args=work, daemon=True).start()

    def film(self, *work):
        try:
            self.news.put(('saved', film.film(*work)))
        except film.Cancelled:
            self.news.put(('failed', None))
        except (film.Problem, ValueError, OSError) as why:
            self.news.put(('failed', str(why)))
        except Exception:
            self.news.put(('failed', traceback.format_exc()))

    def done(self, status):
        self.busy = False
        self.progress['value'] = 0
        self.make_button['text'] = 'Make clip'
        self.watch_button['state'] = 'normal'
        self.status['text'] = status

    def tick(self):
        """Picks up what the other threads and Dolphin have to say, ten times a second."""
        while not self.news.empty():
            kind, what = self.news.get()
            if kind == 'replays':
                for when, info in what:
                    self.add(when, info)
                self.fill()
                self.status['text'] = f'{len(what):,} replays. Pick one, then set when to start and stop.' if what else \
                    f'No replays in {film.replay_folder()}. Use “Open a replay…”.'
            elif kind == 'combos':
                self.show_combos(*what)
            elif kind == 'progress' and not self.stop.is_set():
                self.progress['value'], self.status['text'] = what
            elif kind == 'saved':
                self.saved = what
                self.show_button['state'] = 'normal'
                sizes = ', '.join(f'{out.name} ({out.stat().st_size / 1e6:.1f} MB)' for out in what)
                self.done(f'Saved {sizes}')
            elif kind == 'failed':
                self.done('Cancelled.' if what is None else "That didn't work.")
                if what:
                    messagebox.showerror('Slippi Clips', what)
        if self.player:
            frame, _, crashed = self.player.look()
            if not self.player.running():
                self.close_player()
                self.status['text'] = 'Replay closed.'
            elif crashed:
                self.close_player()
                self.status['text'] = 'The game crashed playing this replay.'
            elif frame is not None and not self.arrived(frame):
                self.status['text'] = f'Skipping ahead to {slp.clock(self.going[0], self.info.limit)}…'
            elif frame is not None:
                for mark in self.marks:
                    mark['state'] = 'normal'
                self.status['text'] = f'Now at {slp.clock(max(0, frame), self.info.limit)}'
        self.root.after(100, self.tick)

    def open_clip(self):
        if self.saved and self.saved[0].exists():
            os.startfile(self.saved[0])

    def open_folder(self):
        if self.saved and self.saved[0].exists():
            subprocess.Popen(f'explorer /select,"{self.saved[0]}"')
        else:
            self.folder.mkdir(parents=True, exist_ok=True)
            os.startfile(self.folder)

    def quit(self):
        self.stop.set()
        self.close_player()
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS.write_text(json.dumps(dict(folder=str(self.folder), video=self.video.get(), gif=self.gif.get(),
                                            stamped=self.stamped.get())), encoding='utf-8')
        if self.busy:
            self.root.after(1500, self.root.destroy)  # For the filming Dolphin to be closed.
        else:
            self.root.destroy()


def main():
    if len(sys.argv) > 1:  # A replay, times and files, as film.py takes them.
        film.main()
        return
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # Sharp text on scaled screens.
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()
