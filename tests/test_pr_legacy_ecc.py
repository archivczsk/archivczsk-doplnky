import unittest

from tools_cenc.pr.cdm.crypto import Crypto, SHA256
from tools_cenc.pr.cdm.crypto import ecc_fallback
from tools_cenc.pr.cdm.crypto.ecc_key import ECCKey
from tools_cenc.pr.cdm.crypto.elgamal import ElGamal
from tools_cenc.pr.cdm.license.xml_key import XmlKey
from tools_cenc.pr.dep.ecpy.curves import Point

try:
    from Cryptodome.Hash import SHA1
    from Cryptodome.PublicKey import ECC
    from Cryptodome.Signature import DSS
except ImportError:
    try:
        from Crypto.Hash import SHA1
    except ImportError:
        from Crypto.Hash import SHA as SHA1
    try:
        from Crypto.PublicKey import ECC
        from Crypto.Signature import DSS
    except ImportError:
        ECC = DSS = None


class LegacyECCTests(unittest.TestCase):
    def test_fallback_keys_and_signatures(self):
        private = ecc_fallback.construct("P-256", d=1)
        public = ecc_fallback.construct("P-256", point_x=private.pointQ.x, point_y=private.pointQ.y)
        digest = SHA256.new(b"PlayReady")
        signature = ecc_fallback.DSS.new(private, "fips-186-3").sign(digest)
        self.assertEqual(len(signature), 64)
        ecc_fallback.DSS.new(public, "fips-186-3").verify(digest, signature)
        for bad_signature in (signature[:-1], b"\0" * 64):
            with self.assertRaises(ValueError):
                ecc_fallback.DSS.new(public, "fips-186-3").verify(digest, bad_signature)
        with self.assertRaises(ValueError):
            ecc_fallback.DSS.new(public, "fips-186-3").verify(SHA256.new(b"other"), signature)
        for value in (0, Crypto.curve.order):
            with self.assertRaises(ValueError):
                ecc_fallback.construct("P-256", d=value)
        with self.assertRaises(ValueError):
            ecc_fallback.construct("P-256", point_x=1, point_y=1)

    @unittest.skipIf(ECC is None, "PyCryptodome ECC unavailable")
    def test_fallback_signature_interoperability(self):
        legacy = ecc_fallback.construct("P-256", d=1)
        modern = ECC.construct(curve="P-256", d=1)
        digest = SHA256.new(b"PlayReady")
        legacy_signer = ecc_fallback.DSS.new(legacy, "fips-186-3")
        modern_signer = DSS.new(modern, "fips-186-3")
        modern_signer.verify(digest, legacy_signer.sign(digest))
        legacy_signer.verify(digest, modern_signer.sign(digest))

    def test_fixed_width_key_and_ciphertext(self):
        key = ECCKey.construct(1)
        self.assertEqual(key.private_bytes(), b"\0" * 31 + b"\1")
        self.assertEqual(len(key.dumps()), 96)
        self.assertEqual(ECCKey.loads(key.dumps()).private_bytes(), key.private_bytes())
        with self.assertRaises(ValueError):
            Crypto.ecc256_sign(key, SHA1.new(b"PlayReady"))

        curve = Crypto.curve
        x = 5
        point = Point(x, curve.y_recover(x), curve)

        short_key = ECCKey(ecc_fallback.EccKey(point, 1))
        self.assertEqual(len(short_key.public_bytes()), 64)
        self.assertEqual(short_key.public_bytes()[:32], b"\0" * 31 + bytes(bytearray([x])))
        original_encrypt = ElGamal.encrypt
        original_generate = ECCKey.__dict__["generate"]
        try:
            ElGamal.encrypt = staticmethod(lambda message, public: (point, point))
            self.assertEqual(len(Crypto.ecc256_encrypt(point, point)), 128)
            self.assertEqual(Crypto.ecc256_decrypt(key, (curve.generator, point + key.get_point(curve))),
                             b"\0" * 31 + bytes(bytearray([x])))
            ECCKey.generate = classmethod(lambda cls: short_key)
            xml_key = XmlKey()
            self.assertEqual(len(xml_key.aes_iv), 16)
            self.assertEqual(len(xml_key.aes_key), 16)
        finally:
            ElGamal.encrypt = staticmethod(original_encrypt)
            ECCKey.generate = original_generate


if __name__ == "__main__":
    unittest.main()
