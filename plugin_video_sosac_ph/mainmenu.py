# -*- coding: utf-8 -*-
#
# Optional shortcut to "Now on TV" in main menu of Enigma2. Everything here is called from the main thread, so it must be fast.

import traceback

SETTING_NAME = 'now-in-main-menu'
SHORTCUT_NAME = 'now_playing'
MENU_KEY = 'sosac_now_playing'
MAX_TITLE_LEN = 42

# ##################################################################################################################

def shorten(title, limit=MAX_TITLE_LEN):
	return title if len(title) <= limit else title[:limit - 1].rstrip(u' ,.-:') + u'…'

# ##################################################################################################################

def get_menu_weight(sort_order, sort_weight):
	'''
	Returns weight that places shortcut directly after ArchivCZSK. OpenATV remembers order of menu items, so default weight is not enough there.
	'''
	try:
		if sort_order == 'user':
			return int(sort_weight['mainmenu']['submenu']['ArchivCZSK']['sort']) + 1
	except (KeyError, TypeError, ValueError):
		pass

	# ArchivCZSK uses 32
	return 33

# ##################################################################################################################

class MainMenuShortcut(object):
	def __init__(self, addon):
		self.addon = addon
		self.descriptor = None
		self.close_timer = None
		addon.add_setting_change_notifier(SETTING_NAME, self.update)
		self.update()

	# ##################################################################################################################

	def update(self, *args):
		if self.addon.get_setting(SETTING_NAME):
			self.install()
		else:
			self.uninstall()

	# ##################################################################################################################

	def install(self):
		if self.descriptor:
			return

		from Components.PluginComponent import plugins
		from Plugins.Plugin import PluginDescriptor

		name = self.to_str(self.addon.get_localized_string("Now on TV"))
		self.descriptor = PluginDescriptor(name, description=name, where=PluginDescriptor.WHERE_MENU, fnc=self.menu, needsRestart=False)
		plugins.addPlugin(self.descriptor)

	# ##################################################################################################################

	def uninstall(self):
		if not self.descriptor:
			return

		from Components.PluginComponent import plugins
		plugins.removePlugin(self.descriptor)
		self.descriptor = None

	# ##################################################################################################################

	def shutdown(self):
		'''
		Enigma2 calls this while it goes through the list of plugins and removes them one by one. It would crash on descriptor that is already removed,
		so it's removed later from the main loop. The loop doesn't run anymore when enigma2 is closing, so then only enigma2 removes it.
		'''
		if not self.descriptor:
			return

		from twisted.internet import reactor
		from Components.PluginComponent import plugins
		reactor.callLater(0, plugins.removePlugin, self.descriptor)
		self.descriptor = None

	# ##################################################################################################################

	def to_str(self, s):
		# python 2 images need utf-8 encoded bytes
		return s if isinstance(s, str) else s.encode('utf-8')

	# ##################################################################################################################

	def get_title(self):
		title = self.addon.get_localized_string("Now on TV")
		if isinstance(title, bytes):
			title = title.decode('utf-8')

		try:
			from Screens.InfoBar import InfoBar
			from .nowplaying import get_current_event

			event = get_current_event(InfoBar.instance.session) if InfoBar.instance else None
			if event and event['title']:
				title = u'%s: %s' % (title, event['title'])
		except Exception:
			traceback.print_exc()

		return self.to_str(shorten(title))

	# ##################################################################################################################

	def menu(self, menuid, **kwargs):
		# exception raised here would break the whole main menu
		try:
			if menuid != 'mainmenu' or not self.addon.is_enabled():
				return []

			from Components.config import config
			usage = config.usage
			sort_order = usage.menuSortOrder.value if hasattr(usage, 'menuSortOrder') else None
			sort_weight = usage.menu_sort_weight.value if hasattr(usage, 'menu_sort_weight') else None

			return [(self.get_title(), self.open, MENU_KEY, get_menu_weight(sort_order, sort_weight), True)]
		except Exception:
			traceback.print_exc()
			return []

	# ##################################################################################################################

	def open(self, session, close_menu=None, **kwargs):
		from Plugins.Extensions.archivCZSK.archivczsk import ArchivCZSK

		if ArchivCZSK.reload_needed():
			# new version of ArchivCZSK is installed, but it's not loaded yet
			from Plugins.Extensions.archivCZSK.plugin import main
			return main(session, autorun_addon=self.addon.id)

		from Plugins.Extensions.archivCZSK.client.shortcut import ArchivCZSKShortcut, searchClose

		def closed():
			searchClose()
			self.close_menu_later(session, close_menu)

		shortcut = ArchivCZSKShortcut.getInstance(session, closed)
		if shortcut:
			shortcut.run_shortcut(self.addon, SHORTCUT_NAME, {})
			self.set_status(shortcut)

	# ##################################################################################################################

	def set_status(self, shortcut):
		# default text contains internal name of the shortcut
		try:
			if shortcut.status_dialog:
				shortcut.status_dialog.setTitle(self.to_str(self.addon.get_localized_string("Now on TV")))
				shortcut.status_dialog.set_status(self.addon.get_localized_string("Searching for current program ..."))
		except Exception:
			traceback.print_exc()

	# ##################################################################################################################

	def close_menu_later(self, session, close_menu):
		# screen with status is still being closed, so menu can be closed only when it becomes active again
		menu = getattr(close_menu, '__self__', None)
		if menu is None:
			return

		from Plugins.Extensions.archivCZSK.compat import eCompatTimer
		tries = [20]

		def check():
			tries[0] -= 1
			if session.current_dialog is menu and session.in_exec:
				self.close_timer.stop()
				close_menu()
			elif tries[0] <= 0:
				self.close_timer.stop()

		self.close_timer = eCompatTimer(check)
		self.close_timer.start(100)
