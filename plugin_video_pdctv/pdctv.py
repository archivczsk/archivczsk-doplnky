# -*- coding: utf-8 -*-
#
# PDC.tv API client: account session (AWS Cognito), catalog search, live streams, schedule and playback tokens.
# Only stdlib + the requests session provided by ArchivCZSK - no UI code here, so it can be tested offline.
#
import calendar
import json
import re
import time
import unicodedata

from .cognito_srp import CognitoError, CognitoSrpClient, hash_email, is_token_valid, to_bytes, to_native, to_text

try:
	from urllib.parse import quote as _quote, urlparse, parse_qs
	from html import unescape as _html_unescape
except ImportError:
	from urllib import quote as _quote
	from urlparse import urlparse, parse_qs
	from HTMLParser import HTMLParser
	_html_unescape = HTMLParser().unescape


def quote(value, safe='/'):
	# Py2 quote() fails on non-ASCII unicode - always quote UTF-8 bytes
	return to_text(_quote(to_bytes(value), safe=safe))

STREAMLINE_BASE = 'https://streamline.web.gc.pdcservices.co.uk/v2'
VIDEOS_CMS_BASE = 'https://videos.cms.web.gc.pdcservices.co.uk/v2'
PARTICIPANTS_BASE = 'https://participants.darts.web.gc.pdcservices.co.uk/v2'
IMAGES_BASE = 'https://images.gc.pdcservices.co.uk'
MUX_STREAM_BASE = 'https://stream.mux.com'
MUX_IMAGE_BASE = 'https://image.mux.com'

# Honest identification as an unofficial client (no browser impersonation)
USER_AGENT = 'ArchivCZSK-PDCtv-addon/%s (unofficial)'

SORT_ORDER = ['newest', 'oldest', 'longest', 'shortest', 'title_asc', 'title_desc']
SORT_OPTIONS = {
	'newest': 'publicationData.startAt:desc',
	'oldest': 'publicationData.startAt:asc',
	'longest': 'assetData.duration:desc',
	'shortest': 'assetData.duration:asc',
	'title_asc': 'title.keyword:asc',
	'title_desc': 'title.keyword:desc',
}
ACCESS_FILTER_ORDER = ['account', 'all', 'free', 'freemium', 'pdctv']

PLAYBACK_ERROR_CODES = {
	'ERR_3684853_1': 'login_required',
	'ERR_3684853_3': 'subscription_required',
	'ERR_56882466_2': 'geoblocked',
	'ERR_54648_1': 'concurrent_limit',
	'ERR_56882466_1': 'account_blocked',
	'ERR_3684853_2': 'unavailable',
}

ENTITLEMENTS_TTL = 3600

_SEARCH_WORD_RE = re.compile(r"[\w']+", re.UNICODE)
_TAG_PREFIXES = ('tag_searchTags_', 'tag_players_', 'tag_tournament_type_')
_ISO_RE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$')
_HTML_TAG_RE = re.compile(r'<[^>]+>')
_WHITESPACE_RE = re.compile(r'[ \t\r\f\v]+')

# ##################################################################################################################

class PdcTvApiError(Exception):
	''' HTTP / JSON:API communication error '''

	def __init__(self, message, status=None):
		message = to_native(message)
		Exception.__init__(self, message)
		self.message = message
		self.status = status


class PdcTvPlaybackError(Exception):
	''' Playback refused by /v2/session/check - reason is one of PLAYBACK_ERROR_CODES values (or 'unavailable') '''

	def __init__(self, message, code=None, status=None):
		message = to_native(message)
		Exception.__init__(self, message)
		self.message = message
		self.code = to_native(code) if code else None
		self.status = status
		self.reason = PLAYBACK_ERROR_CODES.get(code, 'unavailable')

# ##################################################################################################################

def native_texts(data):
	''' Converts all texts of normalized API data to native str, see to_native() '''
	if isinstance(data, dict):
		return dict((k, native_texts(v)) for k, v in data.items())
	if isinstance(data, list):
		return [native_texts(v) for v in data]
	return to_native(data) if isinstance(data, type(u'')) else data


def parse_iso_utc_ts(iso_str):
	''' ISO-8601 string -> UTC epoch seconds (int) or None '''
	if not iso_str:
		return None
	m = _ISO_RE.match(to_text(iso_str).strip())
	if not m:
		return None

	ts = calendar.timegm((int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4) or 0), int(m.group(5) or 0), int(m.group(6) or 0), 0, 0, 0))
	tz = m.group(7) or 'Z'
	if tz != 'Z':
		tz_clean = tz[1:].replace(':', '')
		offset = int(tz_clean[:2]) * 3600 + int(tz_clean[2:]) * 60
		ts -= offset if tz[0] == '+' else -offset
	return int(ts)


def format_local_datetime(ts):
	if ts is None:
		return ''
	lt = time.localtime(ts)
	return '%02d.%02d.%04d %02d:%02d' % (lt.tm_mday, lt.tm_mon, lt.tm_year, lt.tm_hour, lt.tm_min)


def format_local_time(ts):
	if ts is None:
		return ''
	lt = time.localtime(ts)
	return '%02d:%02d' % (lt.tm_hour, lt.tm_min)


def strip_html(text):
	if not text:
		return ''
	cleaned = _html_unescape(_HTML_TAG_RE.sub(' ', to_text(text)))
	lines = [_WHITESPACE_RE.sub(' ', line).strip() for line in cleaned.splitlines()]
	return '\n'.join(line for line in lines if line)


def escape_lucene_phrase(term):
	''' Sanitizes user phrase for a double-quoted Lucene clause '''
	cleaned = to_text(term).strip().replace('\\', ' ').replace('"', ' ')
	return re.sub(r'\s+', ' ', cleaned).strip()


def build_search_clause(search_term):
	''' Lucene clause for user search: exact phrase or all words (or their parts) in any order. Empty if there is nothing to search '''
	phrase = escape_lucene_phrase(search_term)
	# the same split as search index does, so punctuation never gets to the query
	words = [w for w in (x.strip(u"'") for x in _SEARCH_WORD_RE.findall(phrase.replace(u'\u2019', u"'"))) if w]
	if not words:
		return ''

	word_clauses = []
	for word in words:
		# titles are mostly written without diacritics and search index does not fold it
		folded = u''.join(c for c in unicodedata.normalize('NFKD', word) if not unicodedata.combining(c))
		variants = []
		for w in ([word] if folded == word else [word, folded]):
			# ? matches both types of apostrophe, one or two letters inside of words would match nearly everything
			pattern = (u'*%s*' if len(w) > 2 else u'%s*') % w.replace(u"'", u'?')
			variants.append(u'title:%s' % pattern)
			for field, prefix in ((u'tagData.players', u'tag_players_'), (u'tagData.searchTags', u'tag_searchtags_')):
				# part of internal tag prefix or numeric player id would match unrelated videos
				if w.lower() not in prefix and not (w.isdigit() and field == u'tagData.players'):
					variants.append(u'%s:%s' % (field, pattern))
		word_clauses.append(u'(%s)' % u' OR '.join(variants))

	exact = u' OR '.join(u'%s:"%s"' % (field, phrase) for field in (u'title', u'tagData.players', u'tagData.searchTags'))
	return u'(%s OR (%s))' % (exact, u' AND '.join(word_clauses))


def build_image_url(image_key, size='600x400'):
	if not image_key:
		return ''
	key = to_text(image_key).lstrip('/')
	if key.startswith('http://') or key.startswith('https://'):
		return key
	return '%s/fit-in/%s/%s' % (IMAGES_BASE, size, key)


def build_search_query(category=None, year=None, year_max=None, player_id=None, min_duration=None, search_term=None, access_filter='all', account_tier='guest'):
	''' Builds Lucene query for Streamline /v2/search '''
	clauses = []
	if category:
		clauses.append('(tagData.categories:"%s")' % escape_lucene_phrase(category))
	if year is not None:
		clauses.append('publicationData.startAt:[%04d-01-01 TO %04d-12-31]' % (int(year), int(year)))
	elif year_max is not None:
		clauses.append('publicationData.startAt:[* TO %04d-12-31]' % int(year_max))
	if player_id:
		pid = to_text(player_id).strip()
		if not pid.startswith('tag_players_'):
			pid = 'tag_players_%s' % pid
		clauses.append('(tagData.players:"%s")' % escape_lucene_phrase(pid))
	if min_duration is not None:
		clauses.append('assetData.duration:>=%d' % int(min_duration))
	if search_term:
		search_clause = build_search_clause(search_term)
		if search_clause:
			clauses.append(search_clause)

	af = to_text(access_filter).strip().lower()
	if af == 'free':
		clauses.append('(accessData.entitlements:"free")')
	elif af == 'freemium':
		clauses.append('(accessData.entitlements:"freemium")')
	elif af == 'pdctv':
		clauses.append('(accessData.entitlements:"pdctv")')
	elif af == 'account':
		# only what the current account can play: guest -> Free, unpaid -> Free + Freemium, paid -> everything
		if account_tier == 'guest':
			clauses.append('(accessData.entitlements:"free")')
		elif account_tier != 'paid':
			clauses.append('(accessData.entitlements:"free" OR accessData.entitlements:"freemium")')

	if year is None and year_max is None:
		clauses.append('(_exists_:publicationData.startAt)')

	return ' AND '.join(clauses)


def clean_tag(tag):
	t = to_text(tag).strip()
	for prefix in _TAG_PREFIXES:
		if t.startswith(prefix):
			t = t[len(prefix):]
			break
	return t.replace('_', ' ').strip()


def is_country_allowed(access_data, country_code='CZ'):
	if not isinstance(access_data, dict):
		return True
	specific = access_data.get('allowedCountriesSpecific') or []
	profile = access_data.get('allowedCountriesProfile') or []
	cp = access_data.get('countryProfile')
	cp_countries = (cp.get('countries') if isinstance(cp, dict) else None) or []
	# empty allow-lists mean worldwide
	if not specific and not profile and not cp_countries:
		return True
	combined = set(to_text(c).upper() for c in (list(specific) + list(profile) + list(cp_countries)))
	return to_text(country_code).upper() in combined


def entitlement_tier(entitlements):
	ents = [to_text(e).lower() for e in (entitlements or [])]
	if not ents or 'free' in ents:
		return 'free'
	if 'freemium' in ents:
		return 'freemium'
	return 'paid'


def normalize_video_item(item):
	''' Normalizes JSON:API item from /v2/search (attributes._source) or /v2/videos (flat attributes) '''
	raw_attrs = item.get('attributes') or {}
	attrs = raw_attrs.get('_source') if isinstance(raw_attrs.get('_source'), dict) else raw_attrs

	asset_data = attrs.get('assetData') or {}
	playback_ids = asset_data.get('playbackIds') or []
	playback_id = ''
	if playback_ids and isinstance(playback_ids[0], dict):
		playback_id = to_text(playback_ids[0].get('id'))
	try:
		duration = int(round(float(asset_data.get('duration'))))
	except Exception:
		duration = 0

	pub_data = attrs.get('publicationData') or {}
	start_at = to_text(pub_data.get('startAt') or pub_data.get('createdAt'))
	aired = start_at[:10] if len(start_at) >= 10 else ''
	year = int(aired[:4]) if aired[:4].isdigit() else 0

	image_data = attrs.get('imageData') or {}
	img_key = ''
	if isinstance(image_data, dict):
		img_key = to_text((image_data.get('landscape') or {}).get('imageKey') or image_data.get('posterImageKey'))
	elif isinstance(image_data, list) and image_data and isinstance(image_data[0], dict):
		img_key = to_text((image_data[0].get('landscape') or {}).get('imageKey'))

	thumb = build_image_url(img_key, '600x400')
	if not thumb and playback_id and attrs.get('thumbnailToken'):
		thumb = '%s/%s/thumbnail.jpg?token=%s' % (MUX_IMAGE_BASE, playback_id, quote(to_text(attrs.get('thumbnailToken')), safe=''))

	entitlements = [to_text(e) for e in ((attrs.get('accessData') or {}).get('entitlements') or [])]
	tag_data = attrs.get('tagData') or {}

	return native_texts({
		'id': to_text(item.get('id') or raw_attrs.get('_id')),
		'title': to_text(attrs.get('title')).strip(),
		'description': strip_html(attrs.get('description')),
		'duration': duration,
		'playback_id': playback_id,
		'media_type': to_text(attrs.get('mediaType') or 'video'),
		'start_ts': parse_iso_utc_ts(start_at),
		'aired': aired,
		'year': year,
		'thumb': thumb,
		'entitlements': entitlements,
		'tier': entitlement_tier(entitlements),
		'categories': [to_text(c) for c in (tag_data.get('categories') or [])],
		'tags': [t for t in (clean_tag(x) for x in (tag_data.get('searchTags') or [])) if t],
	})

# ##################################################################################################################

class PdcTv(object):
	''' PDC.tv client bound to an ArchivCZSK content provider (requests session, cached data, logging) '''

	def __init__(self, content_provider, time_fn=None):
		self.cp = content_provider
		self._time = time_fn or time.time
		self.country_code = 'CZ'
		self.req_session = self.cp.get_requests_session()
		self.req_session.headers.update({'User-Agent': USER_AGENT % self.cp.get_addon_version()})
		self.cognito = CognitoSrpClient(self.req_session, time_fn=self._time)
		self.session = self.cp.load_cached_data('session') or {}

	# ##################################################################################################################
	# Account session (password is used only for the initial SRP login, then the refresh token keeps the session)
	# ##################################################################################################################

	def save_session(self):
		self.cp.save_cached_data('session', self.session if self.session else None)

	def sign_in(self, email, password):
		tokens = self.cognito.login_srp(email, password)
		self.session = dict(tokens)
		self.session['email_hash'] = hash_email(email)
		self.save_session()

	def sign_out(self):
		self.session = {}
		self.save_session()

	def has_session_for(self, email):
		return bool(email and self.session.get('email_hash') == hash_email(email) and (self.session.get('refresh_token') or self.session.get('id_token')))

	def restore_session(self, email):
		''' Keeps a stored session alive without password. Raises CognitoError(code='SESSION_EXPIRED') when a new sign in is needed. '''
		if not self.has_session_for(email):
			raise CognitoError('Not signed in', code='SESSION_EXPIRED')

		if self.session.get('id_token') and is_token_valid(self.session.get('id_token_exp'), now_ts=self._time()):
			return

		try:
			refreshed = self.cognito.refresh_tokens(self.session.get('refresh_token'), fallback_email=email)
		except CognitoError as e:
			if e.code == 'network_error':
				raise
			raise CognitoError('Session expired (%s)' % e.message, code='SESSION_EXPIRED')

		self.session.update(refreshed)
		self.session['email_hash'] = hash_email(email)
		self.save_session()

	def check_entitlements(self, force=False):
		''' /v2/users/entitlements/{sub} - HTTP 404 means account without any purchase '''
		sub = self.session.get('sub')
		id_token = self.session.get('id_token')
		if not sub or not id_token:
			return []

		checked_at = self.session.get('entitlements_checked_at') or 0
		if not force and 'entitlements' in self.session and (self._time() - checked_at) < ENTITLEMENTS_TTL:
			return list(self.session['entitlements'])

		status, data = self._get_json('%s/users/entitlements/%s' % (STREAMLINE_BASE, quote(sub, safe='')), headers={'Authorization': id_token})
		if status == 404:
			ents = []
		elif status == 200 and isinstance(data, dict):
			ents = [to_text(e) for e in (((data.get('data') or {}).get('attributes') or {}).get('entitlements') or []) if e]
		else:
			raise PdcTvApiError('Failed to check entitlements (HTTP %d)' % status, status=status)

		self.session['entitlements'] = ents
		self.session['entitlements_checked_at'] = int(self._time())
		self.save_session()
		return list(ents)

	def account_tier(self):
		''' guest / free (account without subscription) / paid '''
		if not self.session.get('sub'):
			return 'guest'
		ents = [to_text(e).lower() for e in (self.session.get('entitlements') or [])]
		if any(e not in ('', 'free', 'freemium') for e in ents):
			return 'paid'
		return 'free'

	def account_email(self):
		return self.session.get('email') or ''

	def account_entitlements(self):
		return list(self.session.get('entitlements') or [])

	# ##################################################################################################################
	# HTTP helpers
	# ##################################################################################################################

	def _get_json(self, url, headers=None, retries=1):
		hdrs = {'Accept': 'application/json'}
		hdrs.update(headers or {})

		response = None
		for attempt in range(retries + 1):
			try:
				response = self.req_session.get(url, headers=hdrs)
			except Exception as e:
				if attempt < retries:
					continue
				raise PdcTvApiError('Network error: %s' % to_text(e))

			# search gateway sometimes times out on cold queries - one retry is enough
			if response.status_code in (502, 503) and attempt < retries:
				continue
			break

		try:
			data = response.json()
		except Exception:
			data = {}
		return response.status_code, data

	def _post_json(self, url, payload, headers=None):
		hdrs = {'Content-Type': 'application/json', 'Accept': 'application/json'}
		hdrs.update(headers or {})
		try:
			response = self.req_session.post(url, data=json.dumps(payload), headers=hdrs)
		except Exception as e:
			raise PdcTvApiError('Network error: %s' % to_text(e))

		try:
			data = response.json()
		except Exception:
			data = {}
		return response.status_code, data

	# ##################################################################################################################
	# Catalog
	# ##################################################################################################################

	def get_categories(self):
		status, data = self._get_json('%s/categories' % VIDEOS_CMS_BASE)
		if status != 200 or not isinstance(data, dict):
			raise PdcTvApiError('Failed to load categories (HTTP %d)' % status, status=status)

		result = []
		for item in (data.get('data') or []):
			attrs = item.get('attributes') or {}
			slug = to_text((parse_qs(urlparse(to_text(attrs.get('link'))).query).get('category') or [''])[0]).strip()
			if not slug:
				continue
			images = attrs.get('images') or {}
			img_key = (images.get('background') or {}).get('imageKey') or (images.get('portrait') or {}).get('imageKey')
			result.append({
				'name': to_text(attrs.get('name') or slug).strip(),
				'slug': slug,
				'order': int(attrs.get('orderPosition') or 99),
				'thumb': build_image_url(img_key, '600x400'),
			})
		result.sort(key=lambda c: c['order'])
		return native_texts(result)

	def get_players(self, page_size=64):
		status, data = self._get_json('%s/?page.size=%d&sort=ranking' % (PARTICIPANTS_BASE, int(page_size)))
		if status != 200 or not isinstance(data, dict):
			raise PdcTvApiError('Failed to load players (HTTP %d)' % status, status=status)

		players = []
		for item in (data.get('data') or []):
			attrs = item.get('attributes') or {}
			name = ('%s %s' % (to_text(attrs.get('firstName')).strip(), to_text(attrs.get('lastName')).strip())).strip()
			if not name:
				continue
			media = attrs.get('media') or {}
			ranking = attrs.get('ranking')
			players.append({
				'id': to_text(item.get('id')),
				'ranking': int(ranking) if ranking is not None else 9999,
				'name': name,
				'nickname': to_text(attrs.get('nickname')).strip(),
				'country': to_text(attrs.get('countryCode')).strip(),
				'thumb': build_image_url(media.get('image') if isinstance(media, dict) else '', '400x400'),
			})
		players.sort(key=lambda p: p['ranking'])
		return native_texts(players)

	def search_videos(self, query, sort_key='newest', page=1, page_size=50):
		sort_param = SORT_OPTIONS.get(sort_key, SORT_OPTIONS['newest'])
		url = '%s/search?page.number=%d&page.size=%d&q=%s&sort=%s' % (STREAMLINE_BASE, int(page), int(page_size), quote(query, safe=''), quote(sort_param, safe=':'))
		status, data = self._get_json(url)
		if status != 200 or not isinstance(data, dict):
			raise PdcTvApiError('Search request failed (HTTP %d)' % status, status=status)

		meta = data.get('meta') or {}
		items = [normalize_video_item(row) for row in (data.get('data') or [])]
		return {
			'items': items,
			'total_count': int(meta.get('totalCount') or len(items)),
			'total_pages': int(meta.get('totalPages') or 1),
			'page': int(page),
		}

	def get_streams(self, page_size=100):
		status, data = self._get_json('%s/streams?page.size=%d' % (STREAMLINE_BASE, int(page_size)))
		if status != 200 or not isinstance(data, dict):
			raise PdcTvApiError('Failed to load live streams (HTTP %d)' % status, status=status)

		streams = []
		for item in (data.get('data') or []):
			attrs = item.get('attributes') or {}
			asset_data = attrs.get('assetData') or {}
			image_data = attrs.get('imageData') or {}
			access_data = attrs.get('accessData') or {}
			playback_id = to_text(asset_data.get('activeAssetPlaybackId'))
			playback_ids = asset_data.get('playbackIds') or []
			if not playback_id and playback_ids and isinstance(playback_ids[0], dict):
				playback_id = to_text(playback_ids[0].get('id'))
			status_val = to_text(asset_data.get('status') or 'idle').lower()
			img_key = to_text(image_data.get('posterImageKey') or image_data.get('offlineImageKey')) if isinstance(image_data, dict) else ''
			entitlements = [to_text(e) for e in (access_data.get('entitlements') or [])]
			streams.append({
				'id': to_text(item.get('id')),
				'title': to_text(attrs.get('title')).strip(),
				'media_type': to_text(attrs.get('mediaType') or 'live-stream'),
				'connected': bool(asset_data.get('connected')),
				'is_live': status_val == 'active' or bool(asset_data.get('activeAssetPlaybackId')),
				'playback_id': playback_id,
				'entitlements': entitlements,
				'tier': entitlement_tier(entitlements),
				'is_country_allowed': is_country_allowed(access_data, self.country_code),
				'thumb': build_image_url(img_key, '600x400'),
			})
		streams.sort(key=lambda s: (not s['is_live'], not s['connected'], s['title'].lower()))
		return native_texts(streams)

	def get_schedule(self, page_size=50, streams=None):
		status, data = self._get_json('%s/scheduler?page.size=%d&sort=-startAt' % (STREAMLINE_BASE, int(page_size)))
		if status != 200 or not isinstance(data, dict):
			raise PdcTvApiError('Failed to load schedule (HTTP %d)' % status, status=status)

		streams_by_id = dict((s['id'], s) for s in (streams or []) if s.get('id'))
		now_ts = int(self._time())
		entries = []
		for item in (data.get('data') or []):
			attrs = item.get('attributes') or {}
			start_ts = parse_iso_utc_ts(attrs.get('startAt'))
			finish_ts = parse_iso_utc_ts(attrs.get('finishAt'))
			img_data = attrs.get('imageData')
			if isinstance(img_data, list):
				img_data = img_data[0] if img_data and isinstance(img_data[0], dict) else {}
			img_key = to_text(((img_data or {}).get('landscape') or {}).get('imageKey'))
			access_data = attrs.get('accessData') or {}

			# schedule entries often have no entitlements - take them from linked live streams
			direct_ents = [to_text(e) for e in (access_data.get('entitlements') or [])]
			entitlements = list(direct_ents)
			linked_found = False
			if not entitlements:
				for asset in ((attrs.get('streamlineData') or {}).get('assetData') or []):
					st = streams_by_id.get(to_text(asset.get('assetID'))) if isinstance(asset, dict) else None
					if st is not None:
						linked_found = True
						for ent in st.get('entitlements') or []:
							if ent and ent not in entitlements:
								entitlements.append(ent)

			entries.append({
				'id': to_text(item.get('id')),
				'title': to_text(attrs.get('title')).strip(),
				'description': strip_html(attrs.get('description')),
				'start_ts': start_ts,
				'finish_ts': finish_ts,
				'start_local': format_local_datetime(start_ts),
				'finish_local': format_local_time(finish_ts),
				'is_now': bool(start_ts and finish_ts and start_ts <= now_ts <= finish_ts),
				'is_upcoming': bool(start_ts and start_ts > now_ts),
				'tier': entitlement_tier(entitlements) if (direct_ents or linked_found) else '',
				'is_country_allowed': is_country_allowed(access_data, self.country_code),
				'thumb': build_image_url(img_key, '600x400'),
			})

		# live now first, then upcoming (soonest first), then past (newest first)
		def _sort_key(e):
			if e['is_now']:
				return (0, e['start_ts'] or 0)
			if e['is_upcoming']:
				return (1, e['start_ts'] or 0)
			return (2, -(e['start_ts'] or 0))

		entries.sort(key=_sort_key)
		return native_texts(entries)

	# ##################################################################################################################
	# Playback
	# ##################################################################################################################

	def get_master_url(self, video_id, playback_id='', media_type='video'):
		''' Requests a fresh Mux playback token via /v2/session/check (never cache it) and returns master HLS URL '''
		attrs = {
			'videoID': to_text(video_id),
			'mediaType': to_text(media_type or 'video'),
			'dvrMode': media_type == 'live-stream',
			'userID': to_text(self.session.get('sub')),
			'userEmail': to_text(self.session.get('email')),
		}
		headers = {}
		if self.session.get('id_token'):
			headers['Authorization'] = self.session['id_token']

		status, data = self._post_json('%s/session/check' % STREAMLINE_BASE, {'data': {'attributes': attrs}}, headers=headers)
		if status != 200 or not isinstance(data, dict):
			code = None
			detail = 'Playback denied (HTTP %d)' % status
			errors = data.get('errors') if isinstance(data, dict) else None
			if errors and isinstance(errors[0], dict):
				code = to_text(errors[0].get('code')) or None
				detail = to_text(errors[0].get('detail') or errors[0].get('title') or detail)
			raise PdcTvPlaybackError(detail, code=code, status=status)

		res_attrs = (data.get('data') or {}).get('attributes') or {}
		token = to_text(res_attrs.get('token'))
		pid = to_text(playback_id or res_attrs.get('playbackId') or res_attrs.get('playbackID'))
		if not token or not pid:
			raise PdcTvPlaybackError('Missing Mux playback token or playbackId', code='MISSING_TOKEN', status=status)

		return '%s/%s.m3u8?token=%s' % (MUX_STREAM_BASE, pid, quote(token, safe=''))
