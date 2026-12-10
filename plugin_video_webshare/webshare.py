# -*- coding: utf-8 -*-
from tools_xbmc.tools.md5crypt import md5crypt
from tools_archivczsk.contentprovider.exception import AddonErrorException, LoginException
import xml.etree.ElementTree as ET
from hashlib import md5, sha1
import traceback
from datetime import datetime
from time import time, mktime

# #################################################################################################

class ResolveException(Exception):
	pass

class WebshareLoginFail(LoginException):
	pass

class WebshareApiError(AddonErrorException):
	pass

# #################################################################################################

def _to_native_str(text):
	# Python 2: translated texts are UTF-8 str while XML values may be unicode - mixing them
	# raises UnicodeDecodeError, so always return native str (UTF-8 bytes on py2, str on py3)
	if text is None:
		return ''
	if bytes is str:
		if not isinstance(text, str):
			try:
				return text.encode('utf-8')
			except Exception:
				return str(text)
		return text
	if isinstance(text, bytes):
		return text.decode('utf-8', 'ignore')
	return str(text)


def _join_error(prefix, msg):
	return _to_native_str(prefix) + ': ' + _to_native_str(msg)

# #################################################################################################

class Webshare(object):
	BASE_URL = 'https://webshare.cz'

	def __init__(self, content_provider):
		self.cp = content_provider
		self.page_limit = 100
		self.device_id = "123456"
		self.login_data = {}
		self.bg_task_id = None
		self.cleanup_idents = {}
		self.req_session = self.cp.get_requests_session()
		self.load_login_data()

	# #################################################################################################

	def load_login_data(self):
		self.login_data = self.cp.load_cached_data('login')
		self.login_data['load_time'] = 0 # this will force reload of user data

	# #################################################################################################

	def save_login_data(self):
		self.cp.save_cached_data('login', self.login_data)

	# #################################################################################################

	@staticmethod
	def get_password_hash(password, salt):
		return sha1(md5crypt(password.encode('utf-8'), salt.encode('utf-8'))).hexdigest()

	# #################################################################################################

	def login(self):
		username = self.cp.get_setting('username')
		password = self.cp.get_setting('password')

		if not username or not password:
			self.cp.log_info("Webshare login data not provided - continuing with free account")
			return False

		try:
			xml = self.call_ws_api('salt', { 'username_or_email':username })

			status = xml.find('status').text
			if status != 'OK':
				raise WebshareLoginFail( xml.find('message').text )

			salt = xml.find('salt').text
			if salt is None:
				salt = ''

			password = self.get_password_hash(password, salt)
			digest = md5(username.encode('utf-8') + b':Webshare:' + password.encode('utf-8')).hexdigest()
			# login
			xml = self.call_ws_api('login', { 'username_or_email':username, 'password':password, 'digest': digest, 'keep_logged_in':1 })

			status = xml.find('status').text
			if status != 'OK':
				raise WebshareLoginFail( xml.find('message').text )

		except WebshareLoginFail as e:
			self.cp.log_error('Webshare login failed:')
			self.cp.log_exception()
			raise

		self.login_data['token'] = xml.find('token').text
		return True

	# #################################################################################################

	def call_ws_api(self, endpoint, data=None):
		if data is None:
			data = {}

		if 'token' in self.login_data:
			data = dict(data)
			data.update({'wst': self.login_data['token']})

		headers = {
			'X-Requested-With':'XMLHttpRequest',
			'Accept':'text/xml; charset=UTF-8',
			'Referer': self.BASE_URL
		}

		url = '{}/api/{}/'.format(self.BASE_URL, endpoint)
		response = self.req_session.post(url, data=data, headers=headers)
#		with open("/tmp/ws_request.txt", "a") as f:
#			f.write("URL: %s\n" % url)
#			f.write("DATA: %s\n" % data)
#			f.write("RESPONSE: %s\n" % response.text)
#			f.write("-----------------------------------\n")

		if response.status_code != 200:
			raise WebshareApiError("Wrong response status code: %d" % response.status_code)

		return ET.fromstring(response.content)

	# #################################################################################################

	def get_expiration(self, subscripted_until ):
		if not subscripted_until:
			return 0

		# 2022-09-14 18:43:29
		try:
			return int(mktime(datetime.strptime(subscripted_until, '%Y-%m-%d %H:%M:%S').timetuple()))
		except OverflowError:
			# temporary workaround for year 2038 problem ...
			subscripted_until = '2037' + subscripted_until[4:]
			return int(mktime(datetime.strptime(subscripted_until, '%Y-%m-%d %H:%M:%S').timetuple()))

	# #################################################################################################

	def get_user_info(self):
		try:
			xml = self.call_ws_api('user_data')
		except Exception as e:
			self.cp.log_error('Webshare get user info failed')
			self.cp.log_exception()
			raise WebshareApiError( str(e) )

		isVip = xml.find('vip').text
		vipDays = xml.find('vip_days').text
		ident = xml.find('ident').text

		status = xml.find('status').text
		if status != 'OK':
			raise WebshareLoginFail( "%s" % status or self.cp._("Failed to get user informations") )

		vip_days = xml.find('vip_days').text
		if not vip_days:
			vip_days = -1

		subscripted_until = xml.find('vip_until').text
		if not subscripted_until:
			subscripted_until = "1990-01-01 00:00:00"

		self.login_data['load_time'] = int(time())
		self.login_data['days_left'] = int( vip_days )
		self.login_data['expiration'] = self.get_expiration( subscripted_until )
		self.save_login_data()

	# #################################################################################################

	def format_vip_remaining(self, now=None):
		if not self.cp.get_setting('username') or not self.cp.get_setting('password'):
			return ''
		if not self.login_data.get('token'):
			return ''
		if now is None:
			now = int(time())
		remaining = int(self.login_data.get('expiration') or 0) - int(now)
		if remaining <= 0:
			return self.cp._("Expired / Free")
		days = remaining // 86400
		hours = (remaining % 86400) // 3600
		if days == 0 and hours == 0:
			return '< 1h'
		return '%dd %dh' % (days, hours)

	# #################################################################################################

	def update_vip_expiration_setting(self, now=None):
		val = self.format_vip_remaining(now=now)
		try:
			if self.cp.get_setting('vip_expiration') != val:
				self.cp.set_setting('vip_expiration', val)
		except Exception:
			pass
		return val

	# #################################################################################################

	def refresh_login_data(self, try_nr=0):
		try:
			login_checksum = self.cp.get_settings_checksum(('username', 'password',))
			if (self.login_data.get('credentials_ok', True) and 'token' not in self.login_data) or self.login_data.get('checksum', '') != login_checksum:
				# data not loaded from cache - do fresh login
				self.login_data = {}
				if self.login():
					self.login_data["checksum"] = login_checksum

			if 'token' in self.login_data:
				now_ts = int(time())
				exp_ts = int(self.login_data.get('expiration') or 0)
				refresh_ttl = (3600 * 24) if exp_ts > now_ts else 300
				if 'expiration' not in self.login_data or self.login_data.get('load_time', 0) + refresh_ttl < now_ts:
					self.get_user_info()

				if int(time()) > self.login_data['expiration']:
					self.cp.log_info("Webshare subscription expired")

			self.update_vip_expiration_setting()

		except Exception as e:
			if try_nr == 0 and 'token' in self.login_data:
				del self.login_data['token']

				# something failed try once more time with fresh login
				self.refresh_login_data(try_nr+1)
			else:
				self.cp.log_error("Webshare login failed: %s" % str(e))
				self.login_data['credentials_ok'] = False
				self.save_login_data()
				self.update_vip_expiration_setting()
				raise

		return self.login_data.get('days_left', -1)

	# #################################################################################################

	def get_file_password_salt(self, ident):
		xml = self.call_ws_api('file_password_salt', {'ident': ident})

		if xml.find('status').text == 'OK':
			return xml.find('salt').text

		return None

	# #################################################################################################

	def is_logged_in(self):
		if not self.cp.get_setting('username') or not self.cp.get_setting('password'):
			return False

		try:
			self.refresh_login_data()
		except Exception:
			return False

		return bool(self.login_data.get('token'))

	# #################################################################################################

	def check_premium(self):
		if self.login_data.get('checksum') is not None:
			# if there are login data provided, then check valid subscription
			token = self.login_data.get('token')

			if not token:
				raise WebshareLoginFail(self.cp._("Wrong webshare login data provided"))

			if int(time()) > self.login_data.get('expiration', 0):
				raise WebshareLoginFail(self.cp._("Webshare subscription expired.\nWith a free account, only lower-quality videos (up to ~3 Mbps depending on codec) will play and seeking will not work. The addon may also behave unpredictably - some files may fail to play, crash the player, or not display subtitles.\nIf a file does not play, try another player in the addon settings (General > Used player), e.g. gstplayer if your receiver has it."))
		else:
			raise WebshareLoginFail(self.cp._("No webshare login data provided.\nWith a free account, only lower-quality videos (up to ~3 Mbps depending on codec) will play and seeking will not work. The addon may also behave unpredictably - some files may fail to play, crash the player, or not display subtitles.\nIf a file does not play, try another player in the addon settings (General > Used player), e.g. gstplayer if your receiver has it."))

	# #################################################################################################

	def resolve(self, ident):
		self.refresh_login_data()

		request_data = {
			'ident': ident,
			'download_type': 'video_stream',
			'device_uuid': self.device_id
		}

		salt = self.get_file_password_salt(ident)
		if salt:
			raise AddonErrorException(self.cp._('File is password protected'))

		xml = self.call_ws_api('file_link', request_data)

		if xml.find('status').text != 'OK':
			raise ResolveException(self.cp._("Failed to resolve file") + ": %s" % xml.find('message').text)

		if self.cp.get_setting('cleanup_history'):
			self.cleanup_idents[ident] = True

			if self.bg_task_id == None:
				self.bg_task_id = self.cp.bgservice.run_in_loop('CleanupWsHistory', 900, self.cleanup_ws_history)

		return xml.find('link').text

	# #################################################################################################

	def cleanup_ws_history(self):
		if not self.cleanup_idents:
			if self.bg_task_id != None:
				# no idents to remove - stop task from being run
				self.cp.bgservice.run_in_loop_stop(self.bg_task_id)
				self.bg_task_id = None

			return

		xml = self.call_ws_api('history', {'offset' : 0, 'limit': len(self.cleanup_idents) + 2})

		for f in xml.findall('file'):
			ident = f.find('ident').text

			if ident in self.cleanup_idents:
				download_id = f.find('download_id').text
				self.cp.log_debug("Removing item with ident %s and download_id %s from webshare history" % (ident, download_id))
				self.call_ws_api('clear_history', {'ids' : download_id})
				del self.cleanup_idents[ident]

	# #################################################################################################

	def search(self, keyword, category='video', page=0, sort='rating', limit=None):
		self.refresh_login_data()
		eff_limit = int(limit) if limit else self.page_limit

		post_data = {
			'what': keyword,
			'offset': page * eff_limit,
			'limit': eff_limit,
			'category': category
		}
		if sort in ('rating', 'recent', 'largest', 'smallest'):
			post_data['sort'] = sort

		xml = self.call_ws_api('search', post_data )

		if not xml.find('status').text == 'OK':
			self.cp.log_error('Server returned error status, response: %s' % xml.find('message').text)
			return [], False

		result = []
		seen_sizes = set()
		remove_duplicated = self.cp.get_setting('remove_duplicated')

		for file in xml.findall('file'):
			if file.find('password').text == '1':
				continue

			s = int(file.find('size').text)
			if remove_duplicated:
				if s in seen_sizes:
					continue
				seen_sizes.add(s)

			result.append({
				'title': file.find('name').text,
				'ident': file.find('ident').text,
				'size': s,
				'img': file.find('img').text,
				'type': (file.findtext('type') or '').strip(),
				'vp': int(file.findtext('positive_votes') or 0),
				'vn': int(file.findtext('negative_votes') or 0)
			})

		return result, int(xml.find('total').text) > ((page * eff_limit) + len(result))

	# #################################################################################################

	def _parse_queue_files(self, xml):
		result = []
		files = xml.findall('file')
		for f in files:
			if f.findtext('password') == '1':
				continue

			result.append({
				'title': f.findtext('name') or '',
				'ident': f.findtext('ident') or '',
				'size': int(f.findtext('size') or 0),
				'img': f.findtext('img') or '',
				'type': (f.findtext('type') or '').strip(),
				'vp': int(f.findtext('positive_votes') or 0),
				'vn': int(f.findtext('negative_votes') or 0)
			})
		return result, len(files)

	# #################################################################################################

	def get_queue(self, page=0, limit=None):
		self.refresh_login_data()
		eff_limit = int(limit) if limit else self.page_limit

		post_data = {
			'offset': page * eff_limit,
			'limit': eff_limit
		}
		xml = self.call_ws_api('queue', post_data)

		if xml.findtext('status') != 'OK':
			msg = xml.findtext('message') or 'Unknown error'
			self.cp.log_error('Webshare queue failed: %s' % msg)
			raise WebshareApiError(_join_error(self.cp._("Failed to load queue"), msg))

		result, raw_count = self._parse_queue_files(xml)
		total = int(xml.findtext('total') or 0)
		has_next = raw_count > 0 and total > ((page * eff_limit) + raw_count)
		return result, has_next

	# #################################################################################################

	def get_all_queue(self, max_items=1000):
		self.refresh_login_data()
		max_items = int(max_items) if max_items else 1000
		result = []
		offset = 0

		while offset < max_items:
			req_limit = max_items - offset
			xml = self.call_ws_api('queue', {'offset': offset, 'limit': req_limit})

			if xml.findtext('status') != 'OK':
				msg = xml.findtext('message') or 'Unknown error'
				self.cp.log_error('Webshare queue failed: %s' % msg)
				raise WebshareApiError(_join_error(self.cp._("Failed to load queue"), msg))

			batch, raw_count = self._parse_queue_files(xml)
			result.extend(batch)
			total = int(xml.findtext('total') or 0)
			if raw_count <= 0 or (offset + raw_count) >= total:
				break
			offset += raw_count

		return result

	# #################################################################################################

	def queue_file(self, ident):
		self.refresh_login_data()
		xml = self.call_ws_api('queue_file', {'ident': ident})

		if xml.findtext('status') != 'OK':
			msg = xml.findtext('message') or 'Unknown error'
			raise WebshareApiError(_join_error(self.cp._("Failed to add item to queue"), msg))

	# #################################################################################################

	def dequeue_file(self, ident):
		self.refresh_login_data()
		xml = self.call_ws_api('dequeue_file', {'ident': ident})

		if xml.findtext('status') != 'OK':
			msg = xml.findtext('message') or 'Unknown error'
			raise WebshareApiError(_join_error(self.cp._("Failed to remove item from queue"), msg))

	# #################################################################################################

	def get_file_info_xml(self, ident):
		self.refresh_login_data()
		xml = self.call_ws_api('file_info', {'ident': ident})
		if xml.findtext('status') != 'OK':
			msg = xml.findtext('message') or 'Unknown error'
			raise WebshareApiError(_join_error(self.cp._("Failed to load file info"), msg))
		return xml

	# #################################################################################################
