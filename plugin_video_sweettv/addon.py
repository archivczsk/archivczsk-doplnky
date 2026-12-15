# -*- coding: utf-8 -*-

from tools_archivczsk import ArchivCZSKContentProvider

from .provider import SweetTVContentProvider
from .httphandler import SweetTVHTTPRequestHandler

# #################################################################################################

def main(addon):
	return ArchivCZSKContentProvider(SweetTVContentProvider, addon, http_cls=SweetTVHTTPRequestHandler)
