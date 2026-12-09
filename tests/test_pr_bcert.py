import struct
import unittest

from tools_cenc.pr.cdm.system.bcert import Certificate, CertificateChain


class CertificateLoadingTests(unittest.TestCase):
    def test_loaders_are_single_classmethods(self):
        for cls in (Certificate, CertificateChain):
            descriptor = vars(cls)["loads"]
            self.assertIsInstance(descriptor, classmethod)
            self.assertFalse(isinstance(descriptor.__func__, classmethod))

    def test_load_certificate_and_chain(self):
        certificate = b"CERT" + struct.pack(">III", 1, 16, 16)
        chain = b"CHAI" + struct.pack(">IIII", 1, 20 + len(certificate), 0, 1) + certificate

        class DerivedCertificate(Certificate):
            pass

        class DerivedCertificateChain(CertificateChain):
            pass

        loaded_certificate = DerivedCertificate.loads(certificate)
        loaded_chain = DerivedCertificateChain.loads(chain)
        self.assertIsInstance(loaded_certificate, DerivedCertificate)
        self.assertIsInstance(loaded_chain, DerivedCertificateChain)
        self.assertEqual(loaded_certificate.dumps(), certificate)
        self.assertEqual(loaded_chain.dumps(), chain)
        self.assertEqual(loaded_chain.count(), 1)


if __name__ == "__main__":
    unittest.main()
