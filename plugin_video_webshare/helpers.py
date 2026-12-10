# -*- coding: utf-8 -*-
import re
import unicodedata


def _safe_int(val, default=0):
	try:
		return int(float(val))
	except Exception:
		return default


def _to_unicode(text):
	if text is None:
		return u''
	if isinstance(text, bytes):
		try:
			return text.decode('utf-8', 'ignore')
		except Exception:
			return u''
	return text


def _format_channels(ch):
	if ch == 6:
		return '5.1'
	if ch == 8:
		return '7.1'
	if ch == 2:
		return '2.0'
	if ch == 1:
		return '1.0'
	if ch > 0:
		return '%dch' % ch
	return ''


def _format_duration(seconds):
	s = _safe_int(seconds, 0)
	if s <= 0:
		return ''
	h = s // 3600
	m = (s % 3600) // 60
	sec = s % 60
	if h > 0:
		return '%d:%02d:%02d' % (h, m, sec)
	return '%02d:%02d' % (m, sec)


def _format_bitrate(bps):
	b = _safe_int(bps, 0)
	if b <= 0:
		return ''
	if b >= 1000000:
		return '%.1f Mbps' % (float(b) / 1000000.0)
	return '%d kbps' % (b // 1000)


def _format_fps(fps_val):
	try:
		f = float(fps_val)
	except Exception:
		return ''
	if f <= 0:
		return ''
	if abs(f - round(f)) < 0.005:
		return '%d' % int(round(f))
	return '%.2f' % f


def extract_detailed_file_info(ident, xml_root, fallback_item=None):
	"""Extract full technical metadata from /api/file_info/ XML for right-pane preview."""
	fb = fallback_item or {}
	title = xml_root.findtext('name') or fb.get('title') or fb.get('t') or ident
	size = _safe_int(xml_root.findtext('size'), _safe_int(fb.get('size', fb.get('s')), 0))
	img = xml_root.findtext('img') or fb.get('img') or ''
	duration = _safe_int(xml_root.findtext('length'), 0)
	bitrate = _safe_int(xml_root.findtext('bitrate'), 0)
	width = _safe_int(xml_root.findtext('width'), 0)
	height = _safe_int(xml_root.findtext('height'), 0)
	fmt = (xml_root.findtext('format') or xml_root.findtext('type') or fb.get('fmt') or fb.get('type') or '').strip().upper()

	vcodec = ''
	fps = _format_fps(xml_root.findtext('fps'))
	vbr = 0
	video_node = xml_root.find('video')
	if video_node is not None:
		vstream = video_node.find('stream')
		if vstream is not None:
			vcodec = (vstream.findtext('format') or '').strip()
			if width <= 0:
				width = _safe_int(vstream.findtext('width'), 0)
			if height <= 0:
				height = _safe_int(vstream.findtext('height'), 0)
			if not fps:
				fps = _format_fps(vstream.findtext('fps'))
			vbr = _safe_int(vstream.findtext('bitrate'), 0)

	acodec = ''
	channels = 0
	langs = []
	astreams = []
	audio_node = xml_root.find('audio')
	if audio_node is not None:
		for astream in audio_node.findall('stream'):
			afmt = (astream.findtext('format') or '').strip()
			if afmt and not acodec:
				acodec = afmt
			ach = _safe_int(astream.findtext('channels'), 0)
			if ach > channels:
				channels = ach
			abr = _safe_int(astream.findtext('bitrate'), 0)
			alang = (astream.findtext('language') or '').strip().lower()
			if alang and alang not in langs:
				langs.append(alang)
			if afmt or ach > 0 or alang:
				astreams.append({
					'fmt': afmt,
					'ch': ach,
					'br': abr,
					'lang': alang
				})

	info = {
		'id': ident,
		't': title,
	}
	if size > 0:
		info['s'] = size
	if img:
		info['img'] = img
	if duration > 0:
		info['d'] = duration
	if bitrate > 0:
		info['br'] = bitrate
	if width > 0:
		info['w'] = width
	if height > 0:
		info['h'] = height
	if fmt:
		info['fmt'] = fmt
	if vcodec:
		info['vc'] = vcodec
	if fps:
		info['fps'] = fps
	if vbr > 0:
		info['vbr'] = vbr
	if acodec:
		info['ac'] = acodec
	if channels > 0:
		info['ch'] = channels
	if langs:
		info['lang'] = ','.join(langs)
	if astreams:
		info['astreams'] = astreams

	vp = _safe_int(xml_root.findtext('positive_votes'), _safe_int(fb.get('vp'), 0))
	vn = _safe_int(xml_root.findtext('negative_votes'), _safe_int(fb.get('vn'), 0))
	if vp > 0:
		info['vp'] = vp
	if vn > 0:
		info['vn'] = vn

	raw_desc = (xml_root.findtext('description') or '').strip()
	if raw_desc and not raw_desc.startswith('{'):
		clean_desc = raw_desc.replace('&#13;', ' ').replace('\r', ' ').replace('\n', ' ').strip()
		clean_desc = re.sub(r'\s+', ' ', clean_desc)
		if len(clean_desc) > 220:
			clean_desc = clean_desc[:217] + '...'
		if clean_desc:
			info['desc'] = clean_desc

	return info


def format_detailed_info_plot(item, translate_fn=None, size_formatter=None):
	"""Format multi-line technical info block for Enigma2 preview pane under thumbnail."""
	# Python 2: gettext returns UTF-8 str, ElementTree returns unicode for non-ASCII text;
	# mixing them raises UnicodeDecodeError, so build the whole block as unicode
	_tr = translate_fn if translate_fn else (lambda s: s)
	tr = lambda s: _to_unicode(_tr(s))
	lines = []

	astreams = item.get('astreams')
	langs = []
	track_strs = []
	if astreams:
		for st in astreams:
			bits = []
			if st.get('fmt'):
				bits.append(st['fmt'])
			ch_s = _format_channels(_safe_int(st.get('ch'), 0))
			if ch_s:
				bits.append(ch_s)
			abr_s = _format_bitrate(st.get('br'))
			if abr_s:
				bits.append('(%s)' % abr_s)
			lg = _to_unicode(st.get('lang')).strip()
			if lg:
				bits.append('[%s]' % lg)
				if lg not in langs:
					langs.append(lg)
			if bits:
				track_strs.append(u' '.join(_to_unicode(b) for b in bits))
	if not langs and item.get('lang'):
		langs = [x.strip() for x in _to_unicode(item.get('lang')).split(',') if x.strip()]
	if langs:
		lines.append(u'%s: %s' % (tr('Languages'), ', '.join(langs)))

	size = _safe_int(item.get('s', item.get('size')), 0)
	br_str = _format_bitrate(item.get('br') or item.get('vbr'))
	size_bits = []
	if size > 0:
		if size_formatter:
			size_str = _to_unicode(size_formatter(size))
		else:
			size_mb = float(size) / 1024.0 / 1024.0
			size_str = '%.2f GB' % (size_mb / 1024.0) if size_mb > 1024.0 else '%.2f MB' % size_mb
		size_bits.append(size_str)
	if br_str:
		size_bits.append(br_str)
	if size_bits:
		lines.append(u'%s: %s' % (tr('Size'), ' | '.join(size_bits)))

	video_bits = []
	w = _safe_int(item.get('w'), 0)
	h = _safe_int(item.get('h'), 0)
	if w > 0 and h > 0:
		video_bits.append('%dx%d' % (w, h))
	vc = item.get('vc') or ''
	if vc:
		video_bits.append(vc)
	fps = item.get('fps') or ''
	if fps:
		video_bits.append('%s fps' % fps)
	if video_bits:
		lines.append(u'%s: %s' % (tr('Video'), ' | '.join(video_bits)))

	if track_strs:
		lines.append(u'%s: %s' % (tr('Audio'), ', '.join(track_strs)))
	else:
		audio_bits = []
		ac = item.get('ac') or ''
		if ac:
			audio_bits.append(ac)
		ch_s = _format_channels(_safe_int(item.get('ch'), 0))
		if ch_s:
			audio_bits.append(ch_s)
		if audio_bits:
			lines.append(u'%s: %s' % (tr('Audio'), ' '.join(audio_bits)))

	dur_str = _format_duration(item.get('d'))
	if dur_str:
		lines.append(u'%s: %s' % (tr('Duration'), dur_str))

	desc = _to_unicode(item.get('desc'))
	if desc:
		lines.append(u'%s: %s' % (tr('Description'), desc))

	return u'\n'.join(lines)


def _strip_accents(text):
	u = _to_unicode(text)
	try:
		norm = unicodedata.normalize('NFKD', u)
		return u''.join(ch for ch in norm if not unicodedata.combining(ch))
	except Exception:
		return u


def alpha_bucket_for_title(title):
	clean = _strip_accents(title).strip()
	if not clean:
		return '#'
	ch = clean[0].upper()
	if 'A' <= ch <= 'Z':
		return str(ch)
	if '0' <= ch <= '9':
		return '0-9'
	return '#'


def _title_sort_key(item):
	t = item.get('title') or ''
	return (_strip_accents(t).strip().lower(), _to_unicode(t).lower())


def sort_items_by_title(items, reverse=False):
	return sorted(items, key=_title_sort_key, reverse=reverse)


def group_items_alphabetically(items):
	buckets = {}
	for item in items:
		title = item.get('title') or ''
		bucket = alpha_bucket_for_title(title)
		buckets.setdefault(bucket, []).append(item)

	ordered_keys = []
	if '0-9' in buckets:
		ordered_keys.append('0-9')
	for code in range(ord('A'), ord('Z') + 1):
		letter = chr(code)
		if letter in buckets:
			ordered_keys.append(letter)
	if '#' in buckets:
		ordered_keys.append('#')

	result = []
	for key in ordered_keys:
		result.append((key, sorted(buckets[key], key=_title_sort_key)))
	return result
