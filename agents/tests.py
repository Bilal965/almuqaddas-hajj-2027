"""Tests for Agent Management, RBAC, inactive agent lifecycle, API lookup, reports, exports, and multi-tenant isolation."""
import datetime
from decimal import Decimal
from django.urls import reverse

from accounts.models import CustomUser
from agents.models import Agent
from bookings.models import Booking
from hajis.models import Haji
from packages.models import Package
from platform_core.tenant_provisioning import TenantProvisioningService
from tenant_core.state import use_tenant
from tenant_core.test_utils import MultiTenantTestCase


class AgentManagementTests(MultiTenantTestCase):
    def setUp(self):
        super().setUp()
        self.admin = CustomUser.objects.create_user(
            username='ag_admin', password='Password123!', role=CustomUser.ROLE_SUPER_ADMIN
        )
        self.booker = CustomUser.objects.create_user(
            username='ag_booker', password='Password123!', role=CustomUser.ROLE_BOOKING_STAFF
        )
        self.accounts = CustomUser.objects.create_user(
            username='ag_acct', password='Password123!', role=CustomUser.ROLE_ACCOUNTS_STAFF
        )
        self.pkg = Package.objects.create(
            name='Silver Umrah',
            category=Package.CATEGORY_ECONOMY,
            duration='15 Days',
            standard_rate=Decimal('250000.00'),
        )

    def test_agent_id_autogeneration_crud_and_rbac(self):
        # Accounts staff and Booking staff cannot create or modify Agent master records
        for non_mgr in (self.accounts, self.booker):
            self.client.force_login(non_mgr)
            self.assertEqual(self.client.get(reverse('agents:create')).status_code, 403)

        # Admin / Manager can create an agent -> AG-0001 auto-generated
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse('agents:create'),
            {
                'name': 'Farhan Desk',
                'contact_number': '+91 9820111222',
                'alternate_contact_number': '022-23456789',
                'email': 'farhan@agency.local',
                'agency_name': 'Bhendi Bazar Desk',
                'address': 'Shop 12, Minara Masjid Road, Mumbai',
                'is_active': 'on',
                'remarks': 'Senior Hajj partner',
            },
        )
        ag1 = Agent.objects.get(name='Farhan Desk')
        self.assertRedirects(resp, reverse('agents:detail', kwargs={'pk': ag1.pk}))
        self.assertEqual(ag1.agent_id, 'AG-0001')
        self.assertTrue(ag1.is_active)

        # Second agent gets AG-0002
        ag2 = Agent.objects.create(name='Salman Travels', contact_number='+91 9820111333')
        self.assertEqual(ag2.agent_id, 'AG-0002')

        # Edit agent
        edit_resp = self.client.post(
            reverse('agents:edit', kwargs={'pk': ag1.pk}),
            {
                'name': 'Farhan Lead',
                'contact_number': '+91 9820111999',
                'agency_name': 'Bhendi Bazar Hub',
                'is_active': 'on',
            },
        )
        self.assertRedirects(edit_resp, reverse('agents:detail', kwargs={'pk': ag1.pk}))
        ag1.refresh_from_db()
        self.assertEqual(ag1.name, 'Farhan Lead')

        # Booking Staff can use lookup API returning DB contact_number
        self.client.force_login(self.booker)
        api_resp = self.client.get(reverse('agents:info_json', kwargs={'pk': ag1.pk}))
        self.assertEqual(api_resp.status_code, 200)
        self.assertEqual(api_resp.json()['contact_number'], '+919820111999')

    def test_inactive_agent_preserved_for_existing_haji_but_blocked_for_new_registration(self):
        ag = Agent.objects.create(name='Imran Agent', contact_number='+91 9820555666')
        haji = Haji.objects.create(
            full_name='Bilal',
            surname='Ansari',
            contact_number='+91 9820777888',
            city='Mumbai',
            country='India',
            passport_number='K1234567',
            pan_number='BILAL1234A',
            aadhaar_number='333344445555',
        )
        booking = Booking.objects.create(
            haji=haji,
            package=self.pkg,
            agent=ag,
            package_name_snapshot=self.pkg.name,
            package_rate_snapshot=self.pkg.standard_rate,
            agreement_amount=Decimal('250000.00'),
        )

        # Deactivate agent via toggle endpoint
        self.client.force_login(self.admin)
        self.client.post(reverse('agents:toggle', kwargs={'pk': ag.pk}))
        ag.refresh_from_db()
        self.assertFalse(ag.is_active)

        # Existing booking preserves inactive agent on profile page
        booking.refresh_from_db()
        self.assertEqual(booking.agent_id, ag.pk)
        detail_resp = self.client.get(reverse('hajis:detail', kwargs={'pk': haji.pk}))
        self.assertContains(detail_resp, ag.name)
        self.assertContains(detail_resp, ag.contact_number)

        # Booking Staff cannot select inactive agent for NEW registration
        self.client.force_login(self.booker)
        bad_new = self.client.post(
            reverse('hajis:create'),
            {
                'full_name': 'New',
                'surname': 'Pilgrim',
                'contact_number': '+91 9820777999',
                'city': 'Mumbai',
                'country': 'India',
                'passport_number': 'K1234568',
                'pan_number': 'NEWPI1234B',
                'aadhaar_number': '333344445556',
                'agent': ag.pk,
                'package': self.pkg.pk,
                'package_rate': '250000.00',
                'agreement_amount': '250000.00',
                'room_sharing': '4 Sharing (Quad)',
                'booking_date': datetime.date.today().isoformat(),
            },
        )
        self.assertEqual(bad_new.status_code, 200)
        self.assertIn('agent', bad_new.context['form'].errors)

    def test_agent_reports_filters_exports_and_cross_tenant_isolation(self):
        ag = Agent.objects.create(name='Rashid Partner', contact_number='+91 9811122233')
        haji = Haji.objects.create(
            full_name='Sameer',
            surname='Shaikh',
            contact_number='+91 9811122244',
            city='Mumbai',
            country='India',
            passport_number='R7654321',
            pan_number='SAMER1234C',
            aadhaar_number='444455556666',
        )
        Booking.objects.create(
            haji=haji,
            package=self.pkg,
            agent=ag,
            package_name_snapshot=self.pkg.name,
            package_rate_snapshot=self.pkg.standard_rate,
            agreement_amount=Decimal('240000.00'),
        )

        self.client.force_login(self.admin)
        rep_resp = self.client.get(reverse('agents:reports'))
        self.assertEqual(rep_resp.status_code, 200)
        self.assertEqual(rep_resp.context['grand_booking'], Decimal('240000.00'))
        self.assertContains(rep_resp, reverse('hajis:list') + f'?agent={ag.pk}')

        # Agent Filter in Haji List shows assigned Haji
        filtered_list = self.client.get(reverse('hajis:list'), {'agent': str(ag.pk)})
        self.assertEqual(list(filtered_list.context['page_obj']), [haji])

        # Excel & PDF exports for Agents List & Agent Reports
        for url_name in ('agents:list', 'agents:reports'):
            for fmt, magic in (('excel', b'PK'), ('pdf', b'%PDF-')):
                exp_resp = self.client.get(reverse(url_name), {'export': fmt})
                self.assertEqual(exp_resp.status_code, 200)
                self.assertTrue(exp_resp.content.startswith(magic))

        # Cross-tenant isolation: Tenant B cannot access Tenant A's agents
        comp2 = TenantProvisioningService.provision_company(
            name='Hijaz Journeys',
            short_name='Hijaz',
            slug='hijaz_journeys',
            subdomain='hijaz',
            official_email='hijaz@test.local',
            country='India',
            plan=self.plan,
            admin_username='hijaz_admin',
            admin_password='HijazPassword123!',
        )
        with use_tenant(comp2):
            self.assertEqual(Agent.objects.count(), 0)
            u2 = CustomUser.objects.get(username='hijaz_admin')

        self.client.defaults['HTTP_HOST'] = 'hijaz.localhost'
        self.client.force_login(u2)
        self.assertEqual(self.client.get(reverse('agents:detail', kwargs={'pk': ag.pk})).status_code, 404)
        self.assertEqual(self.client.get(reverse('agents:info_json', kwargs={'pk': ag.pk})).status_code, 404)
