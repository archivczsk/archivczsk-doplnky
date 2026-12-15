# -*- coding: utf-8 -*-

from tools_archivczsk.http_handler.playlive import PlayliveTVHTTPRequestHandler

# #################################################################################################

class SweetTVHTTPRequestHandler(PlayliveTVHTTPRequestHandler):
	def __init__(self, content_provider, addon ):
		super(SweetTVHTTPRequestHandler, self).__init__(content_provider, addon)
		self.cache_life = 0
