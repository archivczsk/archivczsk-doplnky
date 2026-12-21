# -*- coding: utf-8 -*-
#
# Canal+ (SK/CZ) - on demand library (films, series, documentaries, provider catalogues).
#
# Catalogue: the "hodor" CMS API used by the web application. Every page is a JSON document that
#            links to other pages (URLPage), so the library is browsed generically - the addon
#            does not know the menu in advance.
#            init(passToken) -> URLAuthenticate -> cmsToken + main menu (arborescence) + search page
# Playback:  the "HAPI" consumption API (not the live TV one):
#            1. GET  /conso/playset/unit/<contentId>      -> available variants (PlayReady / Widevine)
#            2. PUT  /conso/view?include=medias,ads       -> media address (routemeup) + license path
#            3. routemeup                                 -> DASH manifest on the same CDN as the archive
#            4. POST /conso/view/<id>/licence             -> PlayReady license (multi key)

import json
import threading
import uuid
from hashlib import md5
from time import time

try:
	from urllib import quote
except ImportError:
	from urllib.parse import quote

HODOR_BASE = 'https://hodor.canalplus.pro/api/v2/canalplusczsk'
HAPI_BASE = 'https://secure-gen-hapi.canal-plus.com'

CMS_TTL = 3 * 3600          # cmsToken and menu are refreshed after this time
PAGE_TTL = 300              # catalogue pages are kept in memory for this time
PAGE_CACHE_SIZE = 12

IMAGE_SIZE = '640x360'
IMAGE_QUALITY = '80'

INIT_TOGGLES = ('alertingV3,promotionCarousel,detailV5,tvodFunnelV5,detailLight,detailV5Sport,'
                'sportCalendarDaily,enableDisplayLanguageSelector,promotionCover,promotionBanner,'
                'showcaseV5,searchTabs')

# what a click on an item opens
TEMPLATES_PAGE = ('landing', 'gabaritList', 'contentGrid', 'showcase', 'mosaic', 'sectionsList')
TEMPLATES_SHOW = ('detailShow', 'detailSeason')
TEMPLATES_UNIT = ('detailPage',)

# descriptions of the listed titles: parallel requests, time limit for one list, cache size
DETAIL_WORKERS = 6
DETAIL_TIME_LIMIT = 12
DETAIL_CACHE_SIZE = 800

DRM_PLAYREADY = 'DRM_MKPC_PLAYREADY_DASH'
# title of a partner service - the server returns only a link to the partner application, no stream
DRM_DEEPLINK = 'DEEPLINK'

# three letter language codes used by some titles -> two letter ones
SUBTITLE_LANGS = {'cze': 'cs', 'ces': 'cs', 'slo': 'sk', 'slk': 'sk', 'eng': 'en', 'pol': 'pl', 'hun': 'hu', 'ger': 'de', 'deu': 'de', 'fre': 'fr', 'fra': 'fr'}


class CanalplusVodError(Exception):
	"""Playback refused for a known reason - .reason is one of: offer, geo, drm, deeplink, unavailable"""
	def __init__(self, reason, message=''):
		Exception.__init__(self, message or reason)
		self.reason = reason


def image_url(url):
	if not url:
		return None
	return url.replace('{resolutionXY}', IMAGE_SIZE).replace('{imageQualityPercentage}', IMAGE_QUALITY)


class CanalplusVod(object):
	def __init__(self, api):
		self.api = api
		self.cp = api.cp
		self.cms_token = None
		self.cms_time = 0
		self.user_headers = {}
		self.menu = []
		self.search_page_url = None
		self.search_url = None
		self._pages = {}
		self._details = {}
		self._lock = threading.RLock()

	# ##############################################################################################################

	def reset(self):
		with self._lock:
			self.cms_token = None
			self.cms_time = 0
			self.user_headers = {}
			self.menu = []
			self.search_page_url = None
			self.search_url = None
			self._pages = {}
			self._details = {}

	def _lang(self):
		loc = self.api._brand()['loc']
		# display language follows the service country
		return ('sk-SK', 'cs-SK,en-SK,sk-SK') if loc == 'sk' else ('cs-CZ', 'cs-CZ,en-CZ,sk-CZ')

	def _device_id(self):
		# stable per sign-in, the same shape as the web application uses
		return '1700000000000-' + md5((self.api.user_key_id or 'canalplus').encode('utf-8')).hexdigest()[:12]

	def _web_headers(self):
		# The catalogue and playback servers sit behind a request filter that refuses anything not
		# looking like the web application ("Unexpected Request", HTTP 403) - the browser fetch
		# headers below are required, a plain user agent is not enough.
		from .canalplus_api import USER_AGENT, WEB_HOST
		return {
			'User-Agent': USER_AGENT,
			'Accept': '*/*',
			'Accept-Encoding': 'gzip, deflate',
			'Accept-Language': 'sk-SK,sk;q=0.9,cs;q=0.8,en;q=0.7' if self.api._brand()['loc'] == 'sk' else 'cs-CZ,cs;q=0.9,sk;q=0.8,en;q=0.7',
			'Origin': WEB_HOST,
			'Referer': WEB_HOST + '/',
			'sec-ch-ua': '"Chromium";v="130", "Google Chrome";v="130", "Not?A_Brand";v="99"',
			'sec-ch-ua-mobile': '?0',
			'sec-ch-ua-platform': '"Windows"',
			'Sec-Fetch-Site': 'cross-site',
			'Sec-Fetch-Mode': 'cors',
			'Sec-Fetch-Dest': 'empty',
		}

	# ##############################################################################################################
	# CMS session

	def ensure_cms(self, force=False):
		"""Signs in to the catalogue: cmsToken, main menu and the search page."""
		with self._lock:
			if not force and self.cms_token and (time() - self.cms_time) < CMS_TTL:
				return

			self.api.ensure_pass_token(force=force)
			brand = self.api._brand()
			lang, langs = self._lang()

			def describe(response):
				# why a request was refused - the API (JSON) or the request filter in front of it
				try:
					body = response.text[:300].replace('\n', ' ')
				except Exception:
					body = ''
				return 'HTTP %d, server: %s, body: %s' % (response.status_code, response.headers.get('Server', '?'), body)

			auth_url = HODOR_BASE + '/authenticate.json/webapp/6.0?featureToggles=showcasev5'
			user_headers = {
				'xx-device-key': 'webapp',
				'xx-operator': 'pc',
				'xx-available-display-languages': langs,
				'xx-display-language': lang,
				'xx-offer-linguistic-region': brand['loc'],
				'xx-activate-alternate': 'true',
				'xx-activate-meta': 'true',
			}

			# init: the request headers of this account (userDetails) and the sign-in address
			headers = self._web_headers()
			headers.update({
				'tokenpass': self.api.pass_token,
				'xx-available-display-languages': langs,
				'xx-display-language': lang,
				'xx-offer-linguistic-region': brand['loc'],
				'xx-profile-id': '0',
			})
			params = {
				'allowedProfiles': 'kids,adult',
				'featureToggles': INIT_TOGGLES,
				'refreshProfiles': 'false',
				'availableDisplayLanguages': langs,
				'availableOfferLinguisticRegions': json.dumps([{'offerLinguisticRegion': brand['loc'], 'defaultDisplayLanguage': lang}], separators=(',', ':')),
				'customerLanguage': lang,
				'displayLanguage': lang,
				'offerLinguisticRegion': brand['loc'],
				'deviceId': self._device_id(),
			}
			try:
				response = self.api.req_session.get('%s/me/%s/init/webapp/6.0' % (HODOR_BASE, brand['zone']), params=params,
				                                    headers=headers, timeout=self.api.request_timeout())
				if response.status_code != 200:
					raise Exception(describe(response))
				init = response.json() or {}
				auth_url = init.get('URLAuthenticate') or auth_url
				for k, v in (init.get('userDetails') or {}).items():
					if k.lower().startswith('xx-') and not isinstance(v, (list, dict)):
						user_headers[k.lower()] = '%s' % v
			except Exception as e:
				self.cp.log_error('Canal+ library: init failed (%s)' % str(e))

			# Sign-in. Without parameters the server returns the public catalogue (menu only, empty pages);
			# the catalogue with content is selected by the channels of the account (pdsNormal), the same
			# way the web does it. The web also sends the package lists of the account, which the pairing
			# by code does not provide - the catalogue works without them, only its "in offer" flags don't.
			query = {
				'offerLocation': brand['loc'],
				'offerZone': brand['zone'],
				'isAuthenticated': '1',
				'isKidsProfile': '0',
				'collectUserData': '1',
				'abTestingPopulation': '0',
				'language': lang.split('-')[0],
			}
			try:
				epg_ids = ','.join('%s' % c.get('EpgId') for c in self.api.channels() if c.get('EpgId'))
			except Exception:
				epg_ids = ''
			if epg_ids:
				query['pdsNormal'] = '[%s]' % epg_ids

			headers = self._web_headers()
			headers.update(user_headers)
			headers['tokenpass'] = self.api.pass_token
			response = self.api.req_session.get(auth_url, params=query, headers=headers, timeout=self.api.request_timeout())
			if response.status_code != 200:
				self.cp.log_error('Canal+ library: sign-in refused (%s)' % describe(response))
				raise Exception('Library is not reachable (HTTP %d)' % response.status_code)
			auth = response.json() or {}
			if not auth.get('token'):
				raise Exception('Library sign-in returned no token')

			# pages are requested with the catalogue rights key only
			user_headers.pop('xx-frkey', None)

			self.cms_token = auth['token']
			self.cms_time = time()
			self.user_headers = user_headers
			self.menu = auth.get('arborescence') or []
			self._pages = {}
			self.search_url = None
			self.search_page_url = None
			for item in auth.get('userMenu') or []:
				click = item.get('onClick') or {}
				if click.get('displayTemplate') == 'search':
					self.search_page_url = click.get('URLPage')
			self.cp.log_info('Canal+ library: catalogue %s..., %d menu entries, %d channels, search %s' % (
				self.cms_token[:6], len(self.menu), epg_ids.count(',') + 1 if epg_ids else 0, 'yes' if self.search_page_url else 'no'))

	def _fix_url(self, url):
		url = (url or '').replace('{cmsToken}', self.cms_token or '').replace('{tokenCMS}', self.cms_token or '')
		if url.startswith('/'):
			url = HODOR_BASE + url
		return url

	def get_json(self, url, cache=True, extra_toggles=None):
		"""Catalogue page (JSON). On an expired cmsToken signs in again once."""
		self.ensure_cms()

		for attempt in (1, 2):
			full = self._fix_url(url)
			if extra_toggles and 'featureToggles=' not in full:
				full += ('&' if '?' in full else '?') + 'featureToggles=' + extra_toggles

			if cache:
				hit = self._pages.get(full)
				if hit and (time() - hit[0]) < PAGE_TTL:
					return hit[1]

			headers = self._web_headers()
			headers.update(self.user_headers)
			if '/me/' in full:
				headers['tokenpass'] = self.api.pass_token

			response = self.api.req_session.get(full, headers=headers, timeout=self.api.request_timeout())
			try:
				data = response.json() or {}
			except Exception:
				data = {}

			code = data.get('code') if isinstance(data, dict) else None
			if (response.status_code in (401, 403) or code in (401, 403)) and attempt == 1:
				old = self.cms_token
				self.ensure_cms(force=True)
				# a link carries the token it was created with
				url = (url or '').replace(old or '\0', self.cms_token)
				continue

			if response.status_code != 200 or not isinstance(data, dict):
				raise Exception('Library page failed (HTTP %d)' % response.status_code)

			redirect = (data.get('redirectTo') or {}).get('URLPage')
			if redirect and attempt == 1 and len(data) == 1:
				url = redirect
				continue

			if cache:
				if len(self._pages) >= PAGE_CACHE_SIZE:
					oldest = min(self._pages, key=lambda k: self._pages[k][0])
					self._pages.pop(oldest, None)
				self._pages[full] = (time(), data)
			return data

	# ##############################################################################################################
	# catalogue

	def get_menu(self):
		"""Main menu entries that lead to on demand content: [{'title', 'url'}]"""
		self.ensure_cms()
		ret = []
		for item in self.menu:
			click = item.get('onClick') or {}
			# the TV guide page is not on demand content (live TV has its own section in the addon)
			path = (click.get('path') or '').rstrip('/')
			if click.get('templateMode') == 'liveTV' or click.get('BOName') == 'Live TV' or 'live-tv' in path or path.endswith('/tv'):
				continue
			if click.get('displayTemplate') in TEMPLATES_PAGE and click.get('URLPage'):
				ret.append({'title': item.get('displayName') or click.get('displayName') or '', 'url': click['URLPage']})
		return ret

	@staticmethod
	def _adult(item):
		for r in item.get('parentalRatings') or []:
			if str(r.get('value')) == '5':
				return True
		return False

	def convert(self, x, adult=False):
		"""Catalogue item -> {'kind': 'dir'|'video', ...} or None for things the addon can't open."""
		click = x.get('onClick') or {}
		tmpl = click.get('displayTemplate')
		url = click.get('URLPage')
		title = (x.get('title') or click.get('displayName') or x.get('altImage') or '').strip()
		if not title:
			return None

		item = {
			'title': title,
			'subtitle': (x.get('subtitle') or '').strip(),
			'img': image_url(x.get('URLImage') or x.get('URLImageOptimizedRegular')),
			'provider': x.get('altLogoChannel') or '',
			# the "in offer" flags are not reliable here (see ensure_cms) - only paid rentals are marked
			'locked': bool(x.get('isTVoD')),
			'adult': adult or self._adult(x),
		}

		if tmpl in TEMPLATES_UNIT and x.get('contentID'):
			# an episode in a row has the series as its title and the episode in the subtitle
			if item['subtitle'][:4].lower() == 'epiz':
				item['title'] = '%s - %s' % (title, item['subtitle'])
			item.update({'kind': 'video', 'content_id': x['contentID'], 'url': url, 'detail': bool(url)})
		elif tmpl in TEMPLATES_SHOW and url:
			item.update({'kind': 'dir', 'url': url, 'detail': True})
		elif tmpl in TEMPLATES_PAGE and url:
			item.update({'kind': 'dir', 'url': url})
		else:
			# live broadcasts, external links, promo tiles...
			return None
		return item

	def list_page(self, url, section=None):
		"""
		Returns (items, next_url). Items are dicts from convert(), plus rows of the page:
		{'kind': 'section', 'title', 'section': id} - listed by calling list_page(url, section=id).
		"""
		data = self.get_json(url)
		items = []
		next_url = None

		def add_contents(contents, adult=False):
			for x in contents or []:
				it = self.convert(x, adult)
				if it:
					items.append(it)

		def paging_next(paging):
			paging = paging or {}
			return paging.get('URLPage') if paging.get('hasNextPage') and not paging.get('doNotIterate') else None

		def strate_url(s):
			return (s.get('paging') or {}).get('URLPage') or s.get('URLPage')

		strates = data.get('strates') or []
		rubriques = data.get('rubriques') or []

		if section is not None:
			kind, idx = section.split(':')
			idx = int(idx)
			if kind == 's' and idx < len(strates):
				s = strates[idx]
				if not s.get('contents') and strate_url(s):
					# the row is loaded separately from its own address
					return self.list_page(strate_url(s))
				add_contents(s.get('contents'), (s.get('title') or '').strip() == '18+')
				next_url = paging_next(s.get('paging'))
			elif kind == 'r' and idx < len(rubriques):
				add_contents(rubriques[idx].get('contents'))
				next_url = paging_next(rubriques[idx].get('paging'))
			return items, next_url

		detail = data.get('detail') or {}

		# series -> seasons
		for season in detail.get('seasons') or []:
			click = season.get('onClick') or {}
			if click.get('URLPage'):
				items.append({'kind': 'dir', 'title': click.get('displayName') or ('%s' % season.get('seasonNumber')),
				              'subtitle': '', 'img': image_url((detail.get('informations') or {}).get('URLImage')),
				              'provider': '', 'locked': False, 'adult': False, 'url': click['URLPage']})

		# season -> episodes
		episodes = data.get('episodes') or {}
		for ep in episodes.get('contents') or []:
			if not ep.get('contentID'):
				continue
			title = ep.get('title') or ''
			if ep.get('subtitle'):
				title += ' - ' + ep['subtitle']
			items.append({'kind': 'video', 'title': title, 'subtitle': ep.get('editorialTitle') or '', 'plot': ep.get('summary') or '',
			              'img': image_url(ep.get('URLImage')), 'provider': ep.get('altLogoChannel') or '',
			              'locked': bool(ep.get('isTVoD')), 'adult': self._adult(ep), 'content_id': ep['contentID']})
		if episodes:
			next_url = paging_next(episodes.get('paging'))

		# a single film opened from a list of pages (person filmography etc.)
		info = detail.get('informations') or {}
		if not items and info.get('contentID') and (data.get('currentPage') or {}).get('displayTemplate') in TEMPLATES_UNIT:
			items.append({'kind': 'video', 'title': info.get('title') or '', 'subtitle': info.get('editorialTitle') or '',
			              'plot': info.get('summary') or '', 'img': image_url(info.get('URLImage')), 'provider': info.get('altLogoChannel') or '',
			              'locked': False, 'adult': self._adult(info), 'content_id': info['contentID']})

		# rows of a landing page
		titled = [(i, s) for i, s in enumerate(strates)
		          if (s.get('title') or '').strip() and (s.get('contents') or (strate_url(s) and '/me/' not in strate_url(s)))]
		if len(titled) == 1 and not rubriques and not items:
			i, s = titled[0]
			add_contents(s.get('contents'), (s.get('title') or '').strip() == '18+')
			next_url = paging_next(s.get('paging'))
		else:
			for i, s in titled:
				items.append({'kind': 'section', 'title': s['title'].strip(), 'section': 's:%d' % i,
				              'adult': s['title'].strip() == '18+', 'count': len(s.get('contents') or [])})

		if not titled and not items:
			# a page made only of tiles without a row title (genres of a theme page)
			for s in strates:
				if s.get('type') in ('contentRow', 'contentGrid'):
					add_contents(s.get('contents'))

		# tabs (category lists, search results)
		for i, r in enumerate(rubriques):
			name = (r.get('displayName') or '').strip()
			if r.get('contents'):
				items.append({'kind': 'section', 'title': name, 'section': 'r:%d' % i, 'adult': False, 'count': len(r['contents'])})
			elif r.get('URLPage') and r.get('displayTemplate') in TEMPLATES_PAGE and name:
				items.append({'kind': 'dir', 'title': name, 'subtitle': '', 'img': None, 'provider': '', 'locked': False,
				              'adult': False, 'url': r['URLPage']})

		# plain grid
		if data.get('contents') and not strates:
			add_contents(data.get('contents'))
			next_url = paging_next(data.get('paging'))

		return items, next_url

	def get_detail(self, url):
		"""Description of a film or series for the info panel - {'plot', 'year'}; never raises."""
		try:
			info = (self.get_json(url, cache=False).get('detail') or {}).get('informations') or {}
			return {'plot': info.get('summary') or '', 'year': info.get('productionYear')}
		except Exception:
			return None

	def load_details(self, items):
		"""Adds descriptions to the films and series of a list. The lists come without them, they are only
		in the title detail, so they are fetched in parallel and cached (a description doesn't change).
		Never raises - what doesn't arrive in time stays without a description and is retried next time."""
		def key_of(it):
			return it['url'].split('?')[0].rsplit('/', 1)[-1]

		todo = [it for it in items if it.get('detail') and not it.get('plot') and key_of(it) not in self._details]
		if todo:
			try:
				# refresh the catalogue sign-in before starting the threads
				self.ensure_cms()
			except Exception:
				return

			lock = threading.Lock()
			queue = list(todo)

			def worker():
				while True:
					with lock:
						if not queue:
							return
						it = queue.pop()
					detail = self.get_detail(it['url'])
					if detail is not None:
						with lock:
							self._details[key_of(it)] = detail

			threads = [threading.Thread(target=worker) for _ in range(min(DETAIL_WORKERS, len(todo)))]
			for t in threads:
				t.daemon = True
				t.start()

			deadline = time() + DETAIL_TIME_LIMIT
			for t in threads:
				t.join(max(0.1, deadline - time()))

			with lock:
				# stop the workers that are still waiting for a turn
				del queue[:]
				if len(self._details) > DETAIL_CACHE_SIZE:
					self._details.clear()

		for it in items:
			if it.get('detail') and not it.get('plot'):
				detail = self._details.get(key_of(it))
				if detail:
					it['plot'] = detail.get('plot') or ''
					it['year'] = detail.get('year')

	def search_address(self, keyword):
		self.ensure_cms()
		if not self.search_url:
			if not self.search_page_url:
				raise Exception('Search is not available')
			page = self.get_json(self.search_page_url, cache=False, extra_toggles='detailLight,searchTabs')
			self.search_url = (page.get('pageParameters') or {}).get('URLSearch')
			if not self.search_url:
				raise Exception('Search address not found')
		url = self.search_url.replace('{searchkey}', quote(keyword.encode('utf-8') if not isinstance(keyword, bytes) else keyword, safe=''))
		return url + ('&' if '?' in url else '?') + 'featureToggles=searchTabs'

	# ##############################################################################################################
	# playback

	def _hapi_headers(self, request_id=False):
		brand = self.api._brand()
		headers = self._web_headers()
		headers.update({
			'Authorization': 'PASS Token="%s"' % self.api.pass_token,
			'XX-DEVICE': 'pc ' + self._device_id(),
			'XX-DOMAIN': brand['zone'],
			'XX-OPERATOR': 'pc',
			'XX-Profile-Id': '0',
			'XX-SERVICE': 'mycanal',
			'XX-OL': brand['loc'],
			'XX-OZ': brand['zone'],
			'XX-API-VERSION': '3.0',
			'XX-SPYRO-VERSION': '3.0',
			'XX-DISTMODES': 'catchup,live,svod,tvod,posttvod,replay',
		})
		if request_id:
			headers['XX-Request-Id'] = '%s-%d-%s' % (self._device_id(), int(time() * 1000), uuid.uuid4().hex[:6])
		return headers

	def _hapi(self, method, path, auth_error=True, **kwargs):
		"""HAPI call; an expired passToken is refreshed once."""
		from .canalplus_api import CanalplusSessionError
		extra = kwargs.pop('headers', None) or {}
		response = None
		for attempt in (1, 2):
			self.api.ensure_pass_token(force=(attempt == 2))
			headers = self._hapi_headers(request_id=(method != 'GET'))
			headers.update(extra)
			response = self.api.req_session.request(method, HAPI_BASE + path, headers=headers,
			                                        timeout=self.api.request_timeout(), **kwargs)
			if response.status_code not in (401, 403):
				break
		if response.status_code in (401, 403):
			self.cp.log_error('HAPI %s refused: HTTP %d, server: %s, body: %s' % (
				path.split('?')[0], response.status_code, response.headers.get('Server', '?'), response.text[:500]))
			if auth_error:
				raise CanalplusSessionError('HAPI HTTP %d' % response.status_code)
		return response

	def get_stream(self, content_id):
		"""Manifest URL and license context for a film or an episode."""
		response = self._hapi('GET', '/conso/playset/unit/' + quote(content_id, safe='_'))
		try:
			playset = response.json() or {}
		except Exception:
			playset = {}

		available = playset.get('available') or []
		variant = None
		for item in available:
			if item.get('drmType') == DRM_PLAYREADY:
				variant = item
				break

		if not variant:
			self.cp.log_error('Playset for %s (HTTP %d): available=%s purchasable=%d geoblocked=%d' % (
				content_id, response.status_code, [a.get('drmType') for a in available],
				len(playset.get('purchasable') or []), len(playset.get('geoblockingUnavailable') or [])))
			if playset.get('geoblockingUnavailable'):
				raise CanalplusVodError('geo')
			if playset.get('purchasable') or playset.get('unpurchasable'):
				raise CanalplusVodError('offer')
			if any(a.get('drmType') == DRM_DEEPLINK for a in available):
				raise CanalplusVodError('deeplink')
			if available:
				raise CanalplusVodError('drm')
			raise CanalplusVodError('unavailable', 'HTTP %d' % response.status_code)

		body = dict(variant)
		body['contentType'] = variant.get('distMode')

		response = self._hapi('PUT', '/conso/view?include=medias,ads', data=json.dumps(body),
		                      headers={'Content-Type': 'application/json; charset=UTF-8'})
		try:
			view = response.json() or {}
		except Exception:
			view = {}

		media = None
		url = None
		for m in view.get('medias') or []:
			for f in m.get('files') or []:
				# 'routemeup' answers with JSON (stream address + session callbacks), 'distribURL' redirects
				# straight to the manifest - the web uses the first one
				if f.get('type') == 'video' and (f.get('routemeup') or f.get('distribURL')):
					media, url = m, (f.get('routemeup') or f.get('distribURL'))
					break
			if media:
				break

		if not media:
			self.cp.log_error('View for %s failed: HTTP %d, response: %s' % (content_id, response.status_code, response.text[:600]))
			raise CanalplusVodError('unavailable', 'view HTTP %d' % response.status_code)

		from .canalplus_api import _strip_bpk_placeholders, USER_AGENT
		response = self.api.req_session.get(url, headers={'User-Agent': USER_AGENT}, timeout=self.api.request_timeout(), allow_redirects=True)
		try:
			routemeup = response.json() or {}
		except Exception:
			routemeup = {}
		src = _strip_bpk_placeholders(((routemeup.get('primary') or {}).get('src')) or '')
		if not src and response.status_code == 200 and '<MPD' in response.text[:2000]:
			# redirected straight to the manifest
			src = _strip_bpk_placeholders(response.url)
		if not src:
			self.cp.log_error('Library stream address failed: HTTP %d, %s, body: %s' % (
				response.status_code, response.headers.get('Content-Type', '?'), response.text[:200].replace('\n', ' ')))
			raise Exception('routemeup returned no stream URL (HTTP %d)' % response.status_code)

		licence = media.get('@licence') or view.get('@licence') or ''
		if licence and 'drmId=' not in licence and media.get('drmId'):
			licence += ('&' if '?' in licence else '?') + 'drmId=' + quote(media['drmId'], safe='')

		callbacks = routemeup.get('callbacks') or {}
		self.cp.log_info('Library stream: %s, quality %s, audio %s' % (
			media.get('distPlatform'), variant.get('quality'), ','.join((media.get('languages') or {}).get('audio') or [])))

		subtitles = self.media_subtitles(media)
		if subtitles:
			self.cp.log_info('Library subtitles: %s' % ','.join(s['lang'] for s in subtitles))

		return {
			'url': src,
			'subtitles': subtitles,
			'keepalive': (callbacks.get('keepalive') or {}).get('url'),
			'teardown': (callbacks.get('teardown') or {}).get('url'),
			'license': {
				'url': HAPI_BASE + licence.split('?')[0],
				'hapi': licence,
			},
		}

	@staticmethod
	def media_subtitles(media):
		"""Subtitle files offered next to the video - [{'lang': 'cs', 'url': ...}].
		The manifest carries the same subtitles as TTML in mp4, which Enigma2 players can't show,
		so the separate text files (SRT, sometimes WebVTT) are used instead - the player loads them itself."""
		result = []
		seen = set()
		for f in (media or {}).get('files') or []:
			if not isinstance(f, dict) or f.get('type') != 'subtitle':
				continue
			url = f.get('distribURL') or ''
			kind = ((f.get('mimeType') or '') + ' ' + url.split('?')[0]).lower()
			if not url.startswith('http') or not ('vtt' in kind or kind.endswith('.srt')):
				continue
			lang = SUBTITLE_LANGS.get((f.get('language') or '').lower().split('-')[0], (f.get('language') or '').lower().split('-')[0])
			if not lang or lang in seen:
				continue
			seen.add(lang)
			result.append({'lang': lang, 'url': url})
		return result

	def get_license(self, ctx, challenge):
		"""Sends the PlayReady challenge to HAPI and returns the license (bytes)."""
		path = ctx.get('hapi') or ''
		if not path:
			raise Exception('Missing license address')
		path += ('&' if '?' in path else '?') + 'drmConfig=' + quote('mkpl::true|persistent::false', safe=':|')

		# the web sends the bare SOAP envelope - the license service does not accept the XML declaration
		if isinstance(challenge, bytes):
			try:
				challenge = challenge.decode('utf-8')
			except Exception:
				challenge = challenge.decode('latin-1')
		challenge = challenge.lstrip(u'\ufeff \r\n\t')
		if challenge.startswith('<?xml'):
			pos = challenge.find('?>')
			if pos != -1:
				challenge = challenge[pos + 2:].lstrip()
		response = self._hapi('POST', path, data=challenge.encode('utf-8'), headers={'Content-Type': 'text/plain'}, auth_error=False)
		try:
			data = response.json() or {}
		except Exception:
			data = {}

		licence = None
		if isinstance(data, dict):
			# JSON wrapper (what the web gets)
			licences = (((data.get('licenseresponse') or {}).get('clientresponse') or {}).get('license')) or []
			licence = licences[0].get('data') if licences else None

		if not licence:
			# XML wrapper <licenseresponse><clientresponse> around the PlayReady SOAP response
			text = response.text or ''
			start = text.find('<soap:Envelope')
			end = text.rfind('</soap:Envelope>')
			if response.status_code == 200 and start != -1 and end > start:
				licence = text[start:end + len('</soap:Envelope>')]
		if not licence:
			self.cp.log_error('Library license failed: HTTP %d, response: %s' % (response.status_code, response.text[:600]))
			raise Exception('License failed (HTTP %d)' % response.status_code)

		return licence.encode('utf-8')
