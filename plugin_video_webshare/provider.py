# -*- coding: utf-8 -*-
from tools_archivczsk.contentprovider.provider import CommonContentProvider
from tools_archivczsk.contentprovider.exception import AddonErrorException, AddonInfoException, AddonSilentExitException
from tools_archivczsk.string_utils import _I, _C, _B, decode_html
from .webshare import Webshare, WebshareLoginFail, ResolveException
from .helpers import (
	extract_detailed_file_info,
	format_detailed_info_plot,
	sort_items_by_title,
	group_items_alphabetically,
)
import os
from time import time
from functools import partial

class WebshareContentProvider(CommonContentProvider):
	SEARCH_FETCH_LIMIT = 1000
	SEARCH_CACHE_TTL = 600
	SEARCH_CACHE_MAX = 5
	SEARCH_SORT_OPTIONS = (
		('rating', 'Rating'),
		('relevance', 'Relevance'),
		('recent', 'Newest first'),
		('largest', 'Largest first'),
		('smallest', 'Smallest first'),
		('name_asc', 'A-Z'),
		('name_desc', 'Z-A'),
		('alpha', 'Alphabetical'),
	)
	QUEUE_SORT_OPTIONS = (
		('default', 'Queue order'),
		('largest', 'Largest first'),
		('smallest', 'Smallest first'),
		('name_asc', 'A-Z'),
		('name_desc', 'Z-A'),
		('alpha', 'Alphabetical'),
	)

	def __init__(self):
		CommonContentProvider.__init__(self, 'Webshare.cz')
		self.login_optional_settings_names = ('username', 'password')
		self.webshare = Webshare(self)
		self.watched = self.load_cached_data('watched')
		self._detail_cache = {}
		self._search_cache = {}
		self._search_sorts = {}
		self._queue_cache = None
		self._queue_sort = None
		self._queue_use_cache_once = False

	def _get_icon(self, filename):
		path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'resources', 'icons', filename)
		return path if os.path.isfile(path) else None

	# ##################################################################################################################

	def login(self, silent):
		if not self.get_setting('username') or not self.get_setting('password'):
			# no username/password provided - continue with free account
			self.log_debug("No username or password provided - continuing with free account")
			self.webshare.update_vip_expiration_setting()
			return True

		try:
			self.webshare.refresh_login_data()
			login_error = None
		except WebshareLoginFail as e:
			login_error = str(e)

		if login_error != None:
			if silent:
				return False

			self.show_error(self._("Login to premium account failed: {reason}\nContinuing with free account.").format(reason=login_error), noexit=True)

		return True

	# ##################################################################################################################

	def root(self):
		try:
			self.webshare.check_premium()
		except WebshareLoginFail as e:
			self.show_info(str(e), noexit=True)

		self.webshare.update_vip_expiration_setting()

		self.add_search_dir()
		logged_in = self.webshare.is_logged_in()
		if logged_in:
			self.add_dir(
				self._("My download list"),
				img=self._get_icon('info.png'),
				info_labels={'plot': self._("Synced with 'My download list' on your Webshare.cz account. You can also add files conveniently on webshare.cz in a web browser.")},
				cmd=self.list_queue
			)
		for item_id, item_data in sorted(self.watched.items(), key=lambda i: i[1]['time'], reverse=True):
			item = {
				'ident': item_id
			}
			item.update(item_data)
			menu = self.create_ctx_menu()
			if logged_in:
				menu.add_menu_item(self._("Add to my download list"), cmd=self.add_to_queue, ident=item_id)
			menu.add_menu_item(self._("Remove from watched"), cmd=self.remove_watched_item, item_id=item_id)


			try:
				item_size = self.convert_size(item_data['size'])
			except:
				item_size = item_data.get('size') or 'N/A'

			info_labels = self._build_video_info_labels(item)
			self.add_video(item['title'] + _I(' [' + item_size + ']'), item['img'], info_labels=info_labels, menu=menu, cmd=self.resolve, video_title=item['title'], video_id=item['ident'], item=item)

	# ##################################################################################################################

	def convert_size(self, size_bytes):
		# convert to MB
		size = float(size_bytes) / 1024 / 1024

		if size > 1024:
			return "%.2f GB" % (size / 1024)
		else:
			return "%.2f MB" % size

	# ##################################################################################################################

	def _get_search_sort(self, keyword, category):
		valid = [k for k, _ in self.SEARCH_SORT_OPTIONS]
		sort_mode = self._search_sorts.get((keyword, category))
		if sort_mode in valid:
			return sort_mode
		setting_sort = self.get_setting('search_sort')
		if setting_sort in valid:
			return setting_sort
		return 'rating'

	# ##################################################################################################################

	def _get_sort_label(self, sort_mode):
		for key, label in self.SEARCH_SORT_OPTIONS:
			if key == sort_mode:
				return self._(label)
		return self._('Rating')

	# ##################################################################################################################

	def _get_cached_search_items(self, keyword, category, sort_mode):
		server_sort = 'rating' if sort_mode in ('alpha', 'name_asc', 'name_desc') else sort_mode
		remove_dup = bool(self.get_setting('remove_duplicated'))
		cache_key = (keyword, category, server_sort, remove_dup)
		now = time()
		cached = self._search_cache.get(cache_key)
		if cached is not None and (now - cached[0]) < self.SEARCH_CACHE_TTL:
			return cached[1]

		items, _ = self.webshare.search(
			keyword,
			category=category,
			page=0,
			sort=server_sort,
			limit=self.SEARCH_FETCH_LIMIT
		)
		if items:
			if len(self._search_cache) >= self.SEARCH_CACHE_MAX:
				oldest_key = min(self._search_cache.items(), key=lambda i: i[1][0])[0]
				del self._search_cache[oldest_key]
			self._search_cache[cache_key] = (now, items)
		return items

	# ##################################################################################################################

	def select_search_sort(self, keyword, category):
		current = self._get_search_sort(keyword, category)
		choices = [self._(label) for _, label in self.SEARCH_SORT_OPTIONS]
		current_idx = 0
		for idx, (key, _) in enumerate(self.SEARCH_SORT_OPTIONS):
			if key == current:
				current_idx = idx
				break
		idx = self.get_list_input(choices, title=self._("Sort results"), selection=current_idx)
		if idx is None or idx < 0 or idx >= len(self.SEARCH_SORT_OPTIONS):
			raise AddonSilentExitException()
		self._search_sorts[(keyword, category)] = self.SEARCH_SORT_OPTIONS[idx][0]
		self.refresh_screen()

	# ##################################################################################################################

	def _render_search_video_items(self, items, logged_in):
		for item in items:
			menu = {}
			if logged_in:
				menu = self.create_ctx_menu()
				menu.add_menu_item(self._("Add to my download list"), cmd=self.add_to_queue, ident=item['ident'])
			info_labels = self._build_video_info_labels(item)
			self.add_video(item['title'] + _I(' [' + self.convert_size(item['size']) + ']'), item['img'], info_labels=info_labels, menu=menu, cmd=self.resolve, video_title=item['title'], video_id=item['ident'], item=item)

	# ##################################################################################################################

	def list_search_alpha_bucket(self, keyword, category, letter, page=0):
		all_items = self._get_cached_search_items(keyword, category, 'alpha')
		bucket_items = []
		for grp_letter, grp_items in group_items_alphabetically(all_items):
			if grp_letter == letter:
				bucket_items = grp_items
				break

		page_size = self.webshare.page_limit
		start = page * page_size
		end = start + page_size
		self._render_search_video_items(bucket_items[start:end], self.webshare.is_logged_in())

		if end < len(bucket_items):
			total_pages = (len(bucket_items) + page_size - 1) // page_size
			self.add_next(cmd=self.list_search_alpha_bucket, page_info=(page + 2, total_pages), keyword=keyword, category=category, letter=letter, page=page + 1)

	# ##################################################################################################################

	def search(self, keyword, search_id='', category=None, page=0):
		resolved_items = None
		premium_needed = False

		if search_id == 'json':
			# API for other addons - data is passed as JSON string in keyword parameter
			data = keyword
			keyword = data['keyword']
			page = data.get('page', 0)
			category = data.get('category', 'video')
			resolved_items = data.get('resolved_items')
			premium_needed = data.get('premium_needed', premium_needed)

		if premium_needed:
			try:
				self.webshare.check_premium()
			except WebshareLoginFail:
				return

		if category == None:
			category = self.get_setting('search_category')

		if resolved_items != None:
			items, _ = self.webshare.search(keyword, category=category, page=page)
			for item in items:
				resolved_items.append({
					'title': item['title'],
					'size': item['size'],
					'size_str': self.convert_size(item['size']),
					'img': item['img'],
					'resolve_cbk': partial(self.webshare.resolve, ident=item['ident']),
				})
			return

		sort_mode = self._get_search_sort(keyword, category)
		all_items = self._get_cached_search_items(keyword, category, sort_mode)
		logged_in = self.webshare.is_logged_in()

		if page == 0:
			sort_title = _B(self._("[Sort: {mode}]").format(mode=self._get_sort_label(sort_mode)))
			self.add_dir(sort_title, cmd=self.select_search_sort, keyword=keyword, category=category)

		if sort_mode == 'alpha':
			for letter, bucket_items in group_items_alphabetically(all_items):
				self.add_dir('%s (%d)' % (letter, len(bucket_items)), cmd=self.list_search_alpha_bucket, keyword=keyword, category=category, letter=letter, page=0)
			return

		if sort_mode == 'name_asc':
			display_items = sort_items_by_title(all_items, reverse=False)
		elif sort_mode == 'name_desc':
			display_items = sort_items_by_title(all_items, reverse=True)
		else:
			display_items = all_items

		page_size = self.webshare.page_limit
		start = page * page_size
		end = start + page_size
		self._render_search_video_items(display_items[start:end], logged_in)

		if end < len(display_items):
			total_pages = (len(display_items) + page_size - 1) // page_size
			self.add_next(cmd=self.search, page_info=(page + 2, total_pages), keyword=keyword, category=category, page=page + 1)

	# ##################################################################################################################

	def _is_gstplayer_available(self):
		try:
			from Plugins.Extensions.archivCZSK.engine.player.info import videoPlayerInfo
			return bool(videoPlayerInfo.serviceappAvailable and videoPlayerInfo.gstplayerAvailable)
		except Exception:
			return False

	# ##################################################################################################################

	def _get_play_settings(self, url):
		if not url or '://free.' not in url:
			return None
		auto_player = self.get_setting('auto_used_player')
		if auto_player not in (None, '', '0', 'default', 'auto'):
			return None
		if self._is_gstplayer_available():
			self.log_debug("Free Webshare URL detected - using gstplayer (5001) fallback")
			return {'stype': 5001}
		return None

	# ##################################################################################################################

	def resolve(self, video_title, video_id, item=None):
		try:
			url = self.webshare.resolve(video_id)
		except ResolveException as e:
			raise AddonErrorException(str(e))

		play_settings = self._get_play_settings(url)
		self.add_play(video_title, url, settings=play_settings)
		self.add_watched_item(item)

	# ##################################################################################################################

	def add_watched_item(self, item):
		self.watched[item['ident']] = {
			'title': item['title'],
			'size': item['size'],
			'img': item['img'],
			'time': int(time()),
		}

		max_watched = int(self.get_setting('max_watched'))

		if len(self.watched) > max_watched:
			for k,_ in sorted(self.watched.items(), key=lambda i: i[1]['time'], reverse=True)[max_watched:]:
				del self.watched[k]

		self.save_cached_data('watched', self.watched)

	# ##################################################################################################################

	def remove_watched_item(self, item_id):
		if item_id in self.watched:
			self.log_debug("Removing item %s from watched" % item_id)
			del self.watched[item_id]

		self.save_cached_data('watched', self.watched)
		self.show_info(self._("Item were removed. Change will be efective after next addon start."))

	# ##################################################################################################################

	def _get_queue_sort(self):
		valid = [k for k, _ in self.QUEUE_SORT_OPTIONS]
		if self._queue_sort in valid:
			return self._queue_sort
		setting_sort = self.get_setting('queue_sort')
		if setting_sort in valid:
			return setting_sort
		return 'default'

	# ##################################################################################################################

	def _get_queue_sort_label(self, sort_mode):
		for key, label in self.QUEUE_SORT_OPTIONS:
			if key == sort_mode:
				return self._(label)
		return self._('Queue order')

	# ##################################################################################################################

	def _get_queue_items(self, allow_cache=False):
		now = time()
		if allow_cache and self._queue_cache is not None and (now - self._queue_cache[0]) < self.SEARCH_CACHE_TTL:
			return self._queue_cache[1]
		items = self.webshare.get_all_queue(max_items=self.SEARCH_FETCH_LIMIT)
		self._queue_cache = (now, items)
		return items

	# ##################################################################################################################

	def _apply_queue_sort(self, items, sort_mode):
		if sort_mode == 'largest':
			return sorted(items, key=lambda i: int(i.get('size') or 0), reverse=True)
		if sort_mode == 'smallest':
			return sorted(items, key=lambda i: int(i.get('size') or 0))
		if sort_mode == 'name_asc':
			return sort_items_by_title(items, reverse=False)
		if sort_mode == 'name_desc':
			return sort_items_by_title(items, reverse=True)
		return items

	# ##################################################################################################################

	def select_queue_sort(self):
		current = self._get_queue_sort()
		choices = [self._(label) for _, label in self.QUEUE_SORT_OPTIONS]
		current_idx = 0
		for idx, (key, _) in enumerate(self.QUEUE_SORT_OPTIONS):
			if key == current:
				current_idx = idx
				break
		idx = self.get_list_input(choices, title=self._("Sort results"), selection=current_idx)
		if idx is None or idx < 0 or idx >= len(self.QUEUE_SORT_OPTIONS):
			raise AddonSilentExitException()
		self._queue_sort = self.QUEUE_SORT_OPTIONS[idx][0]
		self._queue_use_cache_once = True
		self.refresh_screen()

	# ##################################################################################################################

	def _render_queue_video_items(self, items):
		for item in items:
			menu = self.create_ctx_menu()
			menu.add_menu_item(self._("Remove from my download list"), cmd=self.remove_from_queue, ident=item['ident'])
			info_labels = self._build_video_info_labels(item)
			self.add_video(item['title'] + _I(' [' + self.convert_size(item['size']) + ']'), item['img'], info_labels=info_labels, menu=menu, cmd=self.resolve, video_title=item['title'], video_id=item['ident'], item=item)

	# ##################################################################################################################

	def list_queue_alpha_bucket(self, letter, page=0):
		all_items = self._get_queue_items(allow_cache=True)
		bucket_items = []
		for grp_letter, grp_items in group_items_alphabetically(all_items):
			if grp_letter == letter:
				bucket_items = grp_items
				break

		page_size = self.webshare.page_limit
		start = page * page_size
		end = start + page_size
		self._render_queue_video_items(bucket_items[start:end])

		if end < len(bucket_items):
			total_pages = (len(bucket_items) + page_size - 1) // page_size
			self.add_next(cmd=self.list_queue_alpha_bucket, page_info=(page + 2, total_pages), letter=letter, page=page + 1)

	# ##################################################################################################################

	def list_queue(self, page=0):
		use_cache = (page > 0)
		if page == 0 and self._queue_use_cache_once:
			use_cache = True
			self._queue_use_cache_once = False

		all_items = self._get_queue_items(allow_cache=use_cache)
		sort_mode = self._get_queue_sort()

		if page == 0 and all_items:
			sort_title = _B(self._("[Sort: {mode}]").format(mode=self._get_queue_sort_label(sort_mode)))
			self.add_dir(sort_title, cmd=self.select_queue_sort)

		if sort_mode == 'alpha':
			for letter, bucket_items in group_items_alphabetically(all_items):
				self.add_dir('%s (%d)' % (letter, len(bucket_items)), cmd=self.list_queue_alpha_bucket, letter=letter, page=0)
			return

		display_items = self._apply_queue_sort(all_items, sort_mode)
		page_size = self.webshare.page_limit
		start = page * page_size
		end = start + page_size
		self._render_queue_video_items(display_items[start:end])

		if end < len(display_items):
			total_pages = (len(display_items) + page_size - 1) // page_size
			self.add_next(cmd=self.list_queue, page_info=(page + 2, total_pages), page=page + 1)

	# ##################################################################################################################

	def add_to_queue(self, ident):
		self.webshare.queue_file(ident)
		self._queue_cache = None
		self._queue_use_cache_once = False
		self.show_info(self._("Item added to my download list"))

	# ##################################################################################################################

	def remove_from_queue(self, ident):
		self.webshare.dequeue_file(ident)
		self._queue_cache = None
		self._queue_use_cache_once = False
		self.refresh_screen()

	# ##################################################################################################################

	def _format_video_info_dict(self, info):
		ret = {}
		plot = format_detailed_info_plot(info, translate_fn=self._, size_formatter=self.convert_size)
		if plot:
			ret['plot'] = plot
			ret['short_plot'] = plot
		dur = info.get('d')
		if dur:
			try:
				ret['duration'] = int(dur)
			except Exception:
				pass
		try:
			vp = int(info.get('vp') or 0)
			vn = int(info.get('vn') or 0)
			if vp > 0 or vn > 0:
				ret['rating'] = '+%d/-%d' % (vp, vn)
		except Exception:
			pass
		if info.get('img'):
			ret['img'] = info['img']
		return ret

	# ##################################################################################################################

	def _lazy_load_video_info(self, ident, fallback_item=None):
		cached = self._detail_cache.get(ident)
		if cached is not None:
			return self._format_video_info_dict(cached)
		try:
			xml = self.webshare.get_file_info_xml(ident)
			details = extract_detailed_file_info(ident, xml, fallback_item=fallback_item)
			if len(self._detail_cache) >= 200:
				self._detail_cache.clear()
			self._detail_cache[ident] = details
			return self._format_video_info_dict(details)
		except Exception:
			self.log_debug("Lazy file_info failed for %s" % ident)
			return self._format_video_info_dict(fallback_item or {})

	# ##################################################################################################################

	def _build_video_info_labels(self, item, prefilled_meta=None):
		ident = item.get('ident') or item.get('id')
		if ident and ident in self._detail_cache:
			return self._format_video_info_dict(self._detail_cache[ident])

		base = {}
		if prefilled_meta:
			base.update(prefilled_meta)
		if not base.get('s') and item.get('size'):
			base['s'] = item['size']
		if not base.get('fmt') and item.get('type'):
			base['fmt'] = item['type']
		if not base.get('vp') and item.get('vp'):
			base['vp'] = item['vp']
		if not base.get('vn') and item.get('vn'):
			base['vn'] = item['vn']

		initial = self._format_video_info_dict(base)
		if not ident:
			return initial
		return (initial, partial(self._lazy_load_video_info, ident=ident, fallback_item=base))

	# ##################################################################################################################
