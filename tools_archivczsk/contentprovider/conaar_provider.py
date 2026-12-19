# -*- coding: utf-8 -*-
"""Bridge CommonContentProvider to the conaar console host."""
import inspect
from collections import OrderedDict

from .exception import (AddonErrorException, AddonInfoException, AddonWarningException,
                        AddonSilentExitException, LoginException)
from .provider import InfoLabels
from ..string_utils import _B, strip_accents
from ..six import string_types


class ContextMenu(object):
	def __init__(self, bridge):
		self.bridge = bridge
		self.menu = OrderedDict()

	def add_menu_item(self, *args, **kwargs):
		self.bridge.add_menu_item(self.menu, *args, **kwargs)

	def add_media_menu_item(self, *args, **kwargs):
		self.bridge.add_media_menu_item(self.menu, *args, **kwargs)


class Playlist(object):
	def __init__(self, bridge, item):
		self.bridge = bridge
		self.item = item

	def add_play(self, *args, **kwargs):
		self.item['items'].append(self.bridge.make_play(*args, **kwargs))

	def add_video(self, *args, **kwargs):
		self.item['items'].append(self.bridge.make_video(*args, **kwargs))


class ConaarContentProvider(object):
	def __init__(self, provider, addon, http_cls=None, *args, **kwargs):
		self.addon = addon
		self.host = addon.host
		self.items = []
		self.playlist = []
		self.params = {}
		self.http_handler = None
		self.logged_in = False
		self.initialised = False
		if inspect.isclass(provider):
			original = provider.__dict__.get('__new__')
			def create(cls, *new_args, **new_kwargs):
				instance = object.__new__(cls)
				self.set_provider_interface(instance)
				return instance
			provider.__new__ = staticmethod(create)
			try:
				self.provider = provider(*args, **kwargs)
			finally:
				if original is None:
					delattr(provider, '__new__')
				else:
					provider.__new__ = original
		else:
			self.provider = provider
			self.set_provider_interface(provider)
		if http_cls is not None:
			self.http_handler = http_cls(self.provider, addon)
			self.host.server.register(self.http_handler)
		for name in ('login_settings_names', 'login_optional_settings_names'):
			names = getattr(self.provider, name, ())
			if names:
				self.addon.add_setting_change_notifier(names, self.login_data_changed)
		self.login(True)

	def login_data_changed(self, name, value):
		self.logged_in = False

	def set_provider_interface(self, provider):
		provider.name = self.addon.name
		for name in ('add_dir', 'add_search_dir', 'add_next', 'add_video', 'add_play',
		             'add_playlist', 'sort_content_items', 'create_ctx_menu', 'add_menu_item',
		             'add_media_menu_item', 'show_info', 'show_warning', 'show_error',
		             'get_yes_no_input', 'get_list_input', 'get_text_input', 'refresh_screen',
		             'exit_screen', 'reload_screen', 'get_profile_info', 'get_addon_id',
		             'get_http_handler', 'update_content', 'check_for_abort', 'update_last_command',
		             'is_supporter', 'open_simple_config',
		             'call_another_addon', 'open_donate_dialog'):
			setattr(provider, name, getattr(self, name))
		provider._ = self.addon.get_localized_string
		provider.get_lang_code = self.addon.get_lang_code
		provider.get_addon_version = lambda: self.addon.version
		provider.get_engine_version = lambda: 'conaar'
		provider.get_parental_settings = self.unsupported
		provider.settings = self.addon.settings
		provider.data_dir = self.addon.get_info('data_path')
		provider.bgservice = self.addon.bgservice
		provider.http_endpoint = self.host.server.endpoint(self.addon.id)
		provider.http_endpoint_rel = self.host.server.endpoint(self.addon.id, relative=True)
		provider.log_debug = self.host.log.debug
		provider.log_info = self.host.log.info
		provider.log_error = self.host.log.error
		provider.log_exception = self.log_exception

	def log_exception(self):
		# addons call log_exception() without arguments, but Logger.exception() requires a message
		self.host.log.exception('Exception caught')

	def unsupported(self, *args, **kwargs):
		raise AddonErrorException('This host feature is not supported by conaar')

	def login(self, silent):
		for name in getattr(self.provider, 'login_settings_names', ()):
			if not self.addon.get_setting(name):
				self.logged_in = False
				return False
		try:
			self.logged_in = self.provider.login(silent) is True
		except LoginException as error:
			self.logged_in = False
			if not silent:
				self.host.message('Login failed: {}'.format(error))
		if self.logged_in and not self.initialised:
			self.provider.initialised()
			self.initialised = True
		return self.logged_in

	def run(self, session, params, silent=False, allow_retry=True):
		self.items = []
		self.playlist = []
		self.params = params
		if not self.logged_in and not self.login(silent):
			raise AddonErrorException('Login failed or required settings are missing')
		self.provider.silent_mode = silent
		try:
			if not params:
				self.provider.root()
			else:
				action = params.get('CP_action')
				if not callable(action):
					raise AddonErrorException('Unsupported addon action')
				action(**params.get('CP_args', {}))
			if len(self.playlist) == 1:
				self.items.append(self.playlist[0])
			elif self.playlist:
				title = self.playlist[0]['title']
				for index, item in enumerate(self.playlist, 1):
					prefix = '[%d] ' % index
					info = item['info']
					if not callable(info):
						for key in ('quality', 'bandwidth', 'vcodec', 'acodec', 'lang'):
							if key in info:
								if key == 'bandwidth':
									if int(info[key]) > 100:
										prefix += '[%.1f MBit/s] ' % (float(info[key]) / 1000000)
								else:
									prefix += '[%s] ' % info[key]
						info['title'] = info.get('title', item['title'])
					item['title'] = prefix + item['title']
				self.items.append(self._item('playlist', title,
				                             items=self.playlist, variant=True))
		except LoginException:
			self.logged_in = False
			if allow_retry:
				return self.run(session, params, silent, False)
			raise
		except AddonSilentExitException:
			return None
		return self.items

	def action(self, cmd, **kwargs):
		return {'CP_action': cmd, 'CP_args': kwargs}

	def update_last_command(self, cmd, **kwargs):
		self.params.update(self.action(cmd, **kwargs))

	def _item(self, kind, title, img=None, info_labels=None, menu=None, **extra):
		if isinstance(title, InfoLabels):
			img = img or title.img
			info_labels = info_labels or title
			title = title.format_title()
		if isinstance(info_labels, string_types):
			info_labels = {'plot': info_labels}
		if not isinstance(menu, dict):
			menu = menu.menu if menu else {}
		item = {'kind': kind, 'title': title, 'image': img, 'info': info_labels or {}, 'menu': menu}
		item.update(extra)
		return item

	def add_dir(self, title, img=None, info_labels=None, menu=None, data_item=None, trakt_item=None, cmd=None, **kwargs):
		self.items.append(self._item('dir', title, img, info_labels, menu, action=self.action(cmd, **kwargs)))

	def add_search_dir(self, title=None, search_id=None, img=None, info_labels=None, save_history=True):
		self.add_dir(title or _B('Search'), img, info_labels, cmd=self.search_prompt, search_id=search_id)

	def search_prompt(self, search_id=None):
		keyword = self.get_text_input('Search')
		if keyword:
			self.provider.search(keyword, search_id)
		else:
			raise AddonSilentExitException()

	def add_next(self, cmd, page_info=None, **kwargs):
		title = 'Next'
		if page_info is not None:
			title += ' ({})'.format('/'.join(map(str, page_info)) if isinstance(page_info, (tuple, list)) else page_info)
		self.add_dir(title, cmd=cmd, **kwargs)

	def make_video(self, title, img=None, info_labels=None, menu=None, data_item=None, trakt_item=None, download=True, cmd=None, **kwargs):
		if cmd is not None and not callable(cmd):
			kwargs = dict(title=title, urls=cmd, info_labels=info_labels, **kwargs)
			cmd = self.auto_play
		return self._item('video', title, img, info_labels, menu, action=self.action(cmd, **kwargs))

	def add_video(self, *args, **kwargs):
		self.items.append(self.make_video(*args, **kwargs))

	def auto_play(self, title, urls, info_labels=None, **kwargs):
		for value in urls if isinstance(urls, list) else [urls]:
			if isinstance(value, dict):
				self.add_play(title, value['url'], info_labels=value, **kwargs)
			else:
				self.add_play(title, value, info_labels=info_labels, **kwargs)

	def make_play(self, title, url, info_labels=None, data_item=None, trakt_item=None, subs=None, settings=None, live=False, download=True, **kwargs):
		return self._item('play', title, info_labels=info_labels, url=url, subtitles=subs,
		                  settings=settings, live=live, data=data_item, download=download)

	def add_play(self, *args, **kwargs):
		autogen = kwargs.pop('playlist_autogen', True)
		item = self.make_play(*args, **kwargs)
		(self.playlist if autogen else self.items).append(item)

	def add_playlist(self, title, variant=False):
		item = self._item('playlist', title, items=[], variant=variant)
		self.items.append(item)
		return Playlist(self, item)

	def sort_content_items(self, reverse=False, use_diacritics=True, ignore_case=False):
		def key(item):
			title = item['title'].lower() if ignore_case else item['title']
			return title if use_diacritics else strip_accents(title)
		self.items.sort(key=key, reverse=reverse)

	def create_ctx_menu(self):
		return ContextMenu(self)

	def add_menu_item(self, menu, title, cmd=None, **kwargs):
		menu[title] = self.action(cmd, **kwargs)

	def add_media_menu_item(self, menu, title, cmd=None, **kwargs):
		menu[title] = [None, self.action(cmd, **kwargs), True]

	def show_error(self, msg, noexit=False, timeout=0):
		if noexit:
			return self.host.message(msg)
		raise AddonErrorException(msg)

	def show_warning(self, msg, noexit=False, timeout=0):
		if noexit:
			return self.host.message(msg)
		raise AddonWarningException(msg)

	def show_info(self, msg, noexit=False, timeout=0):
		if noexit:
			return self.host.message(msg)
		raise AddonInfoException(msg)

	def get_yes_no_input(self, msg):
		return self.host.yes_no(msg)

	def get_list_input(self, lst, title='', selection=0):
		return self.host.select(lst, title, selection)

	def get_text_input(self, title, text='', input_type='text'):
		return self.host.text(title, text, input_type)

	def refresh_screen(self, parent=False):
		self.host.refresh(parent)

	def reload_screen(self):
		self.host.refresh(False)

	def update_content(self):
		self.host.refresh(False)

	def exit_screen(self):
		raise AddonSilentExitException()

	def get_profile_info(self):
		return None

	def get_addon_id(self, short=False):
		return self.addon.id[13:] if short and self.addon.id.startswith('plugin.video.') else self.addon.id

	def get_http_handler(self):
		if self.http_handler is None:
			raise AddonErrorException('Addon HTTP handler is not available')
		return self.http_handler

	def check_for_abort(self):
		return False

	def is_supporter(self):
		return True

	open_simple_config = unsupported
	call_another_addon = unsupported
	open_donate_dialog = unsupported

	def shutdown(self):
		if hasattr(self.provider, 'shutdown'):
			self.provider.shutdown()
