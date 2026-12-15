# -*- coding: utf-8 -*-
from tools_archivczsk import ArchivCZSKContentProvider
from .provider import StreamCinemaContentProvider

# #################################################################################################

def main(addon):
	return ArchivCZSKContentProvider(StreamCinemaContentProvider, addon)
