#!/usr/bin/env python
import os
import subprocess

import dns
import dns.dnssec
import dns.message
import dns.name
import dns.rcode
import dns.rdatatype

from authtests import AuthTest


class TestNSECCache(AuthTest):
    _config_template = """
launch={backend}
negquery-cache-ttl=60
"""

    _zones = {
        "example.org": """
example.org.                 3600 IN SOA  {soa}
example.org.                 3600 IN NS   ns1.example.org.
example.org.                 3600 IN NS   ns2.example.org.
ns1.example.org.             3600 IN A    {prefix}.10
ns2.example.org.             3600 IN A    {prefix}.11
b.example.org.               3600 IN A    192.0.2.1
d.example.org.               3600 IN A    192.0.2.2
f.example.org.               3600 IN TXT  "f"
        """,
    }

    def getZoneKeys(self):
        zone = dns.name.from_text("example.org.")
        query = dns.message.make_query(zone, "DNSKEY", use_edns=True, want_dnssec=True)
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        return {zone: res.find_rrset(res.answer, zone, dns.rdataclass.IN, dns.rdatatype.DNSKEY)}

    def getStat(self, name):
        out = subprocess.check_output(
            [os.environ["PDNSCONTROL"], "--socket-dir=configs/%s" % self._confdir, "show", name]
        )
        return int(out.strip())

    def getProofs(self, res, keys):
        """Returns {owner: (next, types)} for the validated NSEC records in the authority section"""
        proofs = {}
        for rrset in res.authority:
            if rrset.rdtype != dns.rdatatype.NSEC:
                continue
            sig = res.find_rrset(res.authority, rrset.name, dns.rdataclass.IN, dns.rdatatype.RRSIG, dns.rdatatype.NSEC)
            dns.dnssec.validate(rrset, sig, keys)
            proofs[rrset.name] = (rrset[0].next, rrset[0].to_text().split()[1:])
        return proofs

    def assertCovered(self, proofs, name):
        for owner, (nxt, _) in proofs.items():
            if owner < name < nxt or (nxt <= owner and (name > owner or name < nxt)):
                return owner, nxt
        raise AssertionError("no NSEC covers %s: %s" % (name, proofs))

    def testNXDomain(self):
        keys = self.getZoneKeys()
        b, d, e, f = (dns.name.from_text(n) for n in ("b.example.org.", "d.example.org.", "e.example.org.", "f.example.org."))
        hitsBefore = self.getStat("nsec-cache-hits")
        for label in ("c1", "c2", "c3", "ca.c", "e"):
            name = dns.name.from_text("%s.example.org." % label)
            query = dns.message.make_query(name, "A", use_edns=True, want_dnssec=True)
            res = self.sendUDPQuery(query)
            self.assertRcodeEqual(res, dns.rcode.NXDOMAIN)
            owner, nxt = self.assertCovered(self.getProofs(res, keys), name)
            if name == e:
                # the gap after d.example.org must not be answered with the cached b..d interval
                self.assertEqual((owner, nxt), (d, f))
            else:
                self.assertEqual((owner, nxt), (b, d))
        # c2, c3 and ca.c fall in the b..d interval that c1 cached
        self.assertGreaterEqual(self.getStat("nsec-cache-hits") - hitsBefore, 3)

    def testNoData(self):
        keys = self.getZoneKeys()
        name = dns.name.from_text("b.example.org.")
        for _ in range(2):
            query = dns.message.make_query(name, "TXT", use_edns=True, want_dnssec=True)
            res = self.sendUDPQuery(query)
            self.assertRcodeEqual(res, dns.rcode.NOERROR)
            self.assertEqual(len(res.answer), 0)
            proofs = self.getProofs(res, keys)
            self.assertIn(name, proofs)
            self.assertEqual(proofs[name][0], dns.name.from_text("d.example.org."))
            self.assertIn("A", proofs[name][1])
            self.assertNotIn("TXT", proofs[name][1])

    def testAfterLastName(self):
        keys = self.getZoneKeys()
        apex = dns.name.from_text("example.org.")
        for label in ("zz1", "zz2"):
            name = dns.name.from_text("%s.example.org." % label)
            query = dns.message.make_query(name, "A", use_edns=True, want_dnssec=True)
            res = self.sendUDPQuery(query)
            self.assertRcodeEqual(res, dns.rcode.NXDOMAIN)
            owner, nxt = self.assertCovered(self.getProofs(res, keys), name)
            self.assertEqual(nxt, apex)
