# -*- coding: utf-8 -*-
from tools_archivczsk import ArchivCZSKContentProvider
from .provider import PdcTvContentProvider

# #################################################################################################

def main(addon):
	return ArchivCZSKContentProvider(PdcTvContentProvider, addon)
