# -*- coding: utf-8 -*-
import threading
import time
from datetime import date
from functools import partial

from tools_archivczsk.contentprovider.provider import CommonContentProvider
from tools_archivczsk.contentprovider.exception import AddonErrorException, AddonSilentExitException
from tools_archivczsk.string_utils import _I, _C, _B

from .cognito_srp import to_text
from .pdctv import PdcTv, PdcTvApiError, PdcTvPlaybackError, CognitoError, build_search_query, SORT_ORDER, ACCESS_FILTER_ORDER

CATEGORIES_TTL = 6 * 3600
PLAYERS_TTL = 24 * 3600
FIRST_YEAR = 2020

TIER_BADGES = {
	'free': ('lime', '[FREE]'),
	'freemium': ('lightblue', '[FREEMIUM]'),
	'paid': ('yellow', '[PREMIUM]'),
}

# ##################################################################################################################

class PdcTvContentProvider(CommonContentProvider):

	def __init__(self):
		CommonContentProvider.__init__(self, 'PDC.tv')
		self.login_optional_settings_names = ('username', 'password')
		self.pdctv = None
		self.active_sort = None
		self.active_access = None
		self.search_rerender = None
		self.mem_cache = {}

	# ##################################################################################################################
	# Translated labels (all msgids are here so they can be found by translation tools)
	# ##################################################################################################################

	def sort_labels(self):
		return {
			'newest': self._("Newest first"),
			'oldest': self._("Oldest first"),
			'longest': self._("Longest first"),
			'shortest': self._("Shortest first"),
			'title_asc': self._("Title A-Z"),
			'title_desc': self._("Title Z-A"),
		}

	def access_labels(self):
		return {
			'account': self._("By my account"),
			'all': self._("All videos"),
			'free': self._("Free only"),
			'freemium': self._("Freemium only"),
			'pdctv': self._("Premium only"),
		}

	def tier_label(self, tier):
		return {
			'free': self._("Free (no account needed)"),
			'freemium': self._("Freemium (free account)"),
		}.get(tier, self._("Premium (paid subscription)"))

	def category_label(self, slug_or_name):
		key = to_text(slug_or_name).strip().lower().replace(u'\u2013', '-').replace(u'\u2014', '-').replace(' ', '-')
		return {
			'highlights': self._("Highlights"),
			'full-replays': self._("Full replays"),
			'nine-dart-finishes': self._("Nine-dart finishes"),
			'interviews': self._("Interviews"),
			'classic-matches': self._("Classic matches"),
			'the-darts-show': self._("The Darts Show"),
			'special-features': self._("Special features"),
			'featured': self._("Featured"),
		}.get(key, slug_or_name)

	def reason_message(self, reason, code=None):
		msg = {
			'login_required': self._("This video needs a free PDC.tv account.\nEnter your e-mail and password in the addon settings."),
			'login_paid_required': self._("This video needs a paid PDC.tv subscription.\nSign in with a subscribed account in the addon settings."),
			'subscription_required': self._("This video needs a paid PDC.tv subscription."),
			'geoblocked': self._("This video is not available in your country."),
			'concurrent_limit': self._("Too many streams are playing on your account.\nStop playback on another device and try again."),
			'account_blocked': self._("Your PDC.tv account is blocked."),
		}.get(reason)
		return msg or '%s (%s)' % (self._("Playback is not available"), code or reason or '?')

	# ##################################################################################################################
	# Login: password is used once for SRP login and then removed from settings (PDC.tv terms forbid storing it),
	# the session is kept alive by the refresh token. Without an account the addon works in guest mode (Free videos).
	# ##################################################################################################################

	def login(self, silent):
		self.pdctv = PdcTv(self)
		email = (self.get_setting('username') or '').strip()
		password = self.get_setting('password') or ''

		if not email:
			if self.pdctv.session:
				self.pdctv.sign_out()
			if password:
				self.set_setting('password', '')
			self.update_account_status()
			return True

		if password:
			# fresh sign in from settings - always tell the user how it ended
			try:
				self.pdctv.sign_in(email, password)
			except CognitoError as e:
				self.pdctv.sign_out()
				self.log_error("Login failed: %s (%s)" % (e.message, e.code))
				self.update_account_status()
				self.notify(self._("Login to PDC.tv failed") + ':\n' + e.message, error=True)
				return True
			finally:
				self.set_setting('password', '')

			self.check_entitlements()
			self.update_account_status()
			self.notify(self._("Signed in to PDC.tv") + '\n%s: %s' % (self._("Status"), self.account_status_text()))
			return True

		if self.pdctv.has_session_for(email):
			if self.restore_session():
				self.check_entitlements()
		elif self.pdctv.session:
			# e-mail changed - password is needed again
			self.pdctv.sign_out()

		self.update_account_status()
		return True

	# ##################################################################################################################

	def notify(self, msg, error=False):
		''' Short auto-closing message, safe from background login '''
		# GUI calls are marshalled from ArchivCZSK worker thread to main thread - calling them from main thread would block
		if threading.current_thread().name == 'MainThread':
			self.log_info(msg)
			return
		try:
			if error:
				self.show_error(msg, noexit=True, timeout=10)
			else:
				self.show_info(msg, noexit=True, timeout=5)
		except Exception as e:
			self.log_error("Failed to show message: %s" % str(e))

	def check_entitlements(self, force=False):
		try:
			self.pdctv.check_entitlements(force)
		except PdcTvApiError as e:
			self.log_error("Failed to check entitlements: %s" % e.message)

	def restore_session(self):
		''' Refreshes tokens of stored session if needed. Returns False when the user has to sign in again. '''
		try:
			self.pdctv.restore_session((self.get_setting('username') or '').strip())
		except CognitoError as e:
			if e.code == 'network_error':
				self.log_error("Session refresh failed: %s" % e.message)
				return True

			self.log_error("Session expired: %s" % e.message)
			self.pdctv.sign_out()
			self.update_account_status()
			return False
		return True

	def ensure_session(self):
		if self.pdctv.session:
			self.restore_session()
		self.pdctv.country_code = self.get_setting('country_code') or 'CZ'

	# ##################################################################################################################

	def account_status_text(self):
		tier = self.pdctv.account_tier()
		if tier == 'paid':
			return self._("Paid account")
		if tier == 'free':
			return self._("Unpaid account")
		return self._("Not signed in")

	def account_entitlements_text(self):
		tier = self.pdctv.account_tier()
		if tier == 'paid':
			return 'Free, Freemium, Premium'
		if tier == 'free':
			return 'Free, Freemium'
		return 'Free'

	def update_account_status(self):
		for name, value in (('account_status', self.account_status_text()), ('account_entitlements', self.account_entitlements_text())):
			if self.get_setting(name) != value:
				self.set_setting(name, value)

	# ##################################################################################################################
	# Helpers
	# ##################################################################################################################

	def get_cached(self, name, ttl, fn):
		entry = self.mem_cache.get(name)
		if entry and time.time() - entry[0] < ttl:
			return entry[1]

		data = fn()
		self.mem_cache[name] = (time.time(), data)
		return data

	def api_error(self, e):
		self.log_error("PDC.tv API error: %s" % e.message)
		return AddonErrorException(self._("Failed to load data from PDC.tv") + ':\n' + e.message)

	def get_active_sort(self):
		if self.active_sort in SORT_ORDER:
			return self.active_sort
		value = self.get_setting('default_sort')
		return value if value in SORT_ORDER else 'newest'

	def get_active_access(self):
		if self.active_access in ACCESS_FILTER_ORDER:
			return self.active_access
		value = self.get_setting('access_filter')
		return value if value in ACCESS_FILTER_ORDER else 'account'

	def get_page_size(self):
		try:
			value = int(self.get_setting('page_size'))
		except Exception:
			value = 50
		return value if value in (25, 50, 100) else 50

	def tier_badge(self, tier):
		if not tier or self.get_setting('show_badges') == False:
			return ''
		color, text = TIER_BADGES.get(tier, TIER_BADGES['paid'])
		return _C(color, text) + ' '

	def locked_reason(self, tier):
		''' Access the current account surely does not have - shown before a doomed playback attempt '''
		account = self.pdctv.account_tier()
		if account == 'guest' and tier == 'freemium':
			return 'login_required'
		if account == 'guest' and tier not in ('free', 'freemium'):
			return 'login_paid_required'
		if account == 'free' and tier not in ('free', 'freemium'):
			return 'subscription_required'
		return None

	def format_date(self, iso_date):
		parts = (iso_date or '').split('-')
		if len(parts) == 3:
			return '%s.%s.%s' % (parts[2], parts[1], parts[0])
		return iso_date or ''

	def format_plot(self, vid):
		lines = []
		if vid.get('aired'):
			lines.append('%s: %s' % (self._("Published"), self.format_date(vid['aired'])))
		lines.append('%s: %s' % (self._("Access"), self.tier_label(vid.get('tier'))))
		if vid.get('categories'):
			lines.append('%s: %s' % (self._("Category"), ', '.join(self.category_label(c) for c in vid['categories'])))
		if vid.get('tags'):
			lines.append('%s: %s' % (self._("Tags"), ', '.join(vid['tags'][:8])))
		if vid.get('description'):
			lines.append('')
			lines.append(vid['description'])
		return '\n'.join(lines)

	def create_list_menu(self, query=None, in_place=False):
		menu = self.create_ctx_menu()
		menu.add_menu_item(self._("Change sorting"), cmd=self.change_sort, query=query, in_place=in_place)
		menu.add_menu_item(self._("Change shown videos"), cmd=self.change_access, query=query, in_place=in_place)
		return menu

	# ##################################################################################################################
	# Menus
	# ##################################################################################################################

	def root(self):
		self.ensure_session()

		self.add_dir(self._("Live & schedule"), info_labels={'plot': self._("Live broadcasts, broadcast schedule and all PDC.tv channels.")}, cmd=self.list_live)
		self.add_dir(self._("Categories"), info_labels={'plot': self._("Videos sorted by PDC.tv categories.")}, cmd=self.list_categories)
		self.add_dir(self._("Newest videos"), info_labels={'plot': self._("The latest videos from the whole archive.")}, cmd=self.list_videos, mode='latest')
		self.add_dir(self._("Full matches (30+ min)"), info_labels={'plot': self._("Long videos - mostly full matches and replays.")}, cmd=self.list_videos, mode='long')
		self.add_dir(self._("By year"), info_labels={'plot': self._("The archive divided by year of publication.")}, cmd=self.list_years)
		self.add_dir(self._("Top PDC players"), info_labels={'plot': self._("Videos of players from the top of the PDC Order of Merit.")}, cmd=self.list_players)
		self.add_search_dir(self._("Search"), info_labels={'plot': self._("Search in titles, players and tags.")})

	# ##################################################################################################################

	def list_live(self):
		self.ensure_session()
		try:
			streams = self.pdctv.get_streams()
			schedule = self.pdctv.get_schedule(streams=streams)
		except PdcTvApiError as e:
			raise self.api_error(e)

		live = [s for s in streams if s['is_live']]
		for stream in live:
			self.add_stream_item(stream)

		if not live:
			self.add_video(_I(self._("No live broadcast right now")), download=False)

		self.add_dir('%s (%d)' % (self._("Schedule"), len(schedule)), cmd=self.list_schedule)
		self.add_dir('%s (%d)' % (self._("All channels"), len(streams)), cmd=self.list_channels)

	def list_channels(self):
		self.ensure_session()
		try:
			streams = self.pdctv.get_streams()
		except PdcTvApiError as e:
			raise self.api_error(e)

		for stream in streams:
			self.add_stream_item(stream)

	def add_stream_item(self, stream):
		tier = stream['tier']
		prefix = _C('red', self._("LIVE")) if stream['is_live'] else _C('gray', self._("Offline"))
		title = '%s%s %s' % (self.tier_badge(tier), prefix, stream['title'])

		lines = []
		if stream['is_country_allowed']:
			lines.append('%s: %s' % (self._("Available in"), self.pdctv.country_code))
		else:
			title += ' ' + _C('gray', '(%s %s)' % (self._("not available in"), self.pdctv.country_code))
			lines.append('%s %s' % (self._("Not available in"), self.pdctv.country_code))
		lines.append('%s: %s' % (self._("Access"), self.tier_label(tier)))

		info_labels = {'plot': '\n'.join(lines)}
		locked = self.locked_reason(tier)
		if locked:
			self.add_video(title, img=stream['thumb'], info_labels=info_labels, download=False, cmd=self.locked_info, reason=locked)
		else:
			self.add_video(title, img=stream['thumb'], info_labels=info_labels, download=False, cmd=self.play_video, video_id=stream['id'], playback_id=stream['playback_id'], media_type=stream['media_type'], video_title=stream['title'], tier=tier)

	# ##################################################################################################################

	def list_schedule(self):
		self.ensure_session()
		try:
			try:
				streams = self.pdctv.get_streams()
			except PdcTvApiError:
				streams = []
			entries = self.pdctv.get_schedule(streams=streams)
		except PdcTvApiError as e:
			raise self.api_error(e)

		for entry in entries:
			if entry['is_now']:
				badge = _C('red', self._("NOW"))
			elif entry['is_upcoming']:
				badge = _C('lime', self._("UPCOMING"))
			else:
				badge = _C('gray', self._("PAST"))

			time_str = entry['start_local']
			if time_str and entry['finish_local']:
				time_str = '%s-%s' % (time_str, entry['finish_local'])

			title = '%s%s %s | %s' % (self.tier_badge(entry['tier']), badge, time_str, entry['title'])
			lines = []
			if entry['tier']:
				lines.append('%s: %s' % (self._("Access"), self.tier_label(entry['tier'])))
			if entry['description']:
				lines.append(entry['description'])

			self.add_video(title, img=entry['thumb'], info_labels={'plot': '\n'.join(lines)}, download=False, cmd=self.schedule_info, entry_title=entry['title'], start=time_str)

	def schedule_info(self, entry_title, start):
		self.show_info('%s\n%s: %s' % (entry_title, self._("Broadcast"), start or '-'))

	# ##################################################################################################################

	def list_categories(self):
		try:
			categories = self.get_cached('categories', CATEGORIES_TTL, self.pdctv.get_categories)
		except PdcTvApiError as e:
			raise self.api_error(e)

		for cat in categories:
			self.add_dir(self.category_label(cat['slug']) if cat['slug'] else cat['name'], img=cat['thumb'] or None, cmd=self.list_videos, mode='category', category=cat['slug'])

	def list_years(self):
		for year in range(date.today().year, FIRST_YEAR - 1, -1):
			self.add_dir(str(year), cmd=self.list_videos, mode='year', year=year)
		self.add_dir('%d %s' % (FIRST_YEAR - 1, self._("and older")), cmd=self.list_videos, mode='year_max', year=FIRST_YEAR - 1)

	def list_players(self):
		try:
			players = self.get_cached('players', PLAYERS_TTL, self.pdctv.get_players)
		except PdcTvApiError as e:
			raise self.api_error(e)

		for player in players:
			title = player['name']
			if player['ranking'] < 9999:
				title = '#%d %s' % (player['ranking'], title)
			if player['nickname']:
				title += ' ' + _I(player['nickname'])
			self.add_dir(title, img=player['thumb'] or None, cmd=self.list_videos, mode='player', player_id=player['id'])

	# ##################################################################################################################

	def search(self, keyword, search_id=''):
		self.list_videos(mode='search', query=keyword)

	def list_videos(self, mode='latest', page=1, category=None, year=None, player_id=None, query=None, in_place=False):
		self.ensure_session()
		sort_key = self.get_active_sort()
		access = self.get_active_access()

		q = build_search_query(
			category=category if mode == 'category' else None,
			year=year if mode == 'year' else None,
			year_max=year if mode == 'year_max' else None,
			player_id=player_id if mode == 'player' else None,
			min_duration=1800 if mode == 'long' else None,
			search_term=query if mode == 'search' else None,
			access_filter=access,
			account_tier=self.pdctv.account_tier(),
		)

		try:
			result = self.pdctv.search_videos(q, sort_key=sort_key, page=page, page_size=self.get_page_size())
		except PdcTvApiError as e:
			raise self.api_error(e)

		# only the first page of search results needs special handling, see apply_list_change()
		switch_args = {'query': query, 'in_place': in_place} if mode == 'search' and page == 1 else {}

		if page == 1:
			# switching sort/filter reloads this screen in place (no extra Back steps)
			add_switch = self.add_dir if switch_args else partial(self.add_video, download=False)
			add_switch(_B('[%s: %s]' % (self._("Sorting"), self.sort_labels()[sort_key])), info_labels={'plot': self._("Press OK to change sorting of this list.")}, cmd=self.change_sort, **switch_args)
			add_switch(_B('[%s: %s]' % (self._("Show"), self.access_labels()[access])), info_labels={'plot': self._("Press OK to choose which videos are shown by access level.")}, cmd=self.change_access, **switch_args)

		menu = self.create_list_menu(**switch_args)
		for vid in result['items']:
			self.add_video_item(vid, menu)

		if not result['items']:
			self.add_video(_I(self._("No videos found")), download=False)

		if page < result['total_pages']:
			self.add_next(cmd=self.list_videos, page_info=(page + 1, result['total_pages']), mode=mode, page=page + 1, category=category, year=year, player_id=player_id, query=query)

	def add_video_item(self, vid, menu):
		tier = vid['tier']
		info_labels = {'plot': self.format_plot(vid), 'duration': vid['duration'] or None, 'year': vid['year'] or None}
		locked = self.locked_reason(tier)

		if locked:
			title = self.tier_badge(tier) + _C('gray', vid['title'])
			self.add_video(title, img=vid['thumb'] or None, info_labels=info_labels, menu=menu, download=False, cmd=self.locked_info, reason=locked)
		else:
			title = self.tier_badge(tier) + vid['title']
			self.add_video(title, img=vid['thumb'] or None, info_labels=info_labels, menu=menu, download=False, cmd=self.play_video, video_id=vid['id'], playback_id=vid['playback_id'], media_type=vid['media_type'], video_title=vid['title'], tier=tier)

	# ##################################################################################################################

	def apply_list_change(self, query, in_place):
		''' Shows current list with changed sorting/filter '''
		# Refresh runs the parent item of the screen again. Results of a new search have the core "New search" item
		# as parent, which would ask for the keyword again - so the first change opens the results as a new screen
		# (its parent is change_sort/change_access) and next changes refresh that screen in place.
		if query is not None and not in_place:
			self.list_videos(mode='search', query=query, in_place=True)
			return
		self.search_rerender = query
		self.refresh_screen()

	def rerender_search(self, query):
		''' Returns True if the command was started only by in place refresh of search results '''
		if query is None or self.search_rerender != query:
			return False
		self.search_rerender = None
		self.list_videos(mode='search', query=query, in_place=True)
		return True

	def change_sort(self, query=None, in_place=False):
		if self.rerender_search(query):
			return
		keys = SORT_ORDER
		labels = self.sort_labels()
		idx = self.get_list_input([labels[k] for k in keys], self._("Sorting"), keys.index(self.get_active_sort()))
		if idx is None:
			raise AddonSilentExitException()
		self.active_sort = keys[idx]
		self.apply_list_change(query, in_place)

	def change_access(self, query=None, in_place=False):
		if self.rerender_search(query):
			return
		keys = ACCESS_FILTER_ORDER
		labels = self.access_labels()
		idx = self.get_list_input([labels[k] for k in keys], self._("Show"), keys.index(self.get_active_access()))
		if idx is None:
			raise AddonSilentExitException()
		self.active_access = keys[idx]
		self.apply_list_change(query, in_place)

	# ##################################################################################################################
	# Playback
	# ##################################################################################################################

	def locked_info(self, reason):
		self.show_info(self.reason_message(reason))

	def play_video(self, video_id, playback_id, media_type, video_title, tier):
		self.ensure_session()
		try:
			master_url = self.pdctv.get_master_url(video_id, playback_id, media_type)
		except PdcTvPlaybackError as e:
			self.log_error("Playback refused: %s (%s)" % (e.message, e.code))
			reason = e.reason
			if reason == 'login_required' and tier not in ('free', 'freemium'):
				reason = 'login_paid_required'
			raise AddonErrorException(self.reason_message(reason, e.code))
		except PdcTvApiError as e:
			raise self.api_error(e)

		live = media_type == 'live-stream'
		streams = self.get_hls_streams(master_url, self.pdctv.req_session, max_bitrate=self.get_setting('max_bitrate'))
		if not streams:
			self.add_play(video_title, master_url, live=live, download=False)
			return

		for s in streams:
			info_labels = {'bandwidth': s['bandwidth']}
			if 'x' in s.get('resolution', ''):
				info_labels['quality'] = str(s['resolution'].split('x')[1]) + 'p'
			self.add_play(video_title, s['url'], info_labels=info_labels, live=live, download=False)
