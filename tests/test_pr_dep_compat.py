import hashlib
import unittest

from tools_cenc.pr.dep.construct import Byte, Bytes, FocusedSeq, Int16ub, Struct, Union
from tools_cenc.pr.dep.construct.lib import PY2, str2unicode, unicode2str
from tools_cenc.pr.dep.ecpy import borromean, ecschnorr
from tools_cenc.pr.dep.ecpy._compat import int_from_bytes, int_to_bytes
from tools_cenc.pr.dep.ecpy.curves import Curve
from tools_cenc.pr.dep.ecpy.ecdsa import ECDSA
from tools_cenc.pr.dep.ecpy.eddsa import EDDSA
from tools_cenc.pr.dep.ecpy.formatters import decode_sig, encode_sig
from tools_cenc.pr.dep.ecpy.keys import ECPrivateKey


class DependencyCompatibilityTests(unittest.TestCase):
    def test_construct_roundtrip(self):
        layout = Struct("length" / Int16ub, "data" / Bytes(4))
        data = b"\x00\x04test"
        self.assertEqual(layout.build(layout.parse(data)), data)
        self.assertEqual(Bytes(9).build(2 ** 64), b"\x01" + b"\x00" * 8)
        if PY2:
            self.assertEqual(Byte[long(2)].sizeof(), 2)
            self.assertEqual(str2unicode(b"\xc3\xa9"), u"\u00e9")
            self.assertEqual(unicode2str(u"\u00e9"), b"\xc3\xa9")
            union = Union("x" / Byte, buildfrom=long(0))
            self.assertEqual(union.parse(b"\x07").x, 7)
            self.assertEqual(union.build(dict(x=7)), b"\x07")
            self.assertEqual(union.sizeof(), 1)
            focused = FocusedSeq(long(0), "x" / Byte)
            self.assertEqual(focused.parse(b"\x07"), 7)
            self.assertEqual(focused.build(7), b"\x07")
            self.assertEqual(focused.sizeof(), 1)

    def test_integer_bytes_conversion(self):
        for order, expected in (("big", b"\x01\x02"), ("little", b"\x02\x01")):
            self.assertEqual(int_to_bytes(258, 2, order), expected)
            self.assertEqual(int_from_bytes(expected, order), 258)
            self.assertEqual(int_from_bytes(bytearray(expected), order), 258)
        self.assertEqual(int_to_bytes(0, 0, "big"), b"")
        self.assertEqual(int_from_bytes(b"", "big"), 0)
        with self.assertRaises(OverflowError):
            int_to_bytes(256, 1, "big")
        with self.assertRaises(ValueError):
            int_from_bytes(b"", "invalid")

    def test_point_roundtrip_and_large_scalar(self):
        curve = Curve.get_curve("secp256r1")
        point = curve.generator * (2 ** 80 + 1)
        for compressed in (True, False):
            self.assertEqual(curve.decode_point(curve.encode_point(point, compressed)), point)

    def test_signature_formats(self):
        for fmt in ("DER", "BTUPLE", "ITUPLE", "RAW", "EDDSA"):
            signature = encode_sig(0x80, 0x1234, fmt, 4)
            self.assertEqual(decode_sig(signature, fmt), (0x80, 0x1234))

        value = (1 << 520) + 1
        signature = encode_sig(value, value + 1)
        self.assertEqual(decode_sig(signature), (value, value + 1))

    def test_ecdsa_and_eddsa_signatures(self):
        private_key = ECPrivateKey(123456, Curve.get_curve("secp256r1"))
        digest = hashlib.sha256(b"compatibility").digest()
        signer = ECDSA()
        signature = signer.sign_rfc6979(digest, private_key, hashlib.sha256)
        self.assertTrue(signer.verify(digest, signature, private_key.get_public_key()))
        self.assertFalse(signer.verify(hashlib.sha256(b"other").digest(), signature,
                                       private_key.get_public_key()))

        private_key = ECPrivateKey(123456, Curve.get_curve("Ed25519"))
        signer = EDDSA(hashlib.sha512)
        signature = signer.sign(b"compatibility", private_key)
        self.assertTrue(signer.verify(b"compatibility", signature, signer.get_public_key(private_key)))
        self.assertFalse(signer.verify(b"other", signature, signer.get_public_key(private_key)))

    def test_schnorr_modes_and_borromean_point_encoding(self):
        private_key = ECPrivateKey(123456, Curve.get_curve("secp256k1"))
        point = private_key.get_public_key().W
        self.assertEqual(borromean._point_to_bytes(point), bytes(bytearray(point.curve.encode_point(point, True))))
        self.assertEqual(borromean._point_to_bytes(point, False), bytes(bytearray(point.curve.encode_point(point))))
        for mode in ("ISO", "ISOx", "BSI", "LIBSECP", "Z"):
            signer = ecschnorr.ECSchnorr(hashlib.sha256, mode)
            signature = signer.sign_k(b"compatibility", private_key, 789)
            self.assertTrue(signer.verify(b"compatibility", signature, private_key.get_public_key()))


if __name__ == "__main__":
    unittest.main()
