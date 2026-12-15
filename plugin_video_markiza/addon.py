# -*- coding: utf-8 -*-
from tools_archivczsk import ArchivCZSKContentProvider
from tools_archivczsk.http_handler.hls import HlsHTTPRequestHandler
from .provider import MarkizaContentProvider

# #################################################################################################

def main(addon):
	return ArchivCZSKContentProvider(MarkizaContentProvider, addon, http_cls=HlsHTTPRequestHandler)
