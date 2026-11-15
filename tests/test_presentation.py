import unittest
from tracegrid_server.domain.presentation import agent_name, agent_location


class AgentPresentationTests(unittest.TestCase):
    def test_names_follow_primary_interface(self):
        network = {'interfaces': [{'ip': '192.168.50.1', 'cidr': '192.168.50.0/24'},
                                  {'ip': '10.2.0.2', 'cidr': '10.2.0.0/24', 'defaultRoute': True}]}
        self.assertEqual(agent_name(network), '10.2.0.0/24')
        self.assertEqual(agent_location(network)['address'], '10.2.0.2')

    def test_no_network_does_not_invent_an_address(self):
        self.assertEqual(agent_name({}), '等待网络上报')
