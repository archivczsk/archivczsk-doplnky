# -*- coding: utf-8 -*-
from tools_archivczsk import ArchivCZSKContentProvider
from .provider import SkTContentProvider

# #################################################################################################

def main(addon):
	return ArchivCZSKContentProvider(SkTContentProvider, addon)
