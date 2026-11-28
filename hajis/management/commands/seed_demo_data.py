"""Optional management command to populate sample packages and staff/pilgrim records for evaluation."""
from datetime import date, timedelta
from decimal import Decimal
from django.core.management.base import BaseCommand
from django.db import transaction

from accounts.models import CustomUser
from bookings.models import Booking
from hajis.models import Haji
from packages.models import Package
from payments.services import record_payment


class Command(BaseCommand):
    help = 'Optional: Seed sample packages, staff roles, and demo Hajis for evaluation.'

    @transaction.atomic
    def handle(self, *args, **options):
        # Create sample packages if none exist
        packages_data = [
            ('Deluxe Long Package', Package.CATEGORY_DELUXE, '40 Days', Decimal('575000.00'),
             '4-Star Makkah & Madinah hotels near Haram, direct flights, full board Indian meals.'),
            ('Economy Hajj Package', Package.CATEGORY_ECONOMY, '40 Days', Decimal('450000.00'),
             'Shuttle-assisted Aziziya & Madinah accommodation, guided Manasik, full meals.'),
            ('Super Deluxe Short Package', Package.CATEGORY_SUPER_DELUXE, '20 Days', Decimal('680000.00'),
             '5-Star Haram-facing hotels, executive coach transfers, VIP Mina tent.'),
            ('Ramadan Umrah Deluxe', Package.CATEGORY_DELUXE, '15 Days', Decimal('165000.00'),
             'Last Ashra Ramadan Umrah with Suhoor & Iftar, Ziyarat included.'),
        ]
        pkgs = []
        for name, cat, dur, rate, desc in packages_data:
            pkg, _ = Package.objects.get_or_create(
                name=name,
                defaults={'category': cat, 'duration': dur, 'standard_rate': rate, 'description': desc},
            )
            pkgs.append(pkg)

        # Ensure sample staff users for testing roles (only if missing)
        staff_specs = [
            ('manager', 'manager@almuqaddas.local', CustomUser.ROLE_MANAGER, 'Tariq', 'Aziz', 'Manager@1234'),
            ('booking_staff', 'booking@almuqaddas.local', CustomUser.ROLE_BOOKING_STAFF, 'Salma', 'Shaikh', 'Booking@1234'),
            ('accounts_staff', 'accounts@almuqaddas.local', CustomUser.ROLE_ACCOUNTS_STAFF, 'Imran', 'Patel', 'Accounts@1234'),
        ]
        actor = CustomUser.objects.filter(is_superuser=True).first()
        for uname, email, role, fn, ln, pw in staff_specs:
            user, created = CustomUser.objects.get_or_create(
                username=uname,
                defaults={'email': email, 'role': role, 'first_name': fn, 'last_name': ln},
            )
            if created:
                user.set_password(pw)
                user.save()
            if actor is None:
                actor = user

        if Haji.objects.exists():
            self.stdout.write(self.style.WARNING('Haji records already exist; skipping sample Haji creation.'))
            return

        today = date.today()
        sample_hajis = [
            ('Mohammed Ahmed', 'Khan', '+91 9820112233', 'Z4412981', 'Mumbai, Maharashtra', pkgs[0],
             Decimal('575000.00'), '4 Sharing (Quad)', today - timedelta(days=20), [
                 ('Bank Transfer', today - timedelta(days=18), 'UTR20260001', Decimal('200000.00')),
                 ('UPI', today - timedelta(days=5), 'UPI99110022', Decimal('100000.00')),
             ]),
            ('Fatima Begum', 'Siddiqui', '+91 9820445566', 'K8831092', 'Pune, Maharashtra', pkgs[2],
             Decimal('665000.00'), '2 Sharing (Double)', today - timedelta(days=25), [
                 ('Bank Transfer', today - timedelta(days=22), 'UTR20260009', Decimal('665000.00')),
             ]),
            ('Abdul Rahman', 'Ansari', '+91 9819778899', 'M7740123', 'Surat, Gujarat', pkgs[1],
             Decimal('450000.00'), '5 Sharing (Quint)', today - timedelta(days=10), []),
        ]

        for fn, sn, phone, pp, addr, pkg, agreed, sharing, bdate, txns in sample_hajis:
            haji = Haji.objects.create(
                full_name=fn,
                surname=sn,
                contact_number=phone,
                full_address=addr,
                passport_number=pp,
                created_by=actor,
                updated_by=actor,
            )
            booking = Booking.objects.create(
                haji=haji,
                package=pkg,
                package_name_snapshot=pkg.name,
                package_rate_snapshot=pkg.standard_rate,
                agreement_amount=agreed,
                room_sharing=sharing,
                booking_date=bdate,
                created_by=actor,
                updated_by=actor,
            )
            booking.recalculate_financials()
            for mode, tdate, ref, amt in txns:
                record_payment(
                    booking=booking,
                    payment_mode=mode,
                    transaction_date=tdate,
                    amount=amt,
                    user=actor,
                    reference_no=ref,
                    remarks='Demo seed payment',
                )

        self.stdout.write(self.style.SUCCESS('Optional demo packages, staff roles, and sample Hajis seeded successfully.'))
