import base64
import binascii
import hashlib
import os
import re
import struct
import sys
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET
from uuid import UUID

from tools_cenc.pr.cdm.cdm import Cdm
from tools_cenc.pr.cdm.crypto.ecc_key import ECCKey
from tools_cenc.pr.cdm.crypto.key_wrap import derive_wrapping_key, unwrap_wrapped_key
from tools_cenc.pr.cdm.crypto import Crypto
from tools_cenc.pr.cdm.device import Device
from tools_cenc.pr.cdm.license.key import Key
from tools_cenc.pr.cdm.license.license import License
from tools_cenc.pr.cdm.license.xmrlicense import XMRLicense
from tools_cenc.pr.cdm.misc.soap_message import SoapMessage
from tools_cenc.pr.cdm.misc.exceptions import InvalidPssh
from tools_cenc.pr.cdm.system.bcert import Certificate, CertificateChain
from tools_cenc.pr.cdm.system.compat import tostring
from tools_cenc.pr.cdm.system import builder
from tools_cenc.pr.cdm.system.pssh import PSSH
from tools_cenc.pr.cdm.system.util import Util
from tools_cenc.pr.cdm.system.wrmheader import WRMHeader


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WRM_XML = u'<WRMHEADER version="4.1.0.0"><DATA><PROTECTINFO /></DATA></WRMHEADER>'


def builtin_device():
    with open(os.path.join(ROOT, "tools_cenc", "pr", "prdecryptcustom.py")) as source:
        match = re.search(r"Device\.loads\('([^']+)'\)", source.read())
    if not match:
        raise AssertionError("Built-in device fixture not found")
    return match.group(1)


class CdmCompatibilityTests(unittest.TestCase):
    def test_device_binary_and_base64(self):
        encoded = builtin_device()
        binary = base64.b64decode(encoded)
        for data in (binary, encoded):
            device = Device.loads(data)
            self.assertEqual(device.security_level, 3000)
            self.assertEqual(device.group_certificate.count(), 4)
            self.assertEqual(device.dumps(), binary)
            chain = device.group_certificate.dumps()
            self.assertEqual(CertificateChain.loads(chain).dumps(), chain)
            self.assertEqual(CertificateChain.loads(base64.b64encode(chain).decode("ascii")).dumps(), chain)
            cert = device.group_certificate.get(0).dumps()
            self.assertEqual(Certificate.loads(cert).dumps(), cert)

    def test_ecc_binary_base64_and_large_integer(self):
        raw = b"\x11" * 32
        value = Util.from_bytes(raw, "big")
        for key in (ECCKey.loads(raw), ECCKey.loads(base64.b64encode(raw).decode("ascii")), ECCKey.construct(value)):
            self.assertEqual(key.private_bytes(), raw)
        self.assertEqual(Util.to_bytes(value), raw)
        self.assertEqual(binascii.hexlify(derive_wrapping_key()), b"8f0618e44af40cd782525b7851c51a7c")

    def test_key_unwrap(self):
        from cryptography.hazmat.primitives.keywrap import InvalidUnwrap, aes_key_wrap
        data = b"\x11" * 32 + b"\x22" * 16
        wrapped = aes_key_wrap(derive_wrapping_key(), data)
        self.assertEqual(unwrap_wrapped_key(wrapped), data[:32])
        damaged = bytearray(wrapped)
        damaged[0] ^= 1
        with self.assertRaises(InvalidUnwrap):
            unwrap_wrapped_key(bytes(damaged))

    def test_header_pssh_and_unknown_enums(self):
        raw = WRM_XML.encode("utf-16-le")
        for data in (WRM_XML, raw, base64.b64encode(raw).decode("ascii")):
            self.assertEqual(WRMHeader(data).dumps(), WRM_XML)
        self.assertEqual(WRMHeader.Version("unknown"), WRMHeader.Version.UNKNOWN)
        self.assertEqual(Key.KeyType(0x1234), Key.KeyType.UNKNOWN)
        self.assertEqual(Key.CipherType(0x1234), Key.CipherType.UNKNOWN)

        obj = PSSH.PlayreadyObject.build(dict(type=1, length=len(raw), data=raw))
        for data in (obj, base64.b64encode(obj).decode("ascii")):
            self.assertEqual(PSSH(data).wrm_headers[0].dumps(), WRM_XML)
        with self.assertRaises(InvalidPssh):
            PSSH(u"abcde")
        kid = b"\x11" * 16
        self.assertEqual(Key.kid_to_uuid(kid).bytes, kid)
        self.assertEqual(Key.kid_to_uuid(base64.b64encode(kid).decode("ascii")).bytes, kid)
        xmr = b"XMR\x00" + struct.pack(">I", 1) + kid
        for data in (xmr, base64.b64encode(xmr).decode("ascii")):
            self.assertEqual(XMRLicense.loads(data).dumps(), xmr)

    def test_xml_namespaces_and_empty_elements(self):
        xml = (
            b'<AcquireLicenseResponse xmlns="http://schemas.microsoft.com/DRM/2007/03/protocols">'
            b'<AcquireLicenseResult><Response><LicenseResponse><Version>1</Version>'
            b'</LicenseResponse><Signature xmlns="http://www.w3.org/2000/09/xmldsig#">'
            b'<SignedInfo><Reference /></SignedInfo></Signature></Response></AcquireLicenseResult>'
            b'</AcquireLicenseResponse>'
        )
        license_ = License(xml)
        self.assertIsNotNone(license_._find_element_raw("SignedInfo"))
        self.assertIsNotNone(license_._find_element_raw("proto:LicenseResponse"))
        self.assertEqual(tostring(ET.fromstring(b'<a><b x="1" /></a>'), "utf-8"),
                         b'<a><b x="1"></b></a>')
        element = ET.Element("a", {"xmlns": "urn:test", "id": 'a > "b"', "xml:space": "preserve"})
        self.assertEqual(tostring(element, "utf-8"),
                         b'<a xmlns="urn:test" id="a &gt; &quot;b&quot;" xml:space="preserve"></a>')

    def test_license_signature_verification(self):
        xml = (
            b'<AcquireLicenseResponse xmlns="http://schemas.microsoft.com/DRM/2007/03/protocols">'
            b'<AcquireLicenseResult><Response><LicenseResponse><Version>1</Version>'
            b'</LicenseResponse><Signature xmlns="http://www.w3.org/2000/09/xmldsig#">'
            b'<SignedInfo><Reference><DigestValue></DigestValue></Reference></SignedInfo>'
            b'<SignatureValue></SignatureValue></Signature></Response></AcquireLicenseResult>'
            b'</AcquireLicenseResponse>'
        )
        license_ = License(xml)
        key = ECCKey.loads(b"\x11" * 32)

        class FakeCertificate(object):
            def get_key_by_usage(self, usage):
                return key.public_bytes()

        class FakeChain(object):
            def get(self, index):
                return FakeCertificate()

        license_.signing_certificate_chain = FakeChain()
        ET.register_namespace("", "http://schemas.microsoft.com/DRM/2007/03/protocols")
        digest = hashlib.sha256(tostring(license_._find_element_raw("proto:LicenseResponse"))).digest()
        digest_value = base64.b64encode(digest).decode("ascii")
        license_._find_element_raw("SignedInfo").find("{http://www.w3.org/2000/09/xmldsig#}Reference/"
                                                      "{http://www.w3.org/2000/09/xmldsig#}DigestValue").text = digest_value
        signature = license_._Response.find("Signature")
        signature.find("SignedInfo/Reference/DigestValue").text = digest_value
        ET.register_namespace("", "http://www.w3.org/2000/09/xmldsig#")
        signed_info = tostring(license_._find_element_raw("SignedInfo"))
        signature.find("SignatureValue").text = base64.b64encode(Crypto.ecc256_sign(key, signed_info)).decode("ascii")
        self.assertTrue(license_.verify())

    def test_tuple_ciphertext_decryption(self):
        key = ECCKey.loads(b"\x11" * 32)
        point = Crypto.curve.generator
        encrypted = (point, point + key.get_point(Crypto.curve))
        self.assertEqual(Crypto.ecc256_decrypt(key, encrypted), Util.to_bytes(point.x))

    def test_license_challenge(self):
        device = Device.loads(builtin_device())
        cdm = Cdm.from_device(device)
        session_id = cdm.open()
        challenge = cdm.get_license_challenge(session_id, WRMHeader(WRM_XML))
        root = ET.fromstring(challenge)
        self.assertTrue(root.tag.endswith("Envelope"))
        self.assertIsNotNone(SoapMessage.loads(challenge).get_message())
        la = re.search(r"<LA(?:\s[^>]*)?>.*?</LA>", challenge, re.DOTALL).group(0)
        signed_info = re.search(r"<SignedInfo(?:\s[^>]*)?>.*?</SignedInfo>", challenge, re.DOTALL).group(0)
        digest = base64.b64decode(root.findtext(".//{http://www.w3.org/2000/09/xmldsig#}DigestValue"))
        signature = base64.b64decode(root.findtext(".//{http://www.w3.org/2000/09/xmldsig#}SignatureValue"))
        self.assertEqual(hashlib.sha256(la.encode("utf-8")).digest(), digest)
        self.assertTrue(Crypto.ecc256_verify(device.signing_key, signed_info.encode("utf-8"), signature))
        cdm.close(session_id)

    def test_challenge_matches_python3_signed_digest(self):
        old_time = builder.time.time
        old_random = builder.get_random_bytes
        try:
            builder.time.time = lambda: 1700000000
            builder.get_random_bytes = lambda size: b"\x11" * size
            key = ECCKey.loads(b"\x11" * 32)
            message = builder.XmlBuilder.AcquireLicenseMessage(
                u'<WRMHEADER version="4.1.0.0"></WRMHEADER>', 1,
                b"\x33", b"\x44", key)
            challenge = SoapMessage.create(message).dumps()
        finally:
            builder.time.time = old_time
            builder.get_random_bytes = old_random
        self.assertIn('<LA xmlns="http://schemas.microsoft.com/DRM/2007/03/protocols" '
                      'Id="SignedData" xml:space="preserve">', challenge)
        self.assertIn('<EncryptedData xmlns="http://www.w3.org/2001/04/xmlenc#" '
                      'Type="http://www.w3.org/2001/04/xmlenc#Element">', challenge)
        self.assertIn('<DigestValue>97DeYmbtF3UOaDi4FVmaQp935TRwXw6f9QZgQinZAXg='
                      '</DigestValue>', challenge)

    def test_content_key_formatting(self):
        import importlib
        names = [
            "Plugins", "Plugins.Extensions", "Plugins.Extensions.archivCZSK",
            "Plugins.Extensions.archivCZSK.engine",
            "Plugins.Extensions.archivCZSK.archivczsk",
        ]
        previous = {name: sys.modules.get(name) for name in names}
        module_name = "tools_cenc.pr.prdecryptcustom"
        previous_module = sys.modules.pop(module_name, None)
        try:
            for name in names:
                module = types.ModuleType(name)
                module.__path__ = []
                sys.modules[name] = module
            sys.modules[names[3]].client = object()

            class FakeArchivCZSK(object):
                @staticmethod
                def get_addon(name):
                    class Addon(object):
                        def get_info(self, name):
                            return "/tmp"
                    return Addon()

            sys.modules[names[4]].ArchivCZSK = FakeArchivCZSK
            module = importlib.import_module(module_name)
            module.PSSH = lambda value: type("Pssh", (object,), {"wrm_headers": [value]})()
            kid = UUID("00112233-4455-6677-8899-aabbccddeeff")

            class FakeCdm(object):
                closed = False

                def open(self):
                    return "session"

                def get_license_challenge(self, session, header):
                    return "challenge"

                def parse_license(self, session, response):
                    self.response = response

                def get_keys(self, session):
                    return [Key(kid, 1, 3, 16, b"\x00\xff" * 8)]

                def close(self, session):
                    self.closed = True

            decryptor = object.__new__(module.PrDecrypt)
            decryptor.cdm = FakeCdm()
            self.assertEqual(decryptor.get_content_keys("pssh", lambda request: b"license"),
                             ["00112233445566778899aabbccddeeff:00ff00ff00ff00ff00ff00ff00ff00ff"])
            self.assertTrue(decryptor.cdm.closed)
        finally:
            sys.modules.pop(module_name, None)
            if previous_module is not None:
                sys.modules[module_name] = previous_module
            for name, old_module in previous.items():
                if old_module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = old_module

    def test_file_roundtrip(self):
        key = ECCKey.loads(b"\x11" * 32)
        device = Device.loads(builtin_device())
        tempdir = tempfile.mkdtemp()
        try:
            key_path = os.path.join(tempdir, "subdir", "key")
            device_path = os.path.join(tempdir, "subdir", "device")
            chain_path = os.path.join(tempdir, "subdir", "chain")
            key.dump(key_path, private_only=True)
            device.dump(device_path)
            with open(chain_path, "wb") as stream:
                stream.write(device.group_certificate.dumps())
            self.assertEqual(ECCKey.load(key_path).private_bytes(), key.private_bytes())
            self.assertEqual(Device.load(device_path).dumps(), device.dumps())
            self.assertEqual(CertificateChain.load(chain_path).dumps(), device.group_certificate.dumps())
        finally:
            import shutil
            shutil.rmtree(tempdir)


if __name__ == "__main__":
    unittest.main()
