#!/usr/bin/env python

from __future__ import print_function

import ipaddress
import threading
import unittest
import clientsubnetoption

import dns
import dns.dnssec
from twisted.internet.protocol import DatagramProtocol
from twisted.internet import reactor

from authtests import AuthTest

aliasUDPReactorRunning = False
aliasQueryCount = {}


class TestALIAS(AuthTest):
    _config_template = """
expand-alias=yes
resolver=%s.1:5301
any-to-tcp=no
launch={backend}
edns-subnet-processing=yes
"""

    _config_params = ['_PREFIX']
    _unsignedCached = True

    _zones = {
        'example.org': """
example.org.                 3600 IN SOA  {soa}
example.org.                 3600 IN NS   ns1.example.org.
example.org.                 3600 IN NS   ns2.example.org.
ns1.example.org.             3600 IN A    {prefix}.10
ns2.example.org.             3600 IN A    {prefix}.11

noerror.example.org.         3600 IN ALIAS noerror.example.com.
nxd.example.org.             3600 IN ALIAS nxd.example.com.
servfail.example.org.        3600 IN ALIAS servfail.example.com.
subnet.example.org.          3600 IN ALIAS subnet.example.com.
subnetwrong.example.org.     3600 IN ALIAS subnetwrong.example.com.
v4only.example.org.          3600 IN ALIAS v4only.example.com.
v4only.example.org.          3600 IN TXT   "not an address"
cached.example.org.          3600 IN ALIAS cached.example.com.
cachedscoped.example.org.    3600 IN ALIAS cachedscoped.example.com.
cachedunsigned.example.org.  3600 IN ALIAS cachedunsigned.example.com.
        """,
    }

    @classmethod
    def startResponders(cls):
        global aliasUDPReactorRunning

        address = cls._PREFIX + '.1'
        port = 5301

        if not aliasUDPReactorRunning:
            reactor.listenUDP(port, AliasUDPResponder(), interface=address)

            aliasUDPReactorRunning = True

        if not reactor.running:
            cls._ALIASResponder = threading.Thread(name='ALIAS Responder',
                                                   target=reactor.run,
                                                   args=(False,))
            cls._ALIASResponder.setDaemon(True)
            cls._ALIASResponder.start()

    def testNoError(self):
        expected_a = [dns.rrset.from_text('noerror.example.org.',
                                          0, dns.rdataclass.IN, 'A',
                                          '192.0.2.1')]
        expected_aaaa = [dns.rrset.from_text('noerror.example.org.',
                                             0, dns.rdataclass.IN, 'AAAA',
                                             '2001:DB8::1')]

        query = dns.message.make_query('noerror.example.org', 'A')
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertAnyRRsetInAnswer(res, expected_a)
        self.assertEqual(len(res.options), 0)  # this checks that we don't invent ECS on non-ECS queries

        query = dns.message.make_query('noerror.example.org', 'AAAA')
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertAnyRRsetInAnswer(res, expected_aaaa)

        query = dns.message.make_query('noerror.example.org', 'ANY')
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertAnyRRsetInAnswer(res, expected_a)
        self.assertAnyRRsetInAnswer(res, expected_aaaa)

        # NODATA
        query = dns.message.make_query('noerror.example.org', 'MX')
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertEqual(len(res.answer), 0)

    def testNxDomain(self):
        query = dns.message.make_query('nxd.example.org', 'A')
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.SERVFAIL)

        query = dns.message.make_query('nxd.example.org', 'AAAA')
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.SERVFAIL)

        # TODO this should actually return SOA + NS?
        query = dns.message.make_query('nxd.example.org', 'ANY')
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.SERVFAIL)

    def testServFail(self):
        query = dns.message.make_query('servfail.example.org', 'A')
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.SERVFAIL)

        query = dns.message.make_query('servfail.example.org', 'AAAA')
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.SERVFAIL)

        # TODO this should actually return SOA + NS?
        query = dns.message.make_query('servfail.example.org', 'ANY')
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.SERVFAIL)

    def testNoErrorTCP(self):
        expected_a = [dns.rrset.from_text('noerror.example.org.',
                                          0, dns.rdataclass.IN, 'A',
                                          '192.0.2.1')]
        expected_aaaa = [dns.rrset.from_text('noerror.example.org.',
                                             0, dns.rdataclass.IN, 'AAAA',
                                             '2001:DB8::1')]

        query = dns.message.make_query('noerror.example.org', 'A')
        res = self.sendTCPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertAnyRRsetInAnswer(res, expected_a)

        query = dns.message.make_query('noerror.example.org', 'AAAA')
        res = self.sendTCPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertAnyRRsetInAnswer(res, expected_aaaa)

        query = dns.message.make_query('noerror.example.org', 'ANY')
        res = self.sendTCPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertAnyRRsetInAnswer(res, expected_a)
        self.assertAnyRRsetInAnswer(res, expected_aaaa)

        # NODATA
        query = dns.message.make_query('noerror.example.org', 'MX')
        res = self.sendTCPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertEqual(len(res.answer), 0)

    def testNxDomainTCP(self):
        query = dns.message.make_query('nxd.example.org', 'A')
        res = self.sendTCPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.SERVFAIL)

        query = dns.message.make_query('nxd.example.org', 'AAAA')
        res = self.sendTCPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.SERVFAIL)

        query = dns.message.make_query('nxd.example.org', 'ANY')
        res = self.sendTCPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.SERVFAIL)

    def testServFailTCP(self):
        query = dns.message.make_query('servfail.example.org', 'A')
        res = self.sendTCPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.SERVFAIL)

        query = dns.message.make_query('servfail.example.org', 'AAAA')
        res = self.sendTCPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.SERVFAIL)

        query = dns.message.make_query('servfail.example.org', 'ANY')
        res = self.sendTCPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.SERVFAIL)

    def testECS(self):
        expected_a = [dns.rrset.from_text('subnet.example.org.',
                                          0, dns.rdataclass.IN, 'A',
                                          '192.0.2.1')]
        expected_aaaa = [dns.rrset.from_text('subnet.example.org.',
                                             0, dns.rdataclass.IN, 'AAAA',
                                             '2001:DB8::1')]

        ecso = clientsubnetoption.ClientSubnetOption('1.2.3.0', 24)
        ecso2 = clientsubnetoption.ClientSubnetOption('1.2.3.0', 24, 22)
        query = dns.message.make_query('subnet.example.org', 'A', use_edns=True, options=[ecso])
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertAnyRRsetInAnswer(res, expected_a)
        self.assertEqual(res.options[0], ecso2)

        ecso = clientsubnetoption.ClientSubnetOption('2001:db8:db6:db5::', 64)
        ecso2 = clientsubnetoption.ClientSubnetOption('2001:db8:db6:db5::', 64, 48)
        query = dns.message.make_query('subnet.example.org', 'AAAA', use_edns=True, options=[ecso])
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertAnyRRsetInAnswer(res, expected_aaaa)
        self.assertEqual(res.options[0], ecso2)

    def testECSWrong(self):
        expected_a = [dns.rrset.from_text('subnetwrong.example.org.',
                                          0, dns.rdataclass.IN, 'A',
                                          '192.0.2.1')]
        expected_aaaa = [dns.rrset.from_text('subnetwrong.example.org.',
                                             0, dns.rdataclass.IN, 'AAAA',
                                             '2001:DB8::1')]

        ecso = clientsubnetoption.ClientSubnetOption('1.2.3.0', 24) # FIXME change all IPs to documentation space in this file
        ecso2 = clientsubnetoption.ClientSubnetOption('1.2.3.0', 24, 22)
        query = dns.message.make_query('subnetwrong.example.org', 'A', use_edns=True, options=[ecso])
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertAnyRRsetInAnswer(res, expected_a)
        self.assertEqual(res.options[0], ecso2)

        ecso = clientsubnetoption.ClientSubnetOption('2001:db8:db6:db5::', 64)
        ecso2 = clientsubnetoption.ClientSubnetOption('2001:db8:db6:db5::', 64, 48)
        query = dns.message.make_query('subnetwrong.example.org', 'AAAA', use_edns=True, options=[ecso])
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertAnyRRsetInAnswer(res, expected_aaaa)
        self.assertEqual(res.options[0], ecso2)

    def testECSNone(self):
        expected_a = [dns.rrset.from_text('noerror.example.org.',
                                          0, dns.rdataclass.IN, 'A',
                                          '192.0.2.1')]
        expected_aaaa = [dns.rrset.from_text('noerror.example.org.',
                                             0, dns.rdataclass.IN, 'AAAA',
                                             '2001:DB8::1')]

        ecso = clientsubnetoption.ClientSubnetOption('1.2.3.0', 24)
        ecso2 = clientsubnetoption.ClientSubnetOption('1.2.3.0', 24, 0)
        query = dns.message.make_query('noerror.example.org', 'A', use_edns=True, options=[ecso])
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertAnyRRsetInAnswer(res, expected_a)
        self.assertEqual(res.options[0], ecso2)

        ecso = clientsubnetoption.ClientSubnetOption('2001:db8:db6:db5::', 64)
        ecso2 = clientsubnetoption.ClientSubnetOption('2001:db8:db6:db5::', 64, 0)
        query = dns.message.make_query('noerror.example.org', 'AAAA', use_edns=True, options=[ecso])
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertAnyRRsetInAnswer(res, expected_aaaa)
        self.assertEqual(res.options[0], ecso2)

    def getZoneKeys(self):
        zone = dns.name.from_text("example.org.")
        query = dns.message.make_query(zone, "DNSKEY", use_edns=True, want_dnssec=True)
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        return {zone: res.find_rrset(res.answer, zone, dns.rdataclass.IN, dns.rdatatype.DNSKEY)}

    def assertSignedAnswer(self, res, expected, keys):
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertAnyRRsetInAnswer(res, [expected])
        self.assertMatchingRRSIGInAnswer(res, expected, keys)
        rrsig = res.find_rrset(res.answer, expected.name, dns.rdataclass.IN, dns.rdatatype.RRSIG, expected.rdtype)
        # signed with the ALIAS TTL, served with the resolver's TTL
        self.assertEqual(rrsig[0].original_ttl, 3600)

    def getNSECTypes(self, res, name, keys):
        nsec = res.find_rrset(res.authority, name, dns.rdataclass.IN, dns.rdatatype.NSEC)
        nsecsig = res.find_rrset(res.authority, name, dns.rdataclass.IN, dns.rdatatype.RRSIG, dns.rdatatype.NSEC)
        dns.dnssec.validate(nsec, nsecsig, keys)
        return nsec[0].to_text().split()[1:]

    def testNoErrorDNSSEC(self):
        keys = self.getZoneKeys()
        expected_a = dns.rrset.from_text("noerror.example.org.", 0, dns.rdataclass.IN, "A", "192.0.2.1")
        expected_aaaa = dns.rrset.from_text("noerror.example.org.", 0, dns.rdataclass.IN, "AAAA", "2001:DB8::1")

        for sender in (self.sendUDPQuery, self.sendTCPQuery):
            for expected in (expected_a, expected_aaaa):
                query = dns.message.make_query(expected.name, expected.rdtype, use_edns=True, want_dnssec=True)
                self.assertSignedAnswer(sender(query), expected, keys)

            query = dns.message.make_query("noerror.example.org", "ANY", use_edns=True, want_dnssec=True)
            res = sender(query)
            self.assertSignedAnswer(res, expected_a, keys)
            self.assertSignedAnswer(res, expected_aaaa, keys)

        query = dns.message.make_query("noerror.example.org", "A", use_edns=True)
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertAnyRRsetInAnswer(res, [expected_a])
        self.assertNoRRSIGsInAnswer(res)

    def testNoDataDNSSEC(self):
        keys = self.getZoneKeys()
        name = dns.name.from_text("v4only.example.org.")

        expected_a = dns.rrset.from_text(name, 0, dns.rdataclass.IN, "A", "192.0.2.4")
        query = dns.message.make_query(name, "A", use_edns=True, want_dnssec=True)
        self.assertSignedAnswer(self.sendUDPQuery(query), expected_a, keys)

        for sender in (self.sendUDPQuery, self.sendTCPQuery):
            query = dns.message.make_query(name, "AAAA", use_edns=True, want_dnssec=True)
            res = sender(query)
            self.assertRcodeEqual(res, dns.rcode.NOERROR)
            self.assertAnswerEmpty(res)
            self.assertAuthorityHasSOA(res)
            types = self.getNSECTypes(res, name, keys)
            self.assertIn("A", types)
            self.assertIn("TXT", types)
            self.assertNotIn("AAAA", types)

        # NODATA for other types keeps both address types in the bitmap
        query = dns.message.make_query(name, "MX", use_edns=True, want_dnssec=True)
        res = self.sendUDPQuery(query)
        self.assertRcodeEqual(res, dns.rcode.NOERROR)
        self.assertAnswerEmpty(res)
        types = self.getNSECTypes(res, name, keys)
        self.assertIn("A", types)
        self.assertIn("AAAA", types)

    def testServFailDNSSEC(self):
        for qname in ("servfail.example.org", "nxd.example.org"):
            for qtype in ("A", "AAAA", "ANY"):
                query = dns.message.make_query(qname, qtype, use_edns=True, want_dnssec=True)
                for sender in (self.sendUDPQuery, self.sendTCPQuery):
                    self.assertRcodeEqual(sender(query), dns.rcode.SERVFAIL)

    def testCacheDNSSEC(self):
        keys = self.getZoneKeys()
        expected_a = dns.rrset.from_text("cached.example.org.", 0, dns.rdataclass.IN, "A", "192.0.2.5")
        countKey = ("cached.example.com.", dns.rdatatype.A)
        before = aliasQueryCount.get(countKey, 0)
        query = dns.message.make_query("cached.example.org", "A", use_edns=True, want_dnssec=True)
        for _ in range(3):
            res = self.sendUDPQuery(query)
            self.assertSignedAnswer(res, expected_a, keys)
            self.assertLessEqual(res.answer[0].ttl, 60)
        self.assertEqual(aliasQueryCount.get(countKey), before + 1)

    def testCacheUnsigned(self):
        expected_a = dns.rrset.from_text("cachedunsigned.example.org.", 0, dns.rdataclass.IN, "A", "192.0.2.7")
        countKey = ("cachedunsigned.example.com.", dns.rdatatype.A)
        before = aliasQueryCount.get(countKey, 0)
        query = dns.message.make_query("cachedunsigned.example.org", "A")
        for _ in range(3):
            res = self.sendUDPQuery(query)
            self.assertRcodeEqual(res, dns.rcode.NOERROR)
            self.assertAnyRRsetInAnswer(res, [expected_a])
            self.assertNoRRSIGsInAnswer(res)
        self.assertEqual(aliasQueryCount.get(countKey), before + (1 if self._unsignedCached else 3))

    def testCacheECSScopeDNSSEC(self):
        keys = self.getZoneKeys()
        expected_a = dns.rrset.from_text("cachedscoped.example.org.", 0, dns.rdataclass.IN, "A", "192.0.2.6")
        countKey = ("cachedscoped.example.com.", dns.rdatatype.A)
        before = aliasQueryCount.get(countKey, 0)
        # the first answer's /22 scope is 1.2.0.0/22: 1.2.1.0/24 is inside it, 1.2.4.0/24 is not
        for subnet, expectedCount in (("1.2.3.0", 1), ("1.2.1.0", 1), ("1.2.4.0", 2)):
            ecso = clientsubnetoption.ClientSubnetOption(subnet, 24)
            query = dns.message.make_query(
                "cachedscoped.example.org", "A", use_edns=True, want_dnssec=True, options=[ecso]
            )
            res = self.sendUDPQuery(query)
            self.assertSignedAnswer(res, expected_a, keys)
            self.assertEqual(res.options[0].scope, 22)
            self.assertEqual(aliasQueryCount.get(countKey), before + expectedCount)

    def testECSDNSSEC(self):
        keys = self.getZoneKeys()
        expected_a = dns.rrset.from_text("subnet.example.org.", 0, dns.rdataclass.IN, "A", "192.0.2.1")

        ecso = clientsubnetoption.ClientSubnetOption("1.2.3.0", 24)
        ecso2 = clientsubnetoption.ClientSubnetOption("1.2.3.0", 24, 22)
        query = dns.message.make_query("subnet.example.org", "A", use_edns=True, want_dnssec=True, options=[ecso])
        res = self.sendUDPQuery(query)
        self.assertSignedAnswer(res, expected_a, keys)
        self.assertEqual(res.options[0], ecso2)

    def testECSNoneDNSSEC(self):
        keys = self.getZoneKeys()
        expected_a = dns.rrset.from_text("noerror.example.org.", 0, dns.rdataclass.IN, "A", "192.0.2.1")

        ecso = clientsubnetoption.ClientSubnetOption("1.2.3.0", 24)
        ecso2 = clientsubnetoption.ClientSubnetOption("1.2.3.0", 24, 0)
        query = dns.message.make_query("noerror.example.org", "A", use_edns=True, want_dnssec=True, options=[ecso])
        res = self.sendUDPQuery(query)
        self.assertSignedAnswer(res, expected_a, keys)
        self.assertEqual(res.options[0], ecso2)


class TestALIASProxy(TestALIAS):
    """Unsigned ALIAS answers through the DNS proxy, as before the ALIAS target cache"""

    _config_template = TestALIAS._config_template + "alias-cache-unsigned=no\n"
    _unsignedCached = False


class AliasUDPResponder(DatagramProtocol):
    def datagramReceived(self, datagram, address):
        request = dns.message.from_wire(datagram)
        response = dns.message.make_response(request)
        response.use_edns(edns=False)
        response.flags |= dns.flags.RA

        question = request.question[0]
        name = question.name
        name_text = name.to_text()

        if name_text in ('noerror.example.com.', 'subnet.example.com.', 'subnetwrong.example.com.'):

            do_ecs = False
            do_ecs_wrong = False
            if name_text == 'subnet.example.com.':
                do_ecs = True
            elif name_text == 'subnetwrong.example.com.':
                do_ecs = True
                do_ecs_wrong = True

            response.set_rcode(dns.rcode.NOERROR)
            if question.rdtype in [dns.rdatatype.A,
                                              dns.rdatatype.ANY]:
                response.answer.append(
                    dns.rrset.from_text(
                        name,
                        0, dns.rdataclass.IN, 'A', '192.0.2.1'))

            if question.rdtype in [dns.rdatatype.AAAA,
                                              dns.rdatatype.ANY]:
                response.answer.append(
                    dns.rrset.from_text(name,
                                        0, dns.rdataclass.IN, 'AAAA',
                                        '2001:DB8::1'))

            if do_ecs:
                if request.options[0].family == clientsubnetoption.FAMILY_IPV4:
                    ecso = clientsubnetoption.ClientSubnetOption('5.6.7.0' if do_ecs_wrong else '1.2.3.0', 24, 22)
                else:
                    ecso = clientsubnetoption.ClientSubnetOption('2600::' if do_ecs_wrong else '2001:db8:db6:db5::', 64, 48)
                response.use_edns(edns=True, options=[ecso])

        aliasQueryCount[(name_text, question.rdtype)] = aliasQueryCount.get((name_text, question.rdtype), 0) + 1

        if name_text == "cached.example.com." and question.rdtype == dns.rdatatype.A:
            response.answer.append(dns.rrset.from_text(name, 60, dns.rdataclass.IN, "A", "192.0.2.5"))

        if name_text == "cachedunsigned.example.com." and question.rdtype == dns.rdatatype.A:
            response.answer.append(dns.rrset.from_text(name, 60, dns.rdataclass.IN, "A", "192.0.2.7"))

        if name_text == "cachedscoped.example.com." and question.rdtype == dns.rdatatype.A:
            response.answer.append(dns.rrset.from_text(name, 60, dns.rdataclass.IN, "A", "192.0.2.6"))
            source = request.options[0]
            ecso = clientsubnetoption.ClientSubnetOption(str(ipaddress.ip_address(source.ip)), source.mask, 22)
            response.use_edns(edns=True, options=[ecso])

        if name_text == "v4only.example.com.":
            response.set_rcode(dns.rcode.NOERROR)
            if question.rdtype in [dns.rdatatype.A, dns.rdatatype.ANY]:
                response.answer.append(dns.rrset.from_text(name, 0, dns.rdataclass.IN, "A", "192.0.2.4"))

        if name_text == "nxd.example.com.":
            response.set_rcode(dns.rcode.NXDOMAIN)
            response.authority.append(
                dns.rrset.from_text(
                    'example.com.',
                    0, dns.rdataclass.IN, 'SOA', 'ns1.example.com. hostmaster.example.com. 2018062101 1 2 3 4'))

        if name_text == 'servfail.example.com.':
            response.set_rcode(dns.rcode.SERVFAIL)

        self.transport.write(response.to_wire(max_size=65535), address)
