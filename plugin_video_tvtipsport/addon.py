# -*- coding: utf-8 -*-
from tools_archivczsk import ArchivCZSKContentProvider
from .provider import TVTipsportContentProvider

# #################################################################################################

def main(addon):
	return ArchivCZSKContentProvider(TVTipsportContentProvider, addon)
