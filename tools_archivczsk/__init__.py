import sys

class SafeDict(object):
	def __init__(self, data):
		# Ensure the underlying data is a dictionary or None
		self._data = data if isinstance(data, dict) else None

	def get(self, key, default=None):
		# If the current level is not a dict, immediately return the default wrap
		if self._data is None:
			return SafeDict(default)

		value = self._data.get(key)

		# Treat None values exactly like missing keys
		if value is None:
			return SafeDict(default)

		# If the value is a nested dict, wrap it to allow further chaining
		if isinstance(value, dict):
			return SafeDict(value)

		# Return the actual leaf value if it is not a dictionary
		return value

	def unwrap(self):
		"""Returns the raw underlying data."""
		return self._data

	def __repr__(self):
		return "SafeDict({})".format(self._data)


"""Select host-specific ArchivCZSK interfaces."""
if 'conaar.host' in sys.modules:
	from conaar.host import ArchivCZSK, client, stbinfo, auto_used_player2stype
	from conaar.httpserver import AddonHttpRequestHandler
else:
	from Plugins.Extensions.archivCZSK.engine import client
	from Plugins.Extensions.archivCZSK.archivczsk import ArchivCZSK
	from Plugins.Extensions.archivCZSK.engine.httpserver import AddonHttpRequestHandler
	from Plugins.Extensions.archivCZSK.engine.tools.stbinfo import stbinfo
	from Plugins.Extensions.archivCZSK.engine.player.info import auto_used_player2stype


def ArchivCZSKContentProvider(*args, **kwargs):
	if 'conaar.host' in sys.modules:
		from .contentprovider.conaar_provider import ConaarContentProvider
		return ConaarContentProvider(*args, **kwargs)
	from .contentprovider.archivczsk_provider import ArchivCZSKContentProvider as CoreContentProvider
	return CoreContentProvider(*args, **kwargs)

from .player.installer import run_exteplayer3_check_service
run_exteplayer3_check_service()
