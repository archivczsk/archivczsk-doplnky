# -*- coding: utf-8 -*-
#
# Processing of event that is currently broadcasted on tuned TV channel. Only get_current_event() depends on Enigma2.

import re
from time import time

from .titleindex import normalize

# if event is longer than movie by more than this value, then there are probably commercials in it
MAX_GAP_WITHOUT_ADS = 6 * 60

_ROMAN = { 'I': 1, 'V': 5, 'X': 10, 'L': 50 }

# ##################################################################################################################

def get_current_event(session):
	'''
	Returns dictionary with currently broadcasted event or None. It must be called from the main thread.
	'''
	from enigma import eEPGCache
	from ServiceReference import ServiceReference

	ref = session.nav.getCurrentlyPlayingServiceReference()
	if not ref:
		return None

	channel = ServiceReference(ref).getServiceName().replace('\xc2\x86', '').replace('\xc2\x87', '')
	events = eEPGCache.getInstance().lookupEvent(['BDTSE', (ref.toString(), 0, -1)])
	if not events or not events[0][0] or not events[0][2]:
		return None

	begin, duration, title, short_desc, ext_desc = events[0][:5]

	def to_unicode(s):
		return s.decode('utf-8', 'ignore') if isinstance(s, bytes) else (s or u'')

	return {
		'channel': to_unicode(channel).strip(),
		'title': to_unicode(title).strip(),
		'desc': to_unicode(short_desc) + u'\n' + to_unicode(ext_desc),
		'begin': int(begin),
		'duration': int(duration or 0)
	}

# ##################################################################################################################

def roman_to_int(s):
	result = 0
	for i, c in enumerate(s):
		n = _ROMAN[c]
		result += -n if i + 1 < len(s) and _ROMAN[s[i + 1]] > n else n
	return result

# ##################################################################################################################

def parse_title(title, desc=u''):
	'''
	Returns list of (name, season, episode) that can be used to search for event. The most probable is the first one.
	'''
	title = u' '.join(title.split())
	episode = season = None

	m = re.match(r'^(.+?)\s*\((\d+)(?:\s*[/-]\s*\d+)?\)$', title)
	if m:
		title, episode = m.group(1), int(m.group(2))

	m = re.search(r'\bS(\d{1,2})\s?E(\d{1,3})\b', desc)
	if m:
		season, episode = int(m.group(1)), int(m.group(2))

	result = []

	def add(name, season):
		if normalize(name) and normalize(name) not in [ normalize(r[0]) for r in result ]:
			result.append( (name, season, episode,) )

	def add_name(name):
		m = re.match(r'^(.+?)\s+([IVXL]+|\d{1,2})$', name)
		if m and episode is not None:
			n = m.group(2)
			add(m.group(1), int(n) if n.isdigit() else roman_to_int(n))
			add(name, season)
		else:
			add(name, season)
			if m and not m.group(2).isdigit():
				add(m.group(1), roman_to_int(m.group(2)))

	add_name(title)
	if u', ' in title:
		# some channels are adding also original name
		add_name(title.split(u', ', 1)[0])
		add_name(title.rsplit(u', ', 1)[0])

	return result[:4]

# ##################################################################################################################

def get_names(item):
	result = []
	for names in (item.get('title') or {}).values():
		result.extend(names if isinstance(names, (list, tuple)) else [ names ])
	return [ normalize(n) for n in result if n ]

# ##################################################################################################################

def select_items(items, name, event):
	'''
	Returns only items with exactly the same name. If there are more of them, then year from description is used.
	'''
	name = normalize(name)
	result = [ item for item in items if name in get_names(item) ]

	if len(result) > 1:
		years = [ int(y) for y in re.findall(r'\b(19[2-9]\d|20\d\d)\b', event['desc']) ]
		same_year = [ item for item in result if item['year'] and any(abs(item['year'] - y) <= 1 for y in years) ]
		result = same_year or result

	return result

# ##################################################################################################################

def duration_matches(item, event):
	'''
	Returns False when movie is too long or too short to be this event
	'''
	if not item.get('duration') or not event['duration']:
		return True

	return item['duration'] - 15 * 60 <= event['duration'] <= item['duration'] * 2

# ##################################################################################################################

def has_ads(event, duration):
	return bool(duration and event['duration'] - duration > MAX_GAP_WITHOUT_ADS)

# ##################################################################################################################

def estimate_position(event, duration, now=None):
	'''
	Returns estimated position in movie in seconds or None if it doesn't make sense to use it.
	It's not known when commercials were broadcasted, so they are spread evenly over the whole event.
	'''
	elapsed = (time() if now is None else now) - event['begin']
	if elapsed < 0 or (event['duration'] and elapsed > event['duration']):
		return None

	if has_ads(event, duration):
		position = elapsed * duration / float(event['duration']) - 90
	else:
		position = elapsed - 60

	if position < 60 or (duration and position > duration - 60):
		return None

	return int(position)

# ##################################################################################################################

def channel_key(name):
	'''
	Returns set of simplified names of channel, that can be used to compare names from EPG and server
	'''
	result = set()
	for part in name.split(u'/'):
		words = normalize(part).split()
		if words[:1] == ['CT'] and len(words) > 1 and words[1] in ('1', '2', 'D', 'ART'):
			# ignore names of regional versions
			words = words[:2]
		words = [ w for w in words if w not in ('HD', 'UHD', 'CZ', 'TV', 'CHANNEL', 'GLOBAL', 'VIASAT') ]
		if words:
			result.add(''.join(words))
	return result

# ##################################################################################################################

def find_in_guide(get_page, event):
	'''
	Finds item in TV guide on server by name of channel and time of start.
	get_page(page) - returns items from TV guide sorted by time
	'''
	hour = (event['begin'] % 86400) / 3600.0
	page, visited = 1 + int(hour / 5), set()
	channel = channel_key(event['channel'])

	while page > 0 and page not in visited and len(visited) < 8:
		visited.add(page)
		items = get_page(page)
		if not items:
			page -= 1
			continue

		for item in items:
			diff = abs(item['channel']['start'] - event['begin'])
			if item['type'] == 'movie' and diff <= 5 * 60 and item['duration'] and duration_matches(item, event) and channel & channel_key(item['channel']['name']):
				return item

		if items[0]['channel']['start'] > event['begin']:
			page -= 1
		elif items[-1]['channel']['start'] <= event['begin'] + 600:
			page += 1
		else:
			break

	return None

# ##################################################################################################################
