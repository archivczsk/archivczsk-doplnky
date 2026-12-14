# -*- coding: utf-8 -*-

import base64
import os
from .cdm import cdm, deviceconfig
from Plugins.Extensions.archivCZSK.engine import client
from Plugins.Extensions.archivCZSK.archivczsk import ArchivCZSK
from ..pssh import parse_cenc_init, cenc_init

DATA_PATH = ArchivCZSK.get_addon('tools.cenc').get_info('data_path')

class DummyLogger(object):
	def debug(*args, **kwargs):
		pass

	def info(*args, **kwargs):
		pass

	def error(*args, **kwargs):
		pass

	def warning(*args, **kwargs):
		pass

class WvDecrypt(object):
	WV_SYSTEM_ID = b"\xed\xef\x8b\xa9y\xd6J\xce\xa3\xc8'\xdc\xd5\x1d!\xed"

	__instance = None

	@staticmethod
	def get_instance():
		if WvDecrypt.__instance == None:
			WvDecrypt.__instance = WvDecrypt(os.path.isfile('/tmp/archivczsk_enable_devel_logs'))

		return WvDecrypt.__instance

	def __init__(self, enable_logging=False):
		if enable_logging:
			self.cdm = cdm.Cdm(client.log)
		else:
			self.cdm = cdm.Cdm(DummyLogger())

		self.device_config = deviceconfig.DeviceConfig()

		try:
			wv_device_name = os.path.join(DATA_PATH, list(sorted(filter(lambda x: x.endswith('.wvd'), next(os.walk(DATA_PATH))[2])))[0])
		except:
			wv_device_name = None

		try:
			if os.path.isfile(wv_device_name) and self.device_config.load_custom_device(wv_device_name):
				client.log.info("[WV] Loaded custom CDM device from file: %s" % os.path.basename(wv_device_name))
			else:
				client.log.info("[WV] Using build in CDM device")
		except Exception as e:
			client.log.error("[WV] Failed to open custom CDM device: %s - using build in CDM device as backup" % str(e))


	def check_pssh(self, pssh_b64):
		pssh = base64.b64decode(pssh_b64)
		if not pssh[12:28] == self.WV_SYSTEM_ID:
			new_pssh = bytearray([0, 0, 0])
			new_pssh.append(32 + len(pssh))
			new_pssh[4:] = bytearray(b'pssh')
			new_pssh[8:] = [0, 0, 0, 0]
			new_pssh[13:] = self.WV_SYSTEM_ID
			new_pssh[29:] = [0, 0, 0, 0]
			new_pssh[31] = len(pssh)
			new_pssh[32:] = pssh
			return base64.b64encode(new_pssh)
		else:
			return pssh_b64

	def convert_pssh_to_v0(self, pssh_b64):
		uuid, version, data, kids = parse_cenc_init(pssh_b64)

		if version == 1:
			return cenc_init(data, uuid)
		else:
			return pssh_b64

	def get_content_keys(self, pssh, lic_cbk, service_cert_cbk=None):
		session = self.cdm.open_session(self.convert_pssh_to_v0(self.check_pssh(pssh)), self.device_config)
		if service_cert_cbk:
			self.cdm.set_service_certificate(session, service_cert_cbk(self.cdm.CERTIFICATE_CHALLENGE))

		lic_response = lic_cbk(self.cdm.get_license_request(session))
		if not lic_response:
			self.cdm.close_session(session)
			return []

		if self.cdm.provide_license(session, lic_response) == 0:
			keys = [key.export() for key in filter(lambda k: k.type == 'CONTENT', self.cdm.get_keys(session))]
		else:
			keys = []

		self.cdm.close_session(session)
		return keys
