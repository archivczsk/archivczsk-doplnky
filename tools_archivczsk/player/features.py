# -*- coding: utf-8 -*-
from .. import ArchivCZSK
try:
	from Plugins.Extensions.archivCZSK.engine.player.info import videoPlayerInfo
except:
	class videoPlayerInfo:
		@staticmethod
		def getExteplayer3Features():
			return {}

		@staticmethod
		def getAvailablePlayersRefs():
			return [4097]

		@staticmethod
		def getPlayerNameByStype(player_ref):
			return {4097: "Enigma2 default"}.get(player_ref, "Unknown")

__addon__ = ArchivCZSK.get_addon('tools.archivczsk')

def _(id):
	return __addon__.get_localized_string(id)

class PlayerFeatures(object):
	DATA_LOADED = False
	exteplayer3_features = {}
	exteplayer3_version = None
	exteplayer3_cenc_params_supported = None
	exteplayer3_cenc_supported = None
	ffmpeg_mpd_supported = None
	ffmpeg_cenc_supported = None

	def __init__(self, reload=False):
		if not self.DATA_LOADED or reload:
			self.exteplayer3_features = videoPlayerInfo.getExteplayer3Features()
			self.exteplayer3_version = self.exteplayer3_features.get('version')
			self.exteplayer3_cenc_params_supported = self.exteplayer3_features.get('drmkey', 0) >= 3
			self.exteplayer3_cenc_supported = self.exteplayer3_features.get('drmkey', 0) >= 3
			self.DATA_LOADED = True

	@classmethod
	def request_ffmpeg_mpd_support(cls, content_provider):
		# not needed anymore - exteplayer3 is now installed by default on all supported platforms
		pass

	@classmethod
	def request_exteplayer3_cenc_support(cls, content_provider):
		return cls.request_exteplayer3_version(content_provider, 168)

	@classmethod
	def request_exteplayer3_version(cls, content_provider, req_version):
		# not needed anymore - exteplayer3 is now installed by default on all supported platforms
		pass

	@classmethod
	def check_latest_exteplayer3(cls, content_provider):
		# not needed anymore - exteplayer3 is now installed by default on all supported platforms
		pass

	@classmethod
	def get_available_players(cls):
		ret = {}
		for player_ref in videoPlayerInfo.getAvailablePlayersRefs():
			ret[player_ref] = videoPlayerInfo.getPlayerNameByStype(player_ref)

		return ret

PlayerFeatures()
