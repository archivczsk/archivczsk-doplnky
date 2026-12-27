# -*- coding: utf-8 -*-
#
# Pure-Python AWS Cognito SRP-6a (USER_SRP_AUTH) and refresh token client used by PDC.tv.
# Works on Python 2.7 and 3 without any third-party crypto library.
#
import base64
import binascii
import hashlib
import hmac
import json
import os
import sys
import time

PY2 = sys.version_info[0] == 2

REGION = 'eu-west-1'
USER_POOL_ID = 'eu-west-1_2FYnUAuIW'
CLIENT_ID = '4jaterjghcd1c4c1jm4fdmpj8e'
COGNITO_URL = 'https://cognito-idp.%s.amazonaws.com/' % REGION

# AWS Cognito SRP-6a 3072-bit prime (RFC 3526)
N_HEX = (
	'FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD1'
	'29024E088A67CC74020BBEA63B139B22514A08798E3404DD'
	'EF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245'
	'E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED'
	'EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE45B3D'
	'C2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F'
	'83655D23DCA3AD961C62F356208552BB9ED529077096966D'
	'670C354E4ABC9804F1746C08CA18217C32905E462E36CE3B'
	'E39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9'
	'DE2BCBF6955817183995497CEA956AE515D2261898FA0510'
	'15728E5A8AAAC42DAD33170D04507A33A85521ABDF1CBA64'
	'ECFB850458DBEF0A8AEA71575D060C7DB3970F85A6E1E4C7'
	'ABF5AE8CDB0933D71E8C94E04A25619DCEE3D2261AD2EE6B'
	'F12FFA06D98A0864D87602733EC86A64521F2B18177B200C'
	'BBE117577A615D6C770988C0BAD946E208E24FA074E5AB31'
	'43DB5BFCE0FD108E4B82D120A93AD2CAFFFFFFFFFFFFFFFF'
)
BIG_N = int(N_HEX, 16)
G = 2
INFO_BITS = b'Caldera Derived Key'

_DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
_MONTHS = ['', 'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

if PY2:
	_text_type = unicode  # noqa: F821
	_int_types = (int, long)  # noqa: F821
else:
	_text_type = str
	_int_types = (int,)

# ##################################################################################################################

class CognitoError(Exception):
	''' Authentication or token refresh failure reported by AWS Cognito (or network error while talking to it) '''

	def __init__(self, message, code=None, status=None):
		message = to_native(message)
		Exception.__init__(self, message)
		self.message = message
		self.code = code
		self.status = status

# ##################################################################################################################

def to_text(value):
	if value is None:
		return u''
	if isinstance(value, _text_type):
		return value
	if isinstance(value, bytes):
		return value.decode('utf-8', 'replace')
	return _text_type(value)


def to_native(value):
	''' Text as native str (UTF-8 bytes on Py2) - translated strings are native too and can not be mixed with unicode there '''
	text = to_text(value)
	return text if isinstance(text, str) else text.encode('utf-8')


def to_bytes(value):
	if value is None:
		return b''
	if isinstance(value, _text_type):
		return value.encode('utf-8')
	if isinstance(value, bytes):
		return value
	return _text_type(value).encode('utf-8')


def unhex(hex_str):
	return binascii.unhexlify(to_bytes(hex_str))


def pad_hex(val):
	if isinstance(val, _int_types):
		hex_str = '%x' % val
	else:
		hex_str = to_text(val).lower()
	if len(hex_str) % 2 == 1:
		hex_str = '0' + hex_str
	if hex_str and hex_str[0] in '89abcdef':
		hex_str = '00' + hex_str
	return hex_str


def hex_hash(hex_str):
	return to_text(hashlib.sha256(unhex(hex_str)).hexdigest())


def compute_hkdf(ikm, salt):
	prk = hmac.new(salt, ikm, hashlib.sha256).digest()
	return hmac.new(prk, INFO_BITS + b'\x01', hashlib.sha256).digest()[:16]


def format_cognito_timestamp(now_ts=None):
	if now_ts is None:
		now_ts = time.time()
	gt = time.gmtime(now_ts)
	return '%s %s %d %02d:%02d:%02d UTC %d' % (_DAYS[gt.tm_wday], _MONTHS[gt.tm_mon], gt.tm_mday, gt.tm_hour, gt.tm_min, gt.tm_sec, gt.tm_year)


def hash_email(email):
	return to_text(hashlib.sha256(to_bytes(to_text(email).strip().lower())).hexdigest())


def decode_jwt_unverified(token):
	''' Decodes JWT header and payload without signature verification (only used to read exp/sub/email claims) '''
	if not token:
		return {}, {}

	parts = to_text(token).split('.')
	if len(parts) < 2:
		return {}, {}

	def _dec(seg):
		seg_b = to_bytes(seg)
		seg_b += b'=' * ((-len(seg_b)) % 4)
		return json.loads(to_text(base64.urlsafe_b64decode(seg_b)))

	try:
		return _dec(parts[0]), _dec(parts[1])
	except Exception:
		return {}, {}


def is_token_valid(exp_ts, now_ts=None, leeway=300):
	if not exp_ts:
		return False
	if now_ts is None:
		now_ts = time.time()
	return float(exp_ts) - float(now_ts) > float(leeway)

# ##################################################################################################################

class CognitoSrpClient(object):
	''' Minimal AWS Cognito client: USER_SRP_AUTH login and REFRESH_TOKEN_AUTH over a requests session '''

	def __init__(self, req_session, user_pool_id=USER_POOL_ID, client_id=CLIENT_ID, rand_bytes_fn=None, time_fn=None):
		self.req_session = req_session
		self.user_pool_id = user_pool_id
		self.client_id = client_id
		self.url = COGNITO_URL
		self._rand_bytes = rand_bytes_fn or os.urandom
		self._time = time_fn or time.time

	# ##################################################################################################################

	def _call(self, target, payload):
		headers = {
			'Content-Type': 'application/x-amz-json-1.1',
			'X-Amz-Target': 'AWSCognitoIdentityProviderService.%s' % target,
		}
		try:
			response = self.req_session.post(self.url, data=json.dumps(payload), headers=headers)
		except Exception as e:
			raise CognitoError('Network error: %s' % to_text(e), code='network_error')

		try:
			data = response.json()
		except Exception:
			data = {'message': response.text}

		return response.status_code, data

	# ##################################################################################################################

	def _raise_cognito_error(self, status, data):
		err_type = ''
		msg = 'Cognito authentication failed'
		if isinstance(data, dict):
			err_type = to_text(data.get('__type', ''))
			if '#' in err_type:
				err_type = err_type.rsplit('#', 1)[-1]
			msg = to_text(data.get('message') or data.get('Message') or msg)
		raise CognitoError(msg, code=err_type or ('HTTP_%d' % status), status=status)

	# ##################################################################################################################

	def compute_password_claim(self, big_a, private_a, challenge_params, password, timestamp):
		pool_name = self.user_pool_id.split('_', 1)[1]
		k = int(hex_hash('00' + N_HEX + '0' + ('%x' % G)), 16)
		user_id = to_text(challenge_params['USER_ID_FOR_SRP'])
		salt_hex = to_text(challenge_params['SALT'])
		srp_b = int(challenge_params['SRP_B'], 16)
		secret_block = to_text(challenge_params['SECRET_BLOCK'])

		u = int(hex_hash(pad_hex(big_a) + pad_hex(srp_b)), 16)
		if u == 0:
			raise CognitoError('Invalid SRP parameter u=0', code='SRP_ERROR')

		up_hash = hashlib.sha256(to_bytes(pool_name + user_id + ':' + to_text(password))).digest()
		x = int(hashlib.sha256(unhex(pad_hex(salt_hex)) + up_hash).hexdigest(), 16)
		s_val = pow((srp_b - k * pow(G, x, BIG_N)) % BIG_N, private_a + u * x, BIG_N)
		hkdf_key = compute_hkdf(unhex(pad_hex(s_val)), unhex(pad_hex(u)))

		msg = to_bytes(pool_name) + to_bytes(user_id) + base64.b64decode(to_bytes(secret_block)) + to_bytes(timestamp)
		return to_text(base64.b64encode(hmac.new(hkdf_key, msg, hashlib.sha256).digest()))

	# ##################################################################################################################

	def login_srp(self, email, password):
		''' Authenticates with USER_SRP_AUTH (the password itself is never sent). Returns parsed token dict. '''
		email = to_text(email).strip()
		password = to_text(password)
		if not email or not password:
			raise CognitoError('Email and password are required', code='MISSING_CREDENTIALS')

		private_a = int(binascii.hexlify(self._rand_bytes(128)), 16) % BIG_N or 1
		big_a = pow(G, private_a, BIG_N)

		st1, r1 = self._call('InitiateAuth', {
			'AuthFlow': 'USER_SRP_AUTH',
			'ClientId': self.client_id,
			'AuthParameters': {
				'USERNAME': email,
				'SRP_A': '%x' % big_a,
			},
		})
		if st1 != 200 or not isinstance(r1, dict):
			self._raise_cognito_error(st1, r1)

		if r1.get('ChallengeName') != 'PASSWORD_VERIFIER':
			raise CognitoError('Unsupported Cognito challenge: %s' % to_text(r1.get('ChallengeName')), code='UNSUPPORTED_CHALLENGE', status=st1)

		cp = r1.get('ChallengeParameters') or {}
		username = to_text(cp.get('USERNAME') or cp.get('USER_ID_FOR_SRP') or email)
		secret_block = to_text(cp['SECRET_BLOCK'])
		timestamp = format_cognito_timestamp(self._time())
		sig = self.compute_password_claim(big_a, private_a, cp, password, timestamp)

		st2, r2 = self._call('RespondToAuthChallenge', {
			'ChallengeName': 'PASSWORD_VERIFIER',
			'ClientId': self.client_id,
			'ChallengeResponses': {
				'USERNAME': username,
				'PASSWORD_CLAIM_SECRET_BLOCK': secret_block,
				'TIMESTAMP': timestamp,
				'PASSWORD_CLAIM_SIGNATURE': sig,
			},
		})
		if st2 != 200 or not isinstance(r2, dict) or 'AuthenticationResult' not in r2:
			self._raise_cognito_error(st2, r2)

		return self._parse_auth_result(r2['AuthenticationResult'], fallback_email=email)

	# ##################################################################################################################

	def refresh_tokens(self, refresh_token, fallback_email=''):
		''' Gets new ID/access tokens using a refresh token '''
		if not refresh_token:
			raise CognitoError('Missing refresh token', code='MISSING_REFRESH_TOKEN')

		status, data = self._call('InitiateAuth', {
			'AuthFlow': 'REFRESH_TOKEN_AUTH',
			'ClientId': self.client_id,
			'AuthParameters': {'REFRESH_TOKEN': to_text(refresh_token)},
		})
		if status != 200 or not isinstance(data, dict) or 'AuthenticationResult' not in data:
			self._raise_cognito_error(status, data)

		result = self._parse_auth_result(data['AuthenticationResult'], fallback_email=fallback_email)
		if not result.get('refresh_token'):
			result['refresh_token'] = to_text(refresh_token)
		return result

	# ##################################################################################################################

	def _parse_auth_result(self, auth_res, fallback_email=''):
		id_token = to_text(auth_res.get('IdToken', ''))
		expires_in = int(auth_res.get('ExpiresIn') or 21600)
		claims = decode_jwt_unverified(id_token)[1]
		exp_ts = claims.get('exp') or int(self._time()) + expires_in
		email = to_text(claims.get('email') or fallback_email).strip()
		return {
			'id_token': id_token,
			'access_token': to_text(auth_res.get('AccessToken', '')),
			'refresh_token': to_text(auth_res.get('RefreshToken', '')),
			'id_token_exp': int(exp_ts),
			'sub': to_text(claims.get('sub', '')),
			'email': email,
			'email_hash': hash_email(email),
		}
