# -*- coding: utf-8 -*-
#
# Local catalogue of all titles used by quick search. There is no Enigma2 dependency here.
#
# Server is able to search only for the whole words or from 3 letters and it doesn't know anything about searching by
# numbers on remote control, so names of all titles are downloaded once and stored in compressed file. After that only
# last added titles are downloaded once a day and the whole catalogue is refreshed once a month.

import gzip
import io
import json
import os
import re
import threading
import unicodedata
import weakref
import zlib
from array import array
from bisect import bisect_right
from time import time, sleep

try:
	unicode
	from string import maketrans
except NameError:
	unicode = str
	maketrans = str.maketrans

T9_KEYS = {
	'2': 'ABC', '3': 'DEF', '4': 'GHI', '5': 'JKL', '6': 'MNO', '7': 'PQRS', '8': 'TUV', '9': 'WXYZ', '0': ' '
}

_T9_FROM = ''.join(T9_KEYS[d] for d in sorted(T9_KEYS))
_T9_TABLE = maketrans(_T9_FROM, ''.join(d * len(T9_KEYS[d]) for d in sorted(T9_KEYS)))
_SPECIAL = { u'\u0141': u'L', u'\u0142': u'L', u'\u00d8': u'O', u'\u00f8': u'O', u'\u00c6': u'AE', u'\u00e6': u'AE', u'\u0110': u'D', u'\u0111': u'D' }

LETTERS = ['0-9'] + list('abcdefghijklmnopqrstuvwxyz')

# only names in these languages are kept in catalogue
LANGS = ('cs', 'cz', 'sk', 'en', 'us', 'uk', 'au', 'ca', 'nz')

# groups of found titles
GROUP_START, GROUP_WORD, GROUP_INSIDE = range(3)

# index of values in entry tuple
KEY, TITLE, YEAR, LANG, ID, ALT, SPANS = range(7)

UPDATE_NEWS = 'news'
UPDATE_FULL = 'full'

# ##################################################################################################################

class _FoldTable(dict):
	# converts character to upper case ASCII letters or digits, everything else is replaced by space
	def __missing__(self, code):
		try:
			c = unichr(code)
		except NameError:
			c = chr(code)

		c = _SPECIAL.get(c) or unicodedata.normalize('NFD', c.upper())
		c = u''.join(x for x in c if not unicodedata.combining(x))
		c = u''.join(x if u'A' <= x <= u'Z' or u'0' <= x <= u'9' else u' ' for x in c)
		self[code] = c
		return c

_FOLD = _FoldTable()

# ##################################################################################################################

def normalize(title):
	'''
	Converts title to upper case ASCII letters and digits separated with one space
	'''
	return str(u' '.join(title.translate(_FOLD).split()))

# ##################################################################################################################

def to_t9(key):
	return str(key).translate(_T9_TABLE)

# ##################################################################################################################

def title_spans(title, spans):
	'''
	Converts list of (start, end) positions in normalized title to positions in title
	'''
	pos = []
	space = False
	for i, c in enumerate(title):
		for x in _FOLD[ord(c)]:
			if x == u' ':
				space = True
			else:
				if space and pos:
					pos.append(i)
				space = False
				pos.append(i)

	result = []
	for start, end in sorted(spans):
		if start < end <= len(pos):
			start, end = pos[start], pos[end - 1] + 1
			if result and start <= result[-1][1]:
				result[-1] = (result[-1][0], max(end, result[-1][1]))
			else:
				result.append( (start, end) )

	return result

# ##################################################################################################################

def create_record(item_id, year, langs, adult, names):
	'''
	Creates one line of catalogue. Names is a dictionary with language as key and name or list of names as value.
	'''
	def clean(s):
		return u' '.join((u'' + s).split())

	result = [ u'%s' % item_id, u'%d' % (year or 0), u'1' if adult else u'0', u','.join(langs) ]
	for lang in [ l for l in LANGS if l in names ] or sorted(names):
		values = names[lang] if isinstance(names[lang], (list, tuple)) else [ names[lang] ]
		result.extend(u'%s=%s' % (lang, clean(v)) for v in values if v and clean(v))

	return u'\t'.join(result).encode('utf-8')

# ##################################################################################################################

class SearchResult(object):
	def __init__(self):
		# found titles as (item, name, spans), number of titles can be limited
		self.groups = ([], [], [])
		# number of all found titles in groups
		self.counts = (0, 0, 0)
		self.next_chars = {}
		self.total = 0

# ##################################################################################################################

class Titles(object):
	'''
	Immutable searchable list of titles. All data are kept in few big strings, because of boxes with small memory.
	'''
	def __init__(self, records, lang_list=(), accept=None, idle=None):
		'''
		records - iterable with lines created by create_record()
		lang_list - preferred languages
		accept(langs, adult) - returns False for titles that should be ignored
		idle - called regularly to not block other threads
		'''
		order = { l: i for i, l in enumerate(list(lang_list) + [ l for l in LANGS if l not in lang_list ]) }
		items = []

		for n, record in enumerate(records):
			if idle and n % 200 == 0:
				idle()

			fields = record.decode('utf-8').split(u'\t')
			langs = fields[3].split(u',') if fields[3] else []
			if accept and not accept(langs, fields[2] == u'1'):
				continue

			names = [ x.split(u'=', 1) for x in fields[4:] ]
			if len(names) > 1:
				names.sort(key=lambda x: order.get(x[0], 99))

			keys, titles = [], []
			for _lang, title in names:
				key = normalize(title)
				if key and key not in keys:
					keys.append(key)
					titles.append(title)

			if keys:
				items.append( ('\n ' + '\n '.join(keys), u'\t'.join([ fields[0], fields[1], fields[3] ] + titles).encode('utf-8'), 'cz' in langs or 'sk' in langs,) )

		if idle:
			idle()
		items.sort()

		self.cache = {}
		self.count = len(items)
		self.dubbed = bytearray(1 if x[2] else 0 for x in items)
		self.key_pos = array('I')
		self.data_pos = array('I', [0])
		kp = dp = 0
		for key, data, _dubbed in items:
			self.key_pos.append(kp)
			kp += len(key)
			dp += len(data)
			self.data_pos.append(dp)

		self.keys = ''.join(x[0] for x in items) + '\n'
		self.data = b''.join(x[1] for x in items)
		del items
		self.t9 = to_t9(self.keys)

	# ##################################################################################################################

	# searching of texts with so many occurrences is slow, so their results are prepared in advance
	FREQUENT = 4000
	# more occurrences of word are not combined with other words
	MAX_COMMON_WORD = 2500

	def prepare(self, limit, idle=None):
		'''
		Prepares results for frequent short texts. Only first titles from each group are kept, so they need only little memory.
		Processing is stopped when idle() returns True.
		'''
		for t9, chars in ((False, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'), (True, '0123456789')):
			data, space = (self.t9, '0') if t9 else (self.keys, ' ')
			for a in chars:
				if idle and idle():
					return False

				if data.count('\n' + space + a) > self.FREQUENT:
					self.search(a, t9, False, limit)

				if data.count(space + a) <= self.FREQUENT:
					continue

				for b in chars + ('' if t9 else ' '):
					if idle and idle():
						return False
					if data.count(space + a + b) > self.FREQUENT:
						self.search(a + b, t9, False, limit)

		return True

	# ##################################################################################################################

	def search(self, text, t9=False, dubbed_only=False, limit=None):
		'''
		text - normalized text (space at the end is allowed) or numbers on remote control
		limit - maximal number of titles returned in one group

		One character is searched only on the beginning of title, two characters on the beginning of any word.
		Digits are searched only on the beginning of words, because there would be too many titles otherwise.
		'''
		text = str(text)
		if not text:
			return SearchResult()

		cache_key = (text, t9, dubbed_only)
		found = self.cache.get(cache_key) if limit else None
		if found is None:
			groups, next_chars, hits = self._find(text, t9, dubbed_only)
			found = [ [ g[0][:limit] for g in groups ], [ len(g[0]) for g in groups ], next_chars, [ g[1][:limit] for g in groups ] ]
			if limit and hits > self.FREQUENT:
				found[0] = [ array('I', g) for g in found[0] ]
				if not any(any(spans) for spans in found[3]):
					self.cache[cache_key] = found[:3] + [ None ]

		result = SearchResult()
		result.groups = tuple([ self._found_item(start, spans[i] if spans else None, len(text)) for i, start in enumerate(starts) ]
			for starts, spans in zip(found[0], found[3] or (None, None, None)))
		result.counts = tuple(found[1])
		result.next_chars = found[2]
		result.total = sum(found[1])
		return result

	# ##################################################################################################################

	def _found_item(self, start, spans, size):
		name = self.keys.rfind('\n', 0, start) + 2
		return (bisect_right(self.key_pos, name) - 1, name, spans or [(start - name, start - name + size)],)

	# ##################################################################################################################

	def _find(self, text, t9, dubbed_only):
		'''
		Returns (groups, next_chars, number of occurrences). Group is a tuple with lists of positions and spans.
		'''
		keys = self.keys
		data = self.t9 if t9 else keys
		space = '0' if t9 else ' '
		size = len(text)
		key_pos = self.key_pos
		dubbed = self.dubbed if dubbed_only else None

		if size == 1:
			pattern, shift = '\n' + space + text, 2
		elif size == 2 or t9:
			pattern, shift = space + text, 1
		else:
			pattern, shift = text, 0

		# This loop is processed many thousand times for short texts, so it must be as simple as possible.
		# Occurrences are sorted by position, so all of them for one title are next to each other.
		items, scores, starts = [], [], []
		next_chars, next_items = {}, {}
		last_item, item_end, hits = -1, 0, 0
		all_pos = self.key_pos
		count = len(all_pos)

		for m in re.finditer(pattern, data):
			start = m.start() + shift
			hits += 1
			if keys[start - 1] == ' ':
				score = 0 if keys[start - 2] == '\n' else 2
			elif shift:
				continue
			else:
				score = 4

			end = start + size
			if start >= item_end:
				item = bisect_right(all_pos, start) - 1
				item_end = all_pos[item + 1] if item + 1 < count else len(keys)

			if dubbed and not dubbed[item]:
				continue

			c = keys[end]
			if c != '\n':
				score += 1
			if not t9 and next_items.get(c) != item:
				next_items[c] = item
				next_chars[c] = next_chars.get(c, 0) + 1

			if item != last_item:
				last_item = item
				items.append(item)
				scores.append(score)
				starts.append(start)
			elif score < scores[-1]:
				scores[-1] = score
				starts[-1] = start

		spans = {}
		words = text.split(space)
		if len(words) > 1 and all(len(w) > 1 for w in words[:-1]):
			index = { item: i for i, item in enumerate(items) }
			more_chars = {}
			for item, group, start, end, word_spans in self._find_words([ w for w in words if w ], data, space, words[-1] != ''):
				if dubbed and not dubbed[item]:
					continue

				more_chars.setdefault(keys[end], set()).add(item)
				i = index.get(item)
				if i is None:
					index[item] = len(items)
					spans[len(items)] = word_spans
					items.append(item)
					scores.append(group * 2 + 1)
					starts.append(start)
				elif group * 2 + 1 < scores[i]:
					scores[i] = group * 2 + 1
					starts[i] = start
					spans[i] = word_spans

			if not t9:
				for c, ids in more_chars.items():
					next_chars[c] = max(next_chars.get(c, 0), len(ids))

		next_chars.pop('\n', None)
		groups = []
		for group in range(3):
			# exact match is always first, then keep order of titles
			order = []
			for score in (group * 2, group * 2 + 1):
				part = [ i for i, x in enumerate(scores) if x == score ]
				if spans:
					part.sort(key=lambda i: items[i])
				order.extend(part)
			groups.append( ([ starts[i] for i in order ], [ spans.get(i) for i in order ] if spans else [],) )

		if not spans:
			groups = [ (g[0], [None] * len(g[0])) for g in groups ]
		return groups, next_chars, hits

	# ##################################################################################################################

	def _find_words(self, words, data, space, open_end):
		'''
		Finds names that contain beginnings of all words in any order. Returns list of (item, group, start, end, spans).
		'''
		keys = self.keys
		result = []

		def find_word(word, start, end):
			pos = data.find(space + word, start - 1, end)
			while pos >= 0 and keys[pos] != ' ':
				pos = data.find(space + word, pos + 1, end)
			return pos + 1

		count, rarest = min((data.count(space + w), w) for w in words)
		if count > self.MAX_COMMON_WORD:
			# too common words, wait for more letters
			return result

		pos = data.find(space + rarest)
		while pos >= 0:
			end = keys.find('\n', pos)
			if keys[pos] == ' ':
				name = keys.rfind('\n', 0, pos + 1) + 2
				found = [ find_word(w, name, end) for w in words ]
				if all(found):
					spans = [ (p - name, p - name + len(w)) for p, w in zip(found, words) ]
					last = found[-1] + len(words[-1]) if open_end else end
					result.append( (bisect_right(self.key_pos, name) - 1, GROUP_START if found[0] == name else GROUP_WORD, name, last, spans,) )
				# continue with next name
				pos = end

			pos = data.find(space + rarest, pos + 1)

		return result

	# ##################################################################################################################

	def dump(self, checksum):
		'''
		Creates data that can be loaded much faster than the list of records
		'''
		cache = [ [ list(k), [ list(g) for g in v[0] ], v[1], v[2] ] for k, v in list(self.cache.items()) ]
		parts = [ self.keys.encode('ascii'), self.data, self._to_bytes(self.key_pos), self._to_bytes(self.data_pos), bytes(self.dubbed) ]
		header = json.dumps({ 'checksum': checksum, 'sizes': [ len(p) for p in parts ], 'cache': cache }).encode('ascii')
		return b'\n'.join([ header, b''.join(parts) ])

	@staticmethod
	def _to_bytes(a):
		return a.tobytes() if hasattr(a, 'tobytes') else a.tostring()

	@classmethod
	def restore(cls, data, checksum):
		'''
		Returns None when data were created with other checksum
		'''
		pos = data.index(b'\n')
		header = json.loads(data[:pos].decode('ascii'))
		if header['checksum'] != checksum:
			return None

		parts = []
		pos += 1
		for size in header['sizes']:
			parts.append(data[pos:pos + size])
			pos += size

		self = cls.__new__(cls)
		self.keys = str(parts[0].decode('ascii'))
		self.data = parts[1]
		self.key_pos = array('I')
		self.data_pos = array('I')
		for a, part in ((self.key_pos, parts[2]), (self.data_pos, parts[3])):
			if hasattr(a, 'frombytes'):
				a.frombytes(part)
			else:
				a.fromstring(part)
		self.dubbed = bytearray(parts[4])
		self.count = len(self.key_pos)
		self.t9 = to_t9(self.keys)
		self.cache = {}
		for key, groups, counts, next_chars in header['cache']:
			self.cache[(str(key[0]), key[1], key[2])] = [ [ array('I', g) for g in groups ], counts, { str(k): v for k, v in next_chars.items() }, None ]
		return self

	# ##################################################################################################################

	def get_entry(self, found):
		'''
		Creates entry tuple from the item of SearchResult.groups
		'''
		item, name, spans = found
		fields = self.data[self.data_pos[item]:self.data_pos[item + 1]].decode('utf-8').split(u'\t')
		rank = self.keys.count('\n', self.key_pos[item], name) - 1
		return (self.keys[name:self.keys.find('\n', name)], fields[3], int(fields[1]), fields[2], fields[0], fields[3 + rank] if rank else u'', spans,)

# ##################################################################################################################

class Catalogue(object):
	'''
	Holds titles for one category and takes care about their loading, storing and updating
	'''
	PAGE_SIZE = 500
	MAX_NEWS_PAGES = 6
	# maximal number of titles shown in one group
	MAX_RESULTS = 100
	# change it when format of prepared data or normalize() is changed
	VERSION = 1
	NEWS_INTERVAL = 24 * 3600
	FULL_INTERVAL = 30 * 24 * 3600

	# catalogue can be still updated on background after addon was closed, so don't start it twice
	instances = weakref.WeakValueDictionary()

	def __init__(self, directory, category, fetch_page, search_page, news_streams, log=None):
		'''
		fetch_page(stream, letter, page, page_size) - returns (raw_count, [record, ...]). Called from background thread.
		search_page(text, page_size) - the same, but for searching on server
		news_streams - names of lists with last added titles. The first one must be sorted from the newest one.
		'''
		self.file_name = os.path.join(directory, 'titles_%s' % category)
		self.fetch_page = fetch_page
		self.search_page = search_page
		self.news_streams = news_streams
		self.log = log or (lambda msg: None)
		self.lock = threading.Lock()
		self.on_update = None
		self.lang_list = ()
		self.accept = None
		self.checksum = None
		self.titles = None
		self.records = None
		self.unprepared = None
		self.info = {}
		self.running = None
		self.progress = 0
		self.loading = False
		self.partial = False
		self.failed = False
		self.remote = None
		self.remote_text = None

	# ##################################################################################################################

	@classmethod
	def get(cls, directory, category, *args, **kwargs):
		key = (directory, category)
		catalogue = cls.instances.get(key)
		if catalogue is None:
			catalogue = cls(directory, category, *args, **kwargs)
			cls.instances[key] = catalogue
		return catalogue

	# ##################################################################################################################

	def set_filter(self, checksum, lang_list, accept):
		if self.checksum != checksum:
			self.checksum = checksum
			self.lang_list = lang_list
			self.accept = accept
			with self.lock:
				self.remote = self.remote_text = None
				if not self.partial:
					# will be loaded again with new settings
					self.titles = None

	# ##################################################################################################################

	def _notify(self):
		cbk = self.on_update
		if cbk is not None:
			cbk()

	# ##################################################################################################################

	def _start(self, target, *args):
		t = threading.Thread(target=target, args=args)
		t.daemon = True
		t.start()

	# ##################################################################################################################

	def open(self):
		'''
		Loads stored titles and updates them when they are too old. Everything is done on background.
		'''
		with self.lock:
			if self.running or self.loading:
				return
			self.loading = True

		self._start(self._open)

	def _open(self):
		update = None
		try:
			if self.titles is None or self.partial:
				self._load()

			now = time()
			# time can be wrong after start of box without internet connection
			full_age = now - self.info.get('full', 0)
			news_age = now - max(self.info.get('news', 0), self.info.get('full', 0))
			if self.titles is None or self.partial or full_age > self.FULL_INTERVAL or full_age < -3600:
				update = UPDATE_FULL
			elif news_age > self.NEWS_INTERVAL:
				update = UPDATE_NEWS
		except Exception as e:
			self.log("Loading of stored titles failed: %s" % str(e))
			update = UPDATE_FULL
		finally:
			self.loading = False

		if update:
			self.update(update)
		else:
			self._notify()

		self._prepare_index()

	# ##################################################################################################################

	def update(self, what):
		'''
		Starts update on background. Returns False if it's already running.
		'''
		with self.lock:
			if self.running or self.loading:
				return False
			self.running = what
			self.progress = 0
			self.failed = False

		self._start(self._update, what)
		self._notify()
		return True

	def _update(self, what):
		start = time()
		try:
			if what == UPDATE_NEWS:
				what = self._update_news()
				self.running = what or UPDATE_NEWS

			if what == UPDATE_FULL:
				self._update_full()

			self.log("Titles updated in %d seconds" % (time() - start))
		except Exception as e:
			self.log("Update of titles failed: %s" % str(e))
			self.failed = True

		try:
			if self.titles is None:
				# settings were changed during update
				self._load()
		except Exception as e:
			self.log("Loading of stored titles failed: %s" % str(e))

		self.running = None
		self._notify()
		self._prepare_index()

	# ##################################################################################################################

	def _fetch(self, *args):
		try:
			return self.fetch_page(*args)
		except Exception as e:
			self.log("Loading of titles %s failed, trying again: %s" % (str(args), str(e)))
			sleep(3)
			return self.fetch_page(*args)

	# ##################################################################################################################

	@staticmethod
	def _id(record):
		return record[:record.index(b'\t')]

	# ##################################################################################################################

	def _build(self, records):
		return Titles(records, self.lang_list, self.accept, lambda: sleep(0.002))

	# ##################################################################################################################

	def _index_checksum(self, info):
		return [ self.VERSION, u'%s' % self.checksum, info.get('changed', 0) ]

	def _build_index(self, records, info):
		self.titles = self._build(records.values())
		self.partial = False
		self.unprepared = (self.titles, self._index_checksum(info),)
		self._notify()

	def _prepare_index(self):
		'''
		Prepares slow searches and stores searchable titles, because their creating takes a long time on slow boxes.
		Titles are already used at this time, so user doesn't need to know about it.
		'''
		if not self.unprepared:
			return

		titles, checksum = self.unprepared
		self.unprepared = None

		def idle():
			sleep(0.002)
			return self.titles is not titles

		tmp = self.file_name + '.idx.tmp'
		try:
			if not titles.prepare(self.MAX_RESULTS, idle):
				return

			with open(tmp, 'wb') as f:
				# the same thing as zlib.compress(), but other threads can run between parts
				z = zlib.compressobj(6)
				data = titles.dump(checksum)
				for pos in range(0, len(data), 65536):
					f.write(z.compress(data[pos:pos + 65536]))
				f.write(z.flush())
			self._replace(tmp, self.file_name + '.idx')
		except Exception as e:
			self.log("Storing of prepared titles failed: %s" % str(e))
			self._remove(tmp)

	def _load_index(self):
		try:
			with open(self.file_name + '.idx', 'rb') as f:
				return Titles.restore(zlib.decompress(f.read()), self._index_checksum(self.info))
		except Exception:
			# not created yet or damaged
			return None

	# ##################################################################################################################

	@staticmethod
	def _remove(name):
		try:
			os.remove(name)
		except OSError:
			pass

	# ##################################################################################################################

	def _update_full(self):
		old_count = self.info.get('count', 0)
		# the first download - make already downloaded titles available
		first = self.titles is None or self.partial
		records = {}

		for i, letter in enumerate(LETTERS):
			page = 1
			while True:
				count, items = self._fetch('a-z', letter, page, self.PAGE_SIZE)
				for record in items:
					records[self._id(record)] = record

				self.progress = max(self.progress, min(99, len(records) * 100 // old_count if old_count else (i * 100 // len(LETTERS))))
				self._notify()

				# server sometimes doesn't return full page size
				if count < self.PAGE_SIZE * 8 // 10:
					break
				page += 1

			if first and i in (3, 9, 16):
				self.titles = self._build(records.values())
				self.partial = True
				self._notify()

		if len(records) < max(1, old_count // 2):
			raise Exception("Server returned only %d titles" % len(records))

		now = int(time())
		self._store(records, { 'full': now, 'news': now, 'changed': now, 'count': len(records) })

	# ##################################################################################################################

	def _update_news(self):
		'''
		Returns UPDATE_FULL when there are so many new titles, that all must be downloaded
		'''
		records = self._read()
		if not records:
			return UPDATE_FULL

		changed = False
		for i, stream in enumerate(self.news_streams):
			for page in range(1, self.MAX_NEWS_PAGES + 1):
				_count, items = self._fetch(stream, None, page, self.PAGE_SIZE)
				known = not items
				for record in items:
					old = records.get(self._id(record))
					known = known or old is not None
					if old != record:
						records[self._id(record)] = record
						changed = True

				self.progress = (i + 1) * 90 // len(self.news_streams)
				self._notify()

				# other lists are not sorted by time of adding, so one page must be enough
				if known or i > 0:
					break
			else:
				return UPDATE_FULL

		info = dict(self.info)
		info.update({ 'news': int(time()), 'count': len(records) })
		if changed:
			info['changed'] = info['news']
			self._store(records, info)
		else:
			self._store_info(info)

	# ##################################################################################################################

	def _store(self, records, info):
		self.remote = self.remote_text = None
		self.records = None

		try:
			tmp = self.file_name + '.tmp'
			with open(tmp, 'wb') as f:
				with gzip.GzipFile(filename='', mode='wb', compresslevel=6, fileobj=f) as z:
					buf = []
					for record in records.values():
						buf.append(record)
						if len(buf) == 500:
							z.write(b'\n'.join(buf) + b'\n')
							buf = []
							sleep(0.002)
					z.write(b'\n'.join(buf))
			self._replace(tmp, self.file_name + '.gz')
			self._write_info(info)
			self.info = info
		except (IOError, OSError) as e:
			# for example no free space - use titles from memory
			self.log("Storing of titles failed: %s" % str(e))
			self.records = records
			self.info = info
			self._remove(tmp)

		self._build_index(records, info)

	# ##################################################################################################################

	def _write_info(self, info):
		tmp = self.file_name + '.json.tmp'
		with open(tmp, 'w') as f:
			json.dump(info, f)
		self._replace(tmp, self.file_name + '.json')

	# ##################################################################################################################

	def _store_info(self, info):
		self.info = info
		try:
			self._write_info(info)
		except (IOError, OSError) as e:
			self.log("Storing of info about titles failed: %s" % str(e))

	# ##################################################################################################################

	@staticmethod
	def _replace(src, dst):
		try:
			os.rename(src, dst)
		except OSError:
			# system without support for overwriting
			os.remove(dst)
			os.rename(src, dst)

	# ##################################################################################################################

	def _read(self):
		if self.records is not None:
			return dict(self.records)

		if not os.path.isfile(self.file_name + '.gz'):
			return {}

		try:
			with gzip.open(self.file_name + '.gz', 'rb') as f:
				lines = f.read().split(b'\n')

			return { self._id(line): line for line in lines if line }
		except Exception as e:
			# damaged file - everything will be downloaded again
			self.log("Reading of stored titles failed: %s" % str(e))
			return {}

	# ##################################################################################################################

	def _load(self):
		if self.records is None:
			if not os.path.isfile(self.file_name + '.json'):
				return

			with io.open(self.file_name + '.json', encoding='utf-8') as f:
				self.info = json.load(f)

			titles = self._load_index()
			if titles is not None:
				self.titles = titles
				self.partial = False
				self._notify()
				return

		records = self._read()
		if records:
			self._build_index(records, self.info)

	# ##################################################################################################################

	def search_remote(self, text):
		'''
		Searches directly on server until the first download is finished
		'''
		text = text.strip()
		if len(text) < 3 or text == self.remote_text:
			return

		self.remote_text = text
		self._start(self._search_remote, text)

	def _search_remote(self, text):
		try:
			_count, items = self.search_page(text, self.PAGE_SIZE)
			titles = self._build(items)
		except Exception as e:
			self.log("Searching on server failed: %s" % str(e))
			return

		if self.remote_text == text:
			self.remote = (text, titles)
			self._notify()

	# ##################################################################################################################

	def complete(self):
		return self.titles is not None and not self.partial

	# ##################################################################################################################

	def get_titles(self, text, t9=False):
		'''
		Returns the best available titles for searching of text
		'''
		if not t9 and not self.complete() and self.remote and text.startswith(self.remote[0]):
			return self.remote[1]

		return self.titles

	# ##################################################################################################################

	def time(self):
		return max(self.info.get('news', 0), self.info.get('full', 0)) if self.complete() else 0

# ##################################################################################################################
