"""
Populate UniRide with synthetic GIKI pilot demonstration data (SRS LG-1, Section 2.7 Dependency 3).
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Booking,
    Message,
    Notification,
    ProviderProfile,
    Report,
    Ride,
    User,
)
from core.services import record_audit


class Command(BaseCommand):
    help = 'Seed synthetic demo accounts, verified providers, rides, bookings, messages, and moderation items.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--reset',
            action='store_true',
            help='Delete existing domain records before seeding.',
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if options['reset']:
            Message.objects.all().delete()
            Booking.objects.all().delete()
            Ride.objects.all().delete()
            Notification.objects.all().delete()
            Report.objects.all().delete()
            ProviderProfile.objects.all().delete()
            User.objects.all().delete()
            self.stdout.write(self.style.WARNING('Cleared existing demo data.'))

        if User.objects.filter(email='admin@uniride.local').exists():
            self.stdout.write(self.style.NOTICE('Demo data already present. Use --reset to recreate.'))
            return

        now = timezone.now()

        admin_user = User.objects.create_superuser(
            email='admin@uniride.local',
            name='Campus Moderator (Admin)',
            password='AdminPass123!',
            role_admin=True,
            role_traveler=True,
            pilot_consent=True,
        )

        carpool_provider = User.objects.create_user(
            email='hamza.provider@giki.edu.pk',
            name='Hamza Ali (Carpool)',
            password='DemoPass123!',
            role_traveler=True,
            role_provider=True,
            contact_preference='In-App Messaging',
            pilot_consent=True,
        )
        ProviderProfile.objects.create(
            user=carpool_provider,
            provider_type=ProviderProfile.ProviderType.CARPOOL,
            institutional_email='hamza.provider@giki.edu.pk',
            service_description='Weekend personal sedan trips between GIKI and Islamabad / Lahore.',
            verification_status=ProviderProfile.VerificationStatus.APPROVED,
            verified_by=admin_user,
            verified_at=now - timedelta(days=5),
            check_method='Manual Admin Check',
            email_verified=True,
            email_verified_at=now - timedelta(days=5),
        )

        van_provider = User.objects.create_user(
            email='topi.express@giki.edu.pk',
            name='Topi Express Vans',
            password='DemoPass123!',
            role_traveler=False,
            role_provider=True,
            contact_preference='Campus Meetup Point Notes',
            pilot_consent=True,
        )
        ProviderProfile.objects.create(
            user=van_provider,
            provider_type=ProviderProfile.ProviderType.TRANSPORT_SERVICE,
            institutional_email='topi.express@giki.edu.pk',
            service_description='Scheduled Hiace and Coaster shuttles between GIKI and major cities.',
            verification_status=ProviderProfile.VerificationStatus.APPROVED,
            verified_by=admin_user,
            verified_at=now - timedelta(days=7),
            check_method='Manual Admin Check',
        )

        pending_provider = User.objects.create_user(
            email='sara.pending@giki.edu.pk',
            name='Sara Tariq (Pending)',
            password='DemoPass123!',
            role_traveler=True,
            role_provider=True,
            pilot_consent=True,
        )
        ProviderProfile.objects.create(
            user=pending_provider,
            provider_type=ProviderProfile.ProviderType.CARPOOL,
            institutional_email='sara.pending@giki.edu.pk',
            service_description='Occasional Friday Islamabad carpool.',
            verification_status=ProviderProfile.VerificationStatus.PENDING,
        )

        traveler_ayesha = User.objects.create_user(
            email='ayesha.traveler@giki.edu.pk',
            name='Ayesha Khan',
            password='DemoPass123!',
            role_traveler=True,
            contact_preference='In-App Messaging',
            pilot_consent=True,
        )

        traveler_zain = User.objects.create_user(
            email='zain.traveler@giki.edu.pk',
            name='Zain Raza',
            password='DemoPass123!',
            role_traveler=True,
            contact_preference='Institutional Email',
            pilot_consent=True,
        )

        ride1 = Ride.objects.create(
            provider=carpool_provider,
            origin='GIKI (Topi)',
            destination='Islamabad',
            pickup_point='GIKI Main Gate',
            departure=now + timedelta(days=1, hours=4),
            vehicle_type='Sedan',
            capacity=3,
            price_per_seat=1200,
            notes='1 medium backpack per seat. Zero Sector F-8 drop-off available.',
            status=Ride.Status.ACTIVE,
        )

        ride2 = Ride.objects.create(
            provider=van_provider,
            origin='GIKI (Topi)',
            destination='Lahore',
            pickup_point='Hostels',
            departure=now + timedelta(days=2, hours=2),
            vehicle_type='Hiace Van',
            capacity=12,
            price_per_seat=2400,
            notes='Departs outside Hostel 11 gate. Drops at Thokar Niaz Baig.',
            status=Ride.Status.ACTIVE,
        )

        ride3 = Ride.objects.create(
            provider=van_provider,
            origin='GIKI (Topi)',
            destination='Rawalpindi',
            pickup_point='Academic Block',
            departure=now + timedelta(days=1, hours=6),
            vehicle_type='Hiace Van',
            capacity=10,
            price_per_seat=1100,
            notes='Faizabad & Saddar drop-offs.',
            status=Ride.Status.ACTIVE,
        )

        ride4 = Ride.objects.create(
            provider=carpool_provider,
            origin='GIKI (Topi)',
            destination='Peshawar',
            pickup_point='GIKI Main Gate',
            departure=now + timedelta(days=3, hours=3),
            vehicle_type='Hatchback',
            capacity=3,
            price_per_seat=1000,
            notes='Motorway M-1 direct route to Hayatabad.',
            status=Ride.Status.ACTIVE,
        )

        ride5 = Ride.objects.create(
            provider=van_provider,
            origin='GIKI (Topi)',
            destination='Faisalabad',
            pickup_point='Hostels',
            departure=now + timedelta(days=4, hours=1),
            vehicle_type='Coaster / Bus',
            capacity=24,
            price_per_seat=2600,
            notes='Semester break express shuttle.',
            status=Ride.Status.ACTIVE,
        )

        ride6 = Ride.objects.create(
            provider=carpool_provider,
            origin='Islamabad',
            destination='GIKI (Topi)',
            pickup_point='F-10 Markaz',
            departure=now + timedelta(days=2, hours=9),
            vehicle_type='Sedan',
            capacity=2,
            price_per_seat=1250,
            notes='Sunday evening return trip to campus.',
            status=Ride.Status.FULL,
        )

        Ride.objects.create(
            provider=van_provider,
            origin='GIKI (Topi)',
            destination='Karachi',
            pickup_point='GIKI Main Gate',
            departure=now + timedelta(days=6, hours=5),
            vehicle_type='Coaster / Bus',
            capacity=30,
            price_per_seat=5500,
            notes='Long-distance holiday coach coordination.',
            status=Ride.Status.ACTIVE,
        )

        # Past completed ride for realistic history
        past_ride = Ride.objects.create(
            provider=carpool_provider,
            origin='GIKI (Topi)',
            destination='Abbottabad',
            pickup_point='Academic Block',
            departure=now - timedelta(days=2),
            vehicle_type='Sedan',
            capacity=3,
            price_per_seat=1300,
            status=Ride.Status.COMPLETED,
        )

        # Confirmed & Pending Bookings
        Booking.objects.create(
            ride=ride1,
            traveler=traveler_ayesha,
            seats=2,
            status=Booking.Status.CONFIRMED,
            agreed_price_per_seat=1200,
            agreed_total=2400,
            payment_marker=Booking.PaymentMarker.UNPAID,
        )
        Booking.objects.create(
            ride=ride1,
            traveler=traveler_zain,
            seats=1,
            status=Booking.Status.PENDING,
            agreed_price_per_seat=1200,
            agreed_total=1200,
        )
        Booking.objects.create(
            ride=ride6,
            traveler=traveler_ayesha,
            seats=2,
            status=Booking.Status.CONFIRMED,
            agreed_price_per_seat=1250,
            agreed_total=2500,
            payment_marker=Booking.PaymentMarker.PAID,
            payment_marked_at=now - timedelta(hours=3),
        )
        Booking.objects.create(
            ride=past_ride,
            traveler=traveler_zain,
            seats=1,
            status=Booking.Status.CONFIRMED,
            agreed_price_per_seat=1300,
            agreed_total=1300,
            payment_marker=Booking.PaymentMarker.PAID,
            payment_marked_at=now - timedelta(days=2),
        )

        # Contextual Messages
        Message.objects.create(
            ride=ride1,
            thread_traveler=traveler_ayesha,
            sender=traveler_ayesha,
            recipient=carpool_provider,
            body='Assalam-o-Alaikum! Will we leave sharply from GIKI Main Gate?',
        )
        Message.objects.create(
            ride=ride1,
            thread_traveler=traveler_ayesha,
            sender=carpool_provider,
            recipient=traveler_ayesha,
            body='Walaikum Assalam! Yes, please arrive 10 minutes early near the Main Gate barrier.',
        )

        # Notifications
        Notification.objects.create(
            user=carpool_provider,
            type=Notification.Type.BOOKING_REQUEST,
            text='Zain Raza requested 1 seat for GIKI (Topi) -> Islamabad.',
            link=reverse('core:provider_dashboard'),
        )
        Notification.objects.create(
            user=traveler_ayesha,
            type=Notification.Type.BOOKING_ACCEPTED,
            text='Your 2-seat booking for GIKI (Topi) -> Islamabad was confirmed at Rs. 1,200/seat.',
            link=reverse('core:my_bookings'),
        )
        Notification.objects.create(
            user=admin_user,
            type=Notification.Type.VERIFICATION_DECISION,
            text='Sara Tariq submitted a new provider verification request.',
            link=reverse('core:admin_console'),
        )

        # Sample Open Report for Admin Console
        Report.objects.create(
            reporter=traveler_zain,
            target_type=Report.TargetType.RIDE,
            target_id=ride3.pk,
            reason_category=Report.ReasonCategory.PRICING,
            description='Sample synthetic report: verify listed stopover note clarity.',
            status=Report.Status.OPEN,
        )

        record_audit(
            admin_user,
            'DEMO_SEED',
            'UniRide Pilot Dataset',
            reason='Populated synthetic accounts, verified providers, rides, bookings, and sample moderation items.',
        )

        self.stdout.write(self.style.SUCCESS('UniRide synthetic demo data seeded successfully!'))
        self.stdout.write('Demo Credentials:')
        self.stdout.write('  Admin:             admin@uniride.local / AdminPass123!')
        self.stdout.write('  Verified Carpool:  hamza.provider@giki.edu.pk / DemoPass123!')
        self.stdout.write('  Verified Van:      topi.express@giki.edu.pk / DemoPass123!')
        self.stdout.write('  Pending Provider:  sara.pending@giki.edu.pk / DemoPass123!')
        self.stdout.write('  Traveler 1:        ayesha.traveler@giki.edu.pk / DemoPass123!')
        self.stdout.write('  Traveler 2:        zain.traveler@giki.edu.pk / DemoPass123!')
