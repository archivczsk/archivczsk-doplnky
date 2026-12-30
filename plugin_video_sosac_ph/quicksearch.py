# -*- coding: utf-8 -*-
#
# Screen for quick searching of title. Title can be entered by selecting letters from matrix
# or by pressing numbers on remote control - one press for each letter.

import re
import threading
from time import localtime

from twisted.internet import defer, reactor

from enigma import (
	eListboxPythonMultiContent, ePoint, eSize, gFont, getDesktop, gRGB,
	RT_HALIGN_LEFT, RT_VALIGN_CENTER
)
from Components.ActionMap import ActionMap
from Components.Label import Label
from Components.MenuList import MenuList
from Components.MultiContent import MultiContentEntryText
from Components.Pixmap import Pixmap
from Components.config import config
from Screens.Screen import Screen

from Plugins.Extensions.archivCZSK.colors import getEscapeColorFromHexString
from Plugins.Extensions.archivCZSK.compat import eCompatTimer
from Plugins.Extensions.archivCZSK.engine.tools.logger import log
from Plugins.Extensions.archivCZSK.engine.tools.task import callFromThread
from Plugins.Extensions.archivCZSK.engine.tools.util import toString
from Plugins.Extensions.archivCZSK.gui.common import LoadingScreen
from Plugins.Extensions.archivCZSK.gui.poster import PosterPixmapHandler

from .titleindex import TITLE, YEAR, LANG, ID, KEY, ALT, SPANS, UPDATE_NEWS, UPDATE_FULL, SearchResult, title_spans, to_t9

MODE_MATRIX = 'matrix'
MODE_T9 = 't9'

CMD_SPACE = 'space'
CMD_DELETE = 'delete'
CMD_LIST = 'list'

COLOR_BG = 0x0b0b0d
COLOR_CELL = 0x17191d
COLOR_CELL_ACTIVE = 0x1f5f9e
COLOR_TEXT = 0xffffff
COLOR_DISABLED = 0x5a5d62
COLOR_HEADER = 0x8fa3b3

GRID_COLS = 6
CELL_W, CELL_H, CELL_GAP = 99, 68, 8
GRID_X, GRID_Y = 22, 252

# (what, row, column, column span)
MATRIX = [ (c, i // GRID_COLS, i % GRID_COLS, 1) for i, c in enumerate('ABCDEFGHIJKLMNOPQRSTUVWXYZ') ]
MATRIX += [ (CMD_SPACE, 4, 2, 2), (CMD_DELETE, 4, 4, 2) ]
MATRIX += [ (c, 5 + i // GRID_COLS, i % GRID_COLS, 1) for i, c in enumerate('0123456789') ]
MATRIX += [ (CMD_LIST, 6, 4, 2) ]
CELL_DELETE = [ cell[0] for cell in MATRIX ].index(CMD_DELETE)

KEYPAD = [
	('1', '1'), ('2', 'ABC'), ('3', 'DEF'),
	('4', 'GHI'), ('5', 'JKL'), ('6', 'MNO'),
	('7', 'PQRS'), ('8', 'TUV'), ('9', 'WXYZ'),
	('<', None), ('0', None), ('^v', None)
]
KEYPAD_W, KEYPAD_H = 206, 125

# maximal length of row in list
MAX_ROW_LEN = 74
LIST_ROW_H = 50
LIST_ROWS_FULL = 13
LIST_ROWS_DETAIL = 7

# #################################################################################################

def format_time(timestamp):
	t = localtime(timestamp)
	return '%d. %d. %d %d:%02d' % (t.tm_mday, t.tm_mon, t.tm_year, t.tm_hour, t.tm_min)

# #################################################################################################

def scale_skin(skin, ratio):
	return re.sub(r'\*(\d+)\*', lambda m: str(int(round(int(m.group(1)) * ratio))), '\n'.join(skin))

# #################################################################################################

def skin_label(skin, name, x, y, w, h, font, halign='left', color='ffffff', bg=None, z=1, valign='center', wrap=False):
	skin.append('<widget name="%s" position="*%d*,*%d*" size="*%d*,*%d*" font="Regular;*%d*" halign="%s" valign="%s" foregroundColor="#%s" backgroundColor="#%s" transparent="%d" zPosition="%d"%s/>' % (
		name, x, y, w, h, font, halign, valign, color, bg or '0b0b0d', 0 if bg else 1, z, '' if wrap else ' noWrap="1"'
	))

# #################################################################################################

def _rect(what, row, col, span):
	x = GRID_X + col * (CELL_W + CELL_GAP)
	y = GRID_Y + row * (CELL_H + CELL_GAP)
	return x, y, span * CELL_W + (span - 1) * CELL_GAP, CELL_H

# #################################################################################################

def build_skin(ratio):
	'''
	Creates skin for FullHD resolution and then recalculates all values between asterisks for used resolution
	'''
	skin = ['<screen name="SosacQuickSearchScreen" position="center,center" size="*1800*,*840*" backgroundColor="#0b0b0d" title="Quick search">']

	def label(*args, **kwargs):
		skin_label(skin, *args, **kwargs)

	for i, (name, color) in enumerate((('key_red', '8d1f1f'), ('key_green', '1f6b34'), ('key_yellow', '8a7413'), ('key_blue', '1f438d'))):
		label(name, 10 + i * 447, 6, 437, 57, 28, 'center', bg=color)

	label('path_label', 12, 78, 1776, 38, 27, color='c4c4c4')
	skin.append('<eLabel position="*12*,*117*" size="*1776*,1" backgroundColor="#c4c4c4"/>')
	skin.append('<eLabel position="*678*,*117*" size="1,*716*" backgroundColor="#c4c4c4"/>')

	label('hint', 22, 128, 636, 36, 25, color='c4c4c4')
	label('input', 22, 170, 400, 64, 44, bg='17191d')
	label('input_text', 422, 170, 236, 64, 40, 'right', color='5fd08a', bg='17191d')
	skin.append('<eLabel position="*22*,*234*" size="*636*,*3*" backgroundColor="#fce083"/>')

	# frame is under the cells and only its borders are visible
	skin.append('<widget name="frame" position="*17*,*247*" size="*109*,*78*" backgroundColor="#ffffff" zPosition="1" font="Regular;*10*"/>')
	for i, cell in enumerate(MATRIX):
		x, y, w, h = _rect(*cell)
		label('cell_%d' % i, x, y, w, h, 34 if cell[3] == 1 else 26, 'center', bg='17191d', z=2, valign='top' if cell[3] == 1 else 'center')
		if cell[3] == 1:
			label('count_%d' % i, x, y + h - 24, w, 22, 18, 'center', z=3)

	for i in range(len(KEYPAD)):
		x = GRID_X + (i % 3) * (KEYPAD_W + 9)
		y = GRID_Y + (i // 3) * (KEYPAD_H + 9)
		label('key_%d' % i, x, y, KEYPAD_W, KEYPAD_H, 44, 'center', bg='17191d', z=2)
		label('keytext_%d' % i, x, y + KEYPAD_H - 42, KEYPAD_W, 32, 24, 'center', color='c4c4c4', z=3)

	skin.append('<widget name="list" position="*690*,*131*" size="*1100*,*%d*" backgroundColor="#0b0b0d" transparent="1" scrollbarMode="showNever" zPosition="1"/>' % (LIST_ROWS_FULL * LIST_ROW_H))
	label('message', 700, 300, 1080, 120, 30, 'center', color='c4c4c4', z=2, wrap=True)

	skin.append('<widget name="poster" position="*690*,*492*" size="*225*,*300*" zPosition="2" alphatest="on"/>')
	label('detail_title', 940, 492, 845, 42, 32, color='fce083')
	label('detail_alt', 940, 532, 845, 34, 25, color='9fb4c4')
	label('detail_info', 940, 566, 845, 36, 26, color='ccc91c')
	skin.append('<widget name="detail_plot" position="*940*,*606*" size="*845*,*172*" font="Regular;*25*" backgroundColor="#0b0b0d" transparent="1" zPosition="1"/>')

	label('status_left', 22, 796, 640, 36, 22, color='dddddd')
	label('status_right', 700, 796, 250, 36, 22, color='dddddd')
	label('status_data', 950, 796, 605, 36, 22, 'right', color='dddddd')
	label('status_update', 950, 796, 838, 36, 22, 'right', color='fce083')
	label('menu_key', 1568, 800, 80, 28, 20, 'center', bg='33404a')
	label('menu_text', 1655, 796, 133, 36, 22, 'right', color='dddddd')
	skin.append('<widget name="progress" position="*690*,*834*" size="*1098*,*4*" backgroundColor="#fce083" zPosition="1" font="Regular;*10*"/>')
	skin.append('</screen>')

	return scale_skin(skin, ratio)

# #################################################################################################

class TitleList(MenuList):
	def __init__(self, ratio):
		MenuList.__init__(self, [], content=eListboxPythonMultiContent)
		self.ratio = ratio
		self.rows = None
		self.l.setFont(0, gFont('Regular', int(round(30 * ratio))))
		self.l.setFont(1, gFont('Regular', int(round(22 * ratio))))
		self.l.setItemHeight(int(round(LIST_ROW_H * ratio)))

	def set_items(self, items):
		'''
		items - list of (is_header, text)
		'''
		w, h, x = int(1080 * self.ratio), int(round(LIST_ROW_H * self.ratio)), int(10 * self.ratio)
		flags = RT_HALIGN_LEFT | RT_VALIGN_CENTER
		result = []
		for is_header, text in items:
			if is_header:
				# the first value is None, so the row is not selectable
				result.append([None, MultiContentEntryText(pos=(x, 0), size=(w, h), font=1, flags=flags, text=text, color=COLOR_HEADER)])
			else:
				result.append([text, MultiContentEntryText(pos=(x, 0), size=(w, h), font=0, flags=flags, text=text)])
		self.setList(result)

	def set_rows(self, rows):
		# change of size resets position in list, so do it only when needed
		if self.instance and self.rows != rows:
			self.rows = rows
			idx = self.getSelectionIndex()
			self.instance.resize(eSize(int(round(1100 * self.ratio)), int(round(LIST_ROW_H * self.ratio)) * rows))
			if idx is not None:
				self.moveToIndex(idx)

# #################################################################################################

class UpdateMenuScreen(Screen):
	'''
	Lets user to choose which titles should be downloaded. Closes with UPDATE_NEWS, UPDATE_FULL or None.
	'''
	def __init__(self, session, title, options, info):
		'''
		options - list of (value, name, description)
		'''
		ratio = getDesktop(0).size().width() / 1920.0
		skin = ['<screen name="SosacUpdateMenuScreen" position="center,center" size="*920*,*420*" zPosition="10" flags="wfNoBorder" backgroundColor="#8fa3b3" title="Update">']
		skin.append('<eLabel position="*2*,*2*" size="*916*,*416*" backgroundColor="#14181c" zPosition="0"/>')
		skin_label(skin, 'menu_title', 26, 8, 870, 58, 31, color='fce083')
		for i in range(2):
			y = 72 + i * 104
			skin.append('<widget name="bg_%d" position="*2*,*%d*" size="*916*,*104*" backgroundColor="#1f5f9e" zPosition="1" font="Regular;*10*"/>' % (i, y))
			skin_label(skin, 'name_%d' % i, 26, y + 10, 870, 44, 31, z=2)
			skin_label(skin, 'desc_%d' % i, 26, y + 56, 870, 34, 23, color='c4d2de', z=2)
		skin_label(skin, 'info', 26, 290, 870, 116, 23, color='c3ced6', wrap=True)
		skin.append('</screen>')
		self.skin = scale_skin(skin, ratio)
		Screen.__init__(self, session)
		self.skinName = 'SosacUpdateMenuScreen'
		self.options = options
		self.idx = 0

		self['menu_title'] = Label(toString(title))
		self['info'] = Label(toString(info))
		for i, (_value, name, desc) in enumerate(options):
			self['bg_%d' % i] = Label('')
			self['name_%d' % i] = Label(toString(name))
			self['desc_%d' % i] = Label(toString(desc))

		self['actions'] = ActionMap(['archivCZSKActions'], {
			'ok': lambda: self.close(self.options[self.idx][0]),
			'cancel': lambda: self.close(None),
			'menu': lambda: self.close(None),
			'up': self.key_move,
			'down': self.key_move,
		}, -2)
		self.onLayoutFinish.append(self.draw)

	def key_move(self):
		self.idx = 1 - self.idx
		self.draw()

	def draw(self):
		for i in range(2):
			if i == self.idx:
				self['bg_%d' % i].show()
			else:
				self['bg_%d' % i].hide()

# #################################################################################################

class SosacQuickSearchScreen(Screen):
	def __init__(self, session, name, title, catalogue, movies, state, get_detail, translate):
		'''
		catalogue - Catalogue instance
		movies - True for movies, False for tv shows
		state - dictionary with last used values, will be updated on close
		get_detail(entry) - returns dictionary with keys img, info, plot. It is called from background thread.
		'''
		self.ratio = getDesktop(0).size().width() / 1920.0
		self.skin = build_skin(self.ratio)
		Screen.__init__(self, session)
		self.skinName = 'SosacQuickSearchScreen'
		self._ = translate
		self.screen_name = name
		self.screen_title = title
		self.catalogue = catalogue
		self.movies = movies
		self.state = state
		self.get_detail = get_detail

		self.mode = state.get('mode', MODE_MATRIX)
		self.prefix = state.get('prefix', u'')
		self.digits = state.get('digits', u'')
		self.dubbed_only = state.get('dubbed_only', False)
		self.in_list = state.get('in_list', False)
		self.cell = state.get('cell', 0)
		self.wanted_id = state.get('id')
		# rows in list - (header, entry), one of them is always None
		self.rows = []
		self.result = SearchResult()
		self.next_chars = {}
		self.used_titles = None
		self.menu_opened = False
		self.widget_cache = {}
		self.alive = True
		self.update_pending = False
		self.detail_id = None
		self.detail_cache = {}
		self.detail_shown = None

		for name in ('key_red', 'key_green', 'key_yellow', 'key_blue', 'path_label', 'hint', 'input', 'input_text', 'frame',
				'message', 'detail_title', 'detail_alt', 'detail_info', 'detail_plot', 'status_left', 'status_right', 'status_data', 'status_update',
				'menu_key', 'menu_text', 'progress'):
			self[name] = Label('')

		for i, cell in enumerate(MATRIX):
			self['cell_%d' % i] = Label('')
			if cell[3] == 1:
				self['count_%d' % i] = Label('')

		for i in range(len(KEYPAD)):
			self['key_%d' % i] = Label('')
			self['keytext_%d' % i] = Label('')

		self['list'] = TitleList(self.ratio)
		self['poster'] = Pixmap()
		self.poster = PosterPixmapHandler(self['poster'])

		actions = {
			'ok': self.key_ok,
			'cancel': self.key_cancel,
			'up': lambda: self.key_move(-1, 0),
			'down': lambda: self.key_move(1, 0),
			'left': lambda: self.key_move(0, -1),
			'right': lambda: self.key_move(0, 1),
			'channelUp': lambda: self.key_page(-1),
			'channelDown': lambda: self.key_page(1),
			'red': self.key_delete,
			'green': self.key_switch,
			'yellow': self.key_clear,
			'blue': self.key_dubbed,
			'menu': self.key_menu,
		}
		for d in '0123456789':
			actions[d] = lambda digit=d: self.key_number(digit)

		# number actions must be the first one, because some numbers are mapped also in archivCZSKActions
		self['actions'] = ActionMap(['NumberActions', 'archivCZSKActions'], actions, -2)

		self.preview_timer = eCompatTimer(self.refresh_results)
		self.detail_timer = eCompatTimer(self.load_detail)
		self.onLayoutFinish.append(self.layout_finished)
		self.onClose.append(self.cleanup)

	# #################################################################################################

	def layout_finished(self):
		self.setTitle(toString(self.screen_name))
		self['path_label'].setText(toString(self.screen_title))
		self['key_red'].setText(toString(self._("Delete letter")))
		self['key_yellow'].setText(toString(self._("Delete all")))

		names = {
			CMD_SPACE: self._("space"),
			CMD_DELETE: self._("delete"),
			CMD_LIST: self._("list"),
		}
		for i, cell in enumerate(MATRIX):
			self['cell_%d' % i].setText(toString(names.get(cell[0], cell[0])))

		keypad_names = { '<': self._("delete"), '0': self._("space"), '^v': self._("choose title") }
		for i, (key, text) in enumerate(KEYPAD):
			self['key_%d' % i].setText(key)
			self['keytext_%d' % i].setText(toString(text if text is not None else keypad_names[key]) if key != '1' else '')

		self['menu_key'].setText('MENU')
		self['menu_text'].setText(toString(self._("update")))
		self.catalogue.on_update = self.catalogue_updated
		self.catalogue.open()
		self.request_titles()
		self.refresh_all()

	# #################################################################################################

	def cleanup(self):
		self.alive = False
		# running update will be finished on background
		self.catalogue.on_update = None
		self.preview_timer.stop()
		self.detail_timer.stop()
		del self.preview_timer
		del self.detail_timer
		self.poster.cleanup()

		self.state.clear()
		self.state.update({
			'mode': self.mode,
			'prefix': self.prefix,
			'digits': self.digits,
			'dubbed_only': self.dubbed_only,
			'in_list': self.in_list,
			'cell': self.cell,
			'id': self.wanted_id
		})

	# #################################################################################################
	# loading of titles on background

	def request_titles(self):
		if self.mode == MODE_MATRIX and not self.catalogue.complete():
			self.catalogue.search_remote(self.prefix)

	def catalogue_updated(self):
		# called from background thread
		if not self.update_pending:
			self.update_pending = True
			reactor.callFromThread(self.catalogue_updated_gui)

	def catalogue_updated_gui(self):
		self.update_pending = False
		if self.alive:
			if self.get_titles() is not self.used_titles:
				self.refresh_all()
			else:
				self.draw_status()

	def get_titles(self):
		return self.catalogue.get_titles(self.prefix, self.mode == MODE_T9)

	# #################################################################################################
	# drawing

	def set_text(self, name, text):
		if self.widget_cache.get((name, 't')) != text:
			self.widget_cache[(name, 't')] = text
			self[name].setText(toString(text))

	def set_color(self, name, fg=None, bg=None):
		if self.widget_cache.get((name, 'c')) != (fg, bg):
			self.widget_cache[(name, 'c')] = (fg, bg)
			instance = self[name].instance
			if instance:
				if fg is not None:
					instance.setForegroundColor(gRGB(fg))
				if bg is not None:
					instance.setBackgroundColor(gRGB(bg))
				instance.invalidate()

	def set_visible(self, name, visible):
		if self.widget_cache.get((name, 'v')) != visible:
			self.widget_cache[(name, 'v')] = visible
			if visible:
				self[name].show()
			else:
				self[name].hide()

	# #################################################################################################

	def find(self, text):
		titles = self.get_titles()
		if titles is None:
			return SearchResult()

		return titles.search(text, self.mode == MODE_T9, self.dubbed_only, self.catalogue.MAX_RESULTS)

	# #################################################################################################

	def refresh_all(self):
		self.used_titles = self.get_titles()
		if self.mode == MODE_MATRIX:
			self.next_chars = self.find(self.prefix).next_chars

		self.refresh_results()
		self.draw_left()

	# #################################################################################################

	def cell_enabled(self, what):
		if what == CMD_DELETE:
			return len(self.prefix) > 0
		elif what == CMD_LIST:
			return self.result.total > 0
		elif what == CMD_SPACE:
			return self.prefix != u'' and not self.prefix.endswith(u' ')
		elif len(self.prefix) < 3 or not self.catalogue.complete():
			# middle of the words is searched from 3 letters, so it's not known yet if there will be something
			return True
		else:
			return what in self.next_chars

	# #################################################################################################

	def draw_left(self):
		matrix = self.mode == MODE_MATRIX

		self.set_text('key_green', self._("Numbers") if matrix else self._("Letter matrix"))
		self.set_text('key_blue', self._("All languages") if self.dubbed_only else self._("Only CZ/SK dubbing"))
		self.set_text('hint', self._("Title contains") if matrix else self._("Pressed on remote control"))
		self.set_text('input', ' ' + (self.prefix.replace(u' ', u'_') + u'_' if matrix else self.digits))

		for i in range(len(KEYPAD)):
			self.set_visible('key_%d' % i, not matrix)
			self.set_visible('keytext_%d' % i, not matrix)
			if not matrix:
				self.set_color('key_%d' % i, COLOR_TEXT, COLOR_CELL_ACTIVE if self.digits and KEYPAD[i][0] == self.digits[-1] else COLOR_CELL)

		self.set_visible('frame', matrix and not self.in_list)
		max_count = max(self.next_chars.values()) if self.next_chars else 1

		for i, cell in enumerate(MATRIX):
			name = 'cell_%d' % i
			self.set_visible(name, matrix)
			if cell[3] == 1:
				self.set_visible('count_%d' % i, matrix)

			if not matrix:
				continue

			n = self.next_chars.get(u' ' if cell[0] == CMD_SPACE else cell[0], 0)
			bg = COLOR_CELL
			if n:
				# the more titles, the lighter color
				bg = (24 + 20 * n // max_count) << 16 | (50 + 75 * n // max_count) << 8 | (75 + 105 * n // max_count)

			fg = COLOR_TEXT if self.cell_enabled(cell[0]) else COLOR_DISABLED
			self.set_color(name, fg, bg)
			if cell[3] == 1:
				self.set_text('count_%d' % i, str(n) if n else '')

		if matrix:
			x, y, w, h = _rect(*MATRIX[self.cell])
			r = self.ratio
			self['frame'].instance.resize(eSize(int((w + 10) * r), int((h + 10) * r)))
			self['frame'].instance.move(ePoint(int((x - 5) * r), int((y - 5) * r)))

		self.draw_status()

	# #################################################################################################

	def draw_status(self):
		catalogue = self.catalogue
		running, progress, timestamp = catalogue.running, catalogue.progress, catalogue.time()
		data = update = ''

		if running:
			if timestamp:
				update = self._("Updating list of movies") if self.movies else self._("Updating list of tv shows")
				update = '%s: %d %%   %s %s' % (update, progress, self._("still searching in the one from"), format_time(timestamp))
			else:
				update = self._("Downloading list of movies for the first time") if self.movies else self._("Downloading list of tv shows for the first time")
				update = '%s: %d %%' % (update, progress)
		elif catalogue.loading or (not timestamp and not catalogue.failed):
			update = self._("Loading titles") + '...'
		elif catalogue.failed:
			data = self._("Update failed")
			if timestamp:
				data += u', ' + self._("list is from") + ' ' + format_time(timestamp)
		else:
			data = (self._("List of movies from") if self.movies else self._("List of tv shows from")) + ' ' + format_time(timestamp)

		self.set_text('status_data', data)
		self.set_text('status_update', update)
		for name in ('menu_key', 'menu_text'):
			self.set_visible(name, not update)

		self.set_visible('progress', bool(running))
		if running:
			self['progress'].instance.resize(eSize(max(1, int(1098 * self.ratio * progress / 100)), max(2, int(4 * self.ratio))))

	# #################################################################################################

	def shown_prefix(self):
		'''
		In matrix is shown preview for currently highlighted letter
		'''
		if self.mode == MODE_MATRIX and not self.in_list:
			what = MATRIX[self.cell][0]
			if what == CMD_SPACE:
				what = u' '
			if len(what) == 1:
				if not self.prefix or what in self.next_chars:
					return self.prefix + what

		return self.prefix

	# #################################################################################################

	def refresh_results(self):
		if not self.alive:
			return

		prefix = self.shown_prefix()
		selected = self.selected()
		selected_id = selected[ID] if selected and self.in_list else self.wanted_id

		titles = self.get_titles()
		self.result = self.find(self.digits if self.mode == MODE_T9 else prefix)
		total = self.result.total
		names = (self._("At the beginning of title"), self._("Inside of title"), self._("In the middle of word"))

		self.rows = []
		for name, group, count in zip(names, self.result.groups, self.result.counts):
			if group:
				header = u'%s \u00b7 %d' % (name, count)
				if count > len(group):
					header += u' (%s %d)' % (self._("shown first"), len(group))
				self.rows.append( (header, None) )
				self.rows.extend( (None, titles.get_entry(found)) for found in group )

		self['list'].set_items([ (True, toString(header)) if header else (False, self.format_entry(entry)) for header, entry in self.rows ])

		idx = 1
		for i, (_header, e) in enumerate(self.rows):
			if e and e[ID] == selected_id:
				idx = i
				break

		if self.rows:
			self['list'].moveToIndex(idx)

		if self.in_list and not self.rows and self.mode == MODE_MATRIX and titles is not None:
			self.in_list = False
			self.draw_left()

		if self.rows:
			message = ''
		elif not (self.digits if self.mode == MODE_T9 else self.prefix):
			message = self._("Choose letters or press numbers on remote control. For example 2-8-2-8 will find AVATAR.")
		elif self.catalogue.complete():
			message = self._("Nothing found")
		elif self.catalogue.failed:
			message = self._("Loading of titles failed")
		else:
			message = self._("Loading titles") + '...'
		self.set_text('message', message)
		self.set_visible('message', bool(message))
		self.set_text('status_right', '%s: %d' % (self._("Found titles"), total) if total else '')
		self.selection_changed()

	# #################################################################################################

	def format_entry(self, entry):
		title, alt = entry[TITLE], entry[ALT]
		lang = ', '.join('+'.join([p if i else p.upper() for i, p in enumerate(l.split('+'))]) for l in entry[LANG].split(',') if l)
		year = ' (%d)' % entry[YEAR] if entry[YEAR] else ''

		alt_spans = title_spans(alt, entry[SPANS]) if alt else []
		if alt:
			# language and year must be always visible, so show only part of name around the found text
			size = max(20, MAX_ROW_LEN - len(title) - len(lang) - len(year) - 6)
			end = alt_spans[-1][1] if alt_spans else 0
			if len(alt) > size:
				skip = max(0, min(end + 3, len(alt)) - size)
				if skip:
					alt = u'\u2026' + alt[skip:]
					alt_spans = [ (max(1, a - skip + 1), b - skip + 1) for a, b in alt_spans if b > skip ]
				if len(alt) > size + 1:
					alt = alt[:size] + u'\u2026'

		if config.plugins.archivCZSK.colored_items.value:
			def color(c, text, back='ffffff'):
				return u'\\c%s%s\\c%s' % (getEscapeColorFromHexString(c), text, getEscapeColorFromHexString(back))

			def highlight(text, spans, back):
				result, pos = u'', 0
				for start, end in spans:
					result += text[pos:start] + color('5fd08a', text[start:end], back)
					pos = end
				return result + text[pos:]

			if alt:
				title += u' ' + color('9fb4c4', u'(' + highlight(alt, alt_spans, '9fb4c4') + u')')
			else:
				title = highlight(title, title_spans(title, entry[SPANS]), 'ffffff')
			lang = color('fce083', lang) if lang else ''
		elif alt:
			title += u' (' + alt + u')'

		return toString(u'%s%s%s' % (title, u' - ' + lang if lang else u'', year))

	# #################################################################################################

	def selected(self):
		idx = self['list'].getSelectionIndex() if self.rows else None
		return self.rows[idx][1] if idx is not None and 0 <= idx < len(self.rows) else None

	# #################################################################################################

	@staticmethod
	def matched_text(entry):
		return u' '.join(u'' + entry[KEY][start:end] for start, end in entry[SPANS]).strip()

	# #################################################################################################

	def list_active(self):
		return self.mode == MODE_T9 or self.in_list

	# #################################################################################################

	def selection_changed(self):
		active = self.list_active() and len(self.rows) > 0
		self['list'].set_rows(LIST_ROWS_DETAIL if active else LIST_ROWS_FULL)
		self['list'].selectionEnabled(1 if active else 0)
		entry = self.selected()

		if active and entry:
			self.set_text('status_left', self._("OK = open"))
		else:
			self.set_text('status_left', self._("Arrows choose letter, OK adds it") if self.mode == MODE_MATRIX else self._("Each letter = one press of number"))

		if self.list_active() and entry:
			self.wanted_id = entry[ID]

			if self.mode == MODE_T9:
				self.set_text('input_text', self.matched_text(entry).replace(u' ', u'_') + u' ')

		if self.mode == MODE_MATRIX or not entry:
			self.set_text('input_text', '')

		for name in ('poster', 'detail_title', 'detail_alt', 'detail_info', 'detail_plot'):
			self.set_visible(name, active)

		if active and entry and self.detail_shown != entry[ID]:
			self.detail_shown = entry[ID]
			self.set_text('detail_title', entry[TITLE] + (u' (%d)' % entry[YEAR] if entry[YEAR] else u''))
			self.set_text('detail_alt', entry[ALT])
			detail = self.detail_cache.get(entry[ID])
			if detail:
				self.show_detail(detail)
			else:
				self.set_text('detail_info', '')
				self.set_text('detail_plot', '')
				self.poster.set_image(None)
				self.detail_timer.start(400, True)

	# #################################################################################################

	def load_detail(self):
		entry = self.selected()
		if not entry or not self.alive or self.detail_id == entry[ID]:
			return

		self.detail_id = entry[ID]

		def load():
			try:
				detail = self.get_detail(entry)
			except Exception as e:
				log.error("Loading of detail for quick search failed: %s" % str(e))
				detail = None
			reactor.callFromThread(self.detail_loaded, entry[ID], detail)

		t = threading.Thread(target=load)
		t.daemon = True
		t.start()

	# #################################################################################################

	def detail_loaded(self, entry_id, detail):
		if self.detail_id == entry_id:
			self.detail_id = None

		if not self.alive or not detail:
			return

		if len(self.detail_cache) > 50:
			self.detail_cache.clear()

		self.detail_cache[entry_id] = detail
		if self.detail_shown == entry_id:
			self.show_detail(detail)

	# #################################################################################################

	def show_detail(self, detail):
		self.set_text('detail_info', detail['info'])
		self.set_text('detail_plot', detail['plot'])
		self.poster.set_image(toString(detail['img']) if detail['img'] else None)

	# #################################################################################################
	# keys

	def input_changed(self):
		self.wanted_id = None
		self.request_titles()
		self.refresh_all()

	def add_char(self, char):
		self.prefix += u'' + char
		self.input_changed()

	def key_number(self, digit):
		if self.mode != MODE_T9:
			self.digits = to_t9(self.prefix)
			self.mode = MODE_T9
			self.in_list = False

		if self.digits or digit != '0':
			self.digits += u'' + digit

		self.input_changed()

	def key_delete(self):
		if self.mode == MODE_T9:
			self.digits = self.digits[:-1]
		else:
			self.in_list = False
			self.prefix = self.prefix[:-1]
		self.input_changed()

	def key_clear(self):
		self.digits = u''
		self.prefix = u''
		self.cell = 0
		self.in_list = False
		self.input_changed()

	def key_dubbed(self):
		self.dubbed_only = not self.dubbed_only
		self.refresh_all()

	def key_switch(self):
		if self.mode == MODE_T9:
			# use letters from currently selected title
			entry = self.selected()
			self.prefix = self.matched_text(entry) if entry else u''
			self.mode = MODE_MATRIX
		else:
			self.digits = to_t9(self.prefix)
			self.mode = MODE_T9

		self.in_list = False
		self.input_changed()

	def key_page(self, direction):
		if self.list_active() and self.rows:
			self.move_in_list(direction * LIST_ROWS_DETAIL, False)
		elif direction < 0:
			self.enter_list()

	def move_in_list(self, step, wrap=True):
		count = len(self.rows)
		idx = (self['list'].getSelectionIndex() or 0) + step
		idx = idx % count if wrap else max(0, min(count - 1, idx))
		if self.rows[idx][1] is None:
			# skip header, there is always title after it
			idx = (idx - 1) % count if step == -1 else idx + 1
		self['list'].moveToIndex(idx)
		self.selection_changed()

	def enter_list(self):
		if self.rows:
			prefix = self.shown_prefix()
			self.in_list = True
			if prefix != self.prefix:
				self.prefix = prefix
				self.request_titles()
				self.refresh_all()
			else:
				self.draw_left()
				self.selection_changed()

	def leave_list(self):
		self.in_list = False
		self.wanted_id = None
		self.draw_left()
		self.refresh_results()

	def key_move(self, dy, dx):
		if self.list_active():
			if dy and self.rows:
				self.move_in_list(dy)
			elif dx < 0:
				if self.mode == MODE_T9:
					self.key_delete()
				else:
					self.leave_list()
			return

		_what, row, col, span = MATRIX[self.cell]
		if dx > 0 and col + span >= GRID_COLS:
			return self.enter_list()

		row = (row + dy) % (MATRIX[-1][1] + 1)
		if dx:
			col = (col + span if dx > 0 else col - 1) % GRID_COLS

		for i, cell in enumerate(MATRIX):
			if cell[1] == row and cell[2] <= col < cell[2] + cell[3]:
				self.cell = i
				break

		self.draw_left()
		# don't slow down moving in matrix
		self.preview_timer.start(120, True)

	def key_ok(self):
		if self.list_active():
			entry = self.selected()
			if entry:
				self.wanted_id = entry[ID]
				self.close(entry)
			return

		what = MATRIX[self.cell][0]
		if what == CMD_DELETE:
			self.key_delete()
		elif what == CMD_LIST:
			self.enter_list()
		elif self.cell_enabled(what):
			self.add_char(u' ' if what == CMD_SPACE else what)

	def key_menu(self):
		catalogue = self.catalogue
		if catalogue.running or catalogue.loading or self.menu_opened:
			# progress of update is shown at the bottom of screen
			return

		def closed(what=None):
			self.menu_opened = False
			if what and self.alive:
				catalogue.update(what)
				self.draw_status()

		options = [
			(UPDATE_NEWS, self._("Download only news"), self._("Last added titles, takes a few seconds")),
			(UPDATE_FULL, self._("Download whole list again"), self._("All titles, can take a few minutes")),
		]

		info = catalogue.info
		lines = []
		if catalogue.complete():
			lines.append('%s: %s' % (self._("News downloaded"), format_time(catalogue.time())))
			lines.append('%s: %s, %s: %d' % (self._("Whole list downloaded"), format_time(info.get('full', 0)), self._("number of titles"), info.get('count', 0)))
		lines.append(self._("OK = start, EXIT = back"))

		self.menu_opened = True
		title = self._("Update of the list of movies") if self.movies else self._("Update of the list of tv shows")
		self.session.openWithCallback(closed, UpdateMenuScreen, title, options, '\n'.join(lines))
		# keep this screen visible under the menu
		self.show()

	def key_cancel(self):
		if self.in_list and self.mode == MODE_MATRIX:
			self.leave_list()
		else:
			self.close(None)

# #################################################################################################

@callFromThread
def open_quick_search(session, *args, **kwargs):
	'''
	Opens quick search and returns selected entry or None. Must be called from addon's thread.
	'''
	def closed(entry=None):
		if loading:
			loading.start()
		d.callback(entry)

	loading = LoadingScreen.get_running_instance()
	if loading:
		loading.stop()

	d = defer.Deferred()
	session.openWithCallback(closed, SosacQuickSearchScreen, *args, **kwargs)
	return d

# #################################################################################################
