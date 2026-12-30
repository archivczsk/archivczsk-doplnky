# -*- coding: utf-8 -*-
import os, sys
from tools_archivczsk import ArchivCZSKContentProvider
from .mainmenu import MainMenuShortcut

# #################################################################################################

def create_content_provider(addon):
	from .provider import SosacContentProvider
	return ArchivCZSKContentProvider(SosacContentProvider, addon, icons_dir=os.path.join(addon.get_info('path'), 'resources', 'icons'))

# #################################################################################################

class LazyContentProvider(object):
	'''
	Addon is preloaded because of shortcut in main menu, but provider needs network for login. It's created on first use to not slow down start of receiver.
	'''
	def __init__(self, addon):
		self.addon = addon
		self.content_provider = None
		self.main_menu_shortcut = MainMenuShortcut(addon)

	def __getattr__(self, name):
		# called only for attributes not found here - run, run_silent, run_shortcut, search, stats, ...
		if name.startswith('__') or 'main_menu_shortcut' not in self.__dict__:
			raise AttributeError(name)

		if self.content_provider is None:
			self.content_provider = create_content_provider(self.addon)

		return getattr(self.content_provider, name)

	def shutdown(self):
		self.main_menu_shortcut.shutdown()
		if self.content_provider is not None:
			self.content_provider.shutdown()

# #################################################################################################

def main(addon):
	if 'conaar.host' in sys.modules:
		# there is no main menu of Enigma2
		return create_content_provider(addon)

	return LazyContentProvider(addon)
