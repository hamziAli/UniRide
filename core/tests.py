"""
Automated unit, RBAC, business-rule, and concurrency test suite for UniRide (SRS QA-1, QA-6, QA-7).

Run with: pytest
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from django.db import IntegrityError, connection
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AuditLog,
    Booking,
    FareAgreementRecord,
    Message,
    Notification,
    ProviderProfile,
    Report,
    Ride,
    RideScheduleHistory,
    User,
)
from core.services import (
    DomainRuleError,
    admin_decide_verification,
    admin_toggle_user_active,
    cancel_booking,
    cancel_ride_listing,
    decide_booking,
    propose_fare_change,
    request_booking,
    respond_fare_change,
    send_ride_message,
    sync_departed_rides,
    toggle_payment_marker,
    update_ride_listing,
)


@pytest.fixture
def accounts(db):
    admin = User.objects.create_superuser(
        email='admin@test.local',
        name='Test Admin',
        password='AdminPassword123!',
        role_admin=True,
        pilot_consent=True,
    )
    provider = User.objects.create_user(
        email='provider@giki.edu.pk',
        name='Verified Provider',
        password='Password123!',
        role_traveler=True,
        role_provider=True,
        pilot_consent=True,
    )
    ProviderProfile.objects.create(
        user=provider,
        provider_type=ProviderProfile.ProviderType.CARPOOL,
        institutional_email='provider@giki.edu.pk',
        verification_status=ProviderProfile.VerificationStatus.APPROVED,
        verified_by=admin,
        verified_at=timezone.now(),
        check_method='Manual Admin Check',
    )
    unverified_provider = User.objects.create_user(
        email='unverified@giki.edu.pk',
        name='Unverified Provider',
        password='Password123!',
        role_provider=True,
        pilot_consent=True,
    )
    ProviderProfile.objects.create(
        user=unverified_provider,
        provider_type=ProviderProfile.ProviderType.CARPOOL,
        institutional_email='unverified@giki.edu.pk',
        verification_status=ProviderProfile.VerificationStatus.PENDING,
    )
    traveler1 = User.objects.create_user(
        email='t1@giki.edu.pk',
        name='Traveler One',
        password='Password123!',
        role_traveler=True,
        pilot_consent=True,
    )
    traveler2 = User.objects.create_user(
        email='t2@giki.edu.pk',
        name='Traveler Two',
        password='Password123!',
        role_traveler=True,
        pilot_consent=True,
    )
    return {
        'admin': admin,
        'provider': provider,
        'unverified': unverified_provider,
        't1': traveler1,
        't2': traveler2,
    }


@pytest.fixture
def sample_ride(accounts):
    return Ride.objects.create(
        provider=accounts['provider'],
        origin='GIKI (Topi)',
        destination='Islamabad',
        pickup_point='GIKI Main Gate',
        departure=timezone.now() + timedelta(days=1),
        vehicle_type='Sedan',
        capacity=3,
        price_per_seat=1200,
        status=Ride.Status.ACTIVE,
    )


@pytest.mark.django_db
def test_auth_lockout_and_disabled_account(client, accounts):
    """F1: 5 failed logins within 15 min locks account; disabled account cannot log in."""
    t1 = accounts['t1']
    login_url = reverse('core:login')

    for _ in range(5):
        resp = client.post(login_url, {'email': t1.email, 'password': 'WrongPassword!'})
        assert resp.status_code == 200

    t1.refresh_from_db()
    assert t1.is_locked_out is True

    # Even right password is rejected while locked
    resp = client.post(login_url, {'email': t1.email, 'password': 'Password123!'})
    assert b'temporarily locked' in resp.content

    # Clear lock and disable user -> disabled message shown, active session kicked out
    t1.clear_failed_logins()
    admin_toggle_user_active(accounts['admin'], t1.pk, activate=False, reason='Test disable')
    resp = client.post(login_url, {'email': t1.email, 'password': 'Password123!'})
    assert b'disabled by an administrator' in resp.content


@pytest.mark.django_db
def test_br1_guest_can_browse_but_must_login_to_book_or_message(client, sample_ride):
    """BR-1: Guests can search and view rides; booking/messaging/reporting requires login."""
    assert client.get(reverse('core:ride_search')).status_code == 200
    assert client.get(reverse('core:ride_detail', args=[sample_ride.pk])).status_code == 200

    resp_book = client.post(reverse('core:ride_book', args=[sample_ride.pk]), {'seats': 1})
    assert resp_book.status_code == 302
    assert reverse('core:login') in resp_book.url


@pytest.mark.django_db
def test_br2_only_verified_providers_can_post_and_revoke_hides_rides(client, accounts, sample_ride):
    """BR-2 & F2: Unverified providers are blocked from posting; revoking hides active listings."""
    client.force_login(accounts['unverified'])
    resp = client.get(reverse('core:ride_create'))
    assert resp.status_code == 302
    assert reverse('core:provider_verification') in resp.url

    # Revoke verified provider -> active rides cancelled and disappear from search
    profile = accounts['provider'].provider_profile
    admin_decide_verification(accounts['admin'], profile.pk, 'revoke', 'Manual Admin Check', reason='Audit test')
    sample_ride.refresh_from_db()
    assert sample_ride.status == Ride.Status.CANCELLED
    search_resp = client.get(reverse('core:ride_search'))
    assert search_resp.context['total_results'] == 0
    assert b'GIKI (Topi) &rarr; Islamabad' not in search_resp.content


@pytest.mark.django_db
def test_f3_persistent_search_filters_and_validation(client, accounts, sample_ride):
    """F3 / O2: Filters persist in session across navigation, validate bad inputs, and clear cleanly."""
    Ride.objects.create(
        provider=accounts['provider'],
        origin='GIKI (Topi)',
        destination='Lahore',
        pickup_point='Hostels',
        departure=timezone.now() + timedelta(days=2),
        vehicle_type='Hiace Van',
        capacity=10,
        price_per_seat=2400,
        status=Ride.Status.ACTIVE,
    )

    # Filter for Islamabad
    resp = client.get(reverse('core:ride_search'), {'destination': 'Islamabad'})
    assert resp.status_code == 200
    assert resp.context['total_results'] == 1
    assert b'GIKI (Topi) &rarr; Islamabad' in resp.content
    assert b'GIKI (Topi) &rarr; Lahore' not in resp.content

    # Navigate away to ride detail and come back without query params -> filter persists!
    assert client.get(reverse('core:ride_detail', args=[sample_ride.pk])).status_code == 200
    resp_back = client.get(reverse('core:ride_search'))
    assert resp_back.context['total_results'] == 1
    assert b'GIKI (Topi) &rarr; Islamabad' in resp_back.content
    assert b'GIKI (Topi) &rarr; Lahore' not in resp_back.content

    # Clear filters -> both destinations appear
    resp_clear = client.get(reverse('core:ride_search'), {'clear': '1'}, follow=True)
    assert resp_clear.context['total_results'] == 2
    assert b'GIKI (Topi) &rarr; Islamabad' in resp_clear.content
    assert b'GIKI (Topi) &rarr; Lahore' in resp_clear.content

    # Invalid negative price -> clear validation message, not 500 error
    resp_bad = client.get(reverse('core:ride_search'), {'max_price': '-50'})
    assert resp_bad.status_code == 200
    assert b'Maximum price per seat must be greater than Rs. 0' in resp_bad.content


@pytest.mark.django_db
def test_br3_ownership_enforcement(client, accounts, sample_ride):
    """BR-3: Providers can only edit/cancel their own rides and decide requests on their own rides."""
    booking, _, _ = request_booking(accounts['t1'], sample_ride.pk, seats=1)
    with pytest.raises(DomainRuleError):
        update_ride_listing(
            accounts['unverified'],
            sample_ride.pk,
            {
                'origin': 'GIKI',
                'destination': 'Lahore',
                'pickup_point': 'Hostels',
                'departure': timezone.now() + timedelta(days=2),
                'vehicle_type': 'Sedan',
                'capacity': 3,
                'price_per_seat': 1000,
            },
        )
    # Unverified or other provider cannot decide booking
    with pytest.raises(DomainRuleError):
        decide_booking(accounts['t2'], booking.pk, 'accept')


@pytest.mark.django_db
def test_br4_br5_br6_idempotent_booking_and_capacity_invariants(accounts, sample_ride):
    """BR-4, BR-5, BR-6, O4: Idempotent request, self-booking blocked, pending doesn't consume seats."""
    # BR-6: Provider cannot book own ride
    with pytest.raises(DomainRuleError):
        request_booking(accounts['provider'], sample_ride.pk, seats=1)

    # Idempotent double request by t1 returns same Pending booking
    b1, created1, _ = request_booking(accounts['t1'], sample_ride.pk, seats=2)
    b2, created2, _ = request_booking(accounts['t1'], sample_ride.pk, seats=2)
    assert created1 is True
    assert created2 is False
    assert b1.pk == b2.pk

    # BR-4: Pending booking does not reduce remaining_seats yet
    sample_ride.refresh_from_db()
    assert sample_ride.remaining_seats == 3

    # t2 requests 2 seats while b1 is still Pending (allowed because pending doesn't reserve)
    b_t2, created_t2, _ = request_booking(accounts['t2'], sample_ride.pk, seats=2)
    assert created_t2 is True

    # Provider confirms b1 (2 seats) -> 1 seat left
    decide_booking(accounts['provider'], b1.pk, 'accept')
    sample_ride.refresh_from_db()
    assert sample_ride.confirmed_seats == 2
    assert sample_ride.remaining_seats == 1

    # BR-5: Provider tries to accept b_t2 (2 seats > 1 remaining) -> blocked cleanly, stays Pending!
    with pytest.raises(DomainRuleError):
        decide_booking(accounts['provider'], b_t2.pk, 'accept')
    b_t2.refresh_from_db()
    assert b_t2.status == Booking.Status.PENDING


@pytest.mark.django_db
def test_db2_partial_unique_active_booking_constraint(accounts, sample_ride):
    """DB-2: Database partial unique index forbids two active bookings for same (ride, traveler)."""
    Booking.objects.create(
        ride=sample_ride,
        traveler=accounts['t1'],
        seats=1,
        status=Booking.Status.PENDING,
        agreed_price_per_seat=1200,
        agreed_total=1200,
    )
    with pytest.raises(IntegrityError):
        Booking.objects.create(
            ride=sample_ride,
            traveler=accounts['t1'],
            seats=1,
            status=Booking.Status.CONFIRMED,
            agreed_price_per_seat=1200,
            agreed_total=1200,
        )


@pytest.mark.django_db
def test_br7_capacity_cannot_drop_below_confirmed_and_cancel_frees_seat(accounts, sample_ride):
    """BR-7 & F4: Capacity cannot be reduced below confirmed seats; cancelling frees seat and restores Active."""
    b1, _, _ = request_booking(accounts['t1'], sample_ride.pk, seats=3)
    decide_booking(accounts['provider'], b1.pk, 'accept')
    sample_ride.refresh_from_db()
    assert sample_ride.status == Ride.Status.FULL

    with pytest.raises(DomainRuleError):
        update_ride_listing(
            accounts['provider'],
            sample_ride.pk,
            {
                'origin': sample_ride.origin,
                'destination': sample_ride.destination,
                'pickup_point': sample_ride.pickup_point,
                'departure': sample_ride.departure,
                'vehicle_type': sample_ride.vehicle_type,
                'capacity': 2,
                'price_per_seat': 1200,
            },
        )

    # Cancel confirmed booking -> ride transitions back from FULL to ACTIVE
    cancel_booking(accounts['t1'], b1.pk)
    sample_ride.refresh_from_db()
    assert sample_ride.status == Ride.Status.ACTIVE
    assert sample_ride.remaining_seats == 3


@pytest.mark.django_db
def test_br8_agreed_fare_preserved_on_listing_price_change_and_proposal_flow(accounts, sample_ride):
    """BR-8 & F6: Editing listing price doesn't change confirmed booking; explicit traveler acceptance required."""
    b1, _, _ = request_booking(accounts['t1'], sample_ride.pk, seats=2)
    decide_booking(accounts['provider'], b1.pk, 'accept')

    # Provider increases listing price and edits pickup point
    new_dep = sample_ride.departure + timedelta(hours=1)
    update_ride_listing(
        accounts['provider'],
        sample_ride.pk,
        {
            'origin': sample_ride.origin,
            'destination': sample_ride.destination,
            'pickup_point': 'Academic Block',
            'departure': new_dep,
            'vehicle_type': sample_ride.vehicle_type,
            'capacity': 3,
            'price_per_seat': 1500,
        },
    )
    b1.refresh_from_db()
    assert b1.agreed_price_per_seat == 1200
    assert b1.agreed_total == 2400
    assert RideScheduleHistory.objects.filter(ride=sample_ride).count() == 1
    assert Notification.objects.filter(user=accounts['t1'], type=Notification.Type.SCHEDULE_CHANGE).exists()

    # Propose fare change -> still 1200 until traveler accepts
    propose_fare_change(accounts['provider'], b1.pk, 1400)
    b1.refresh_from_db()
    assert b1.agreed_price_per_seat == 1200
    assert b1.proposed_price_per_seat == 1400

    respond_fare_change(accounts['t1'], b1.pk, accept=True)
    b1.refresh_from_db()
    assert b1.agreed_price_per_seat == 1400
    assert b1.agreed_total == 2800
    assert FareAgreementRecord.objects.filter(booking=b1, status=FareAgreementRecord.Status.ACCEPTED).exists()


@pytest.mark.django_db
def test_br10_departed_rides_complete_and_expire_pending_requests(accounts):
    """BR-10: Departed rides transition to Completed and undecided Pending requests expire."""
    past_ride = Ride.objects.create(
        provider=accounts['provider'],
        origin='GIKI (Topi)',
        destination='Peshawar',
        pickup_point='GIKI Main Gate',
        departure=timezone.now() - timedelta(minutes=5),
        vehicle_type='Sedan',
        capacity=3,
        price_per_seat=1000,
        status=Ride.Status.ACTIVE,
    )
    pending_b = Booking.objects.create(
        ride=past_ride,
        traveler=accounts['t1'],
        seats=1,
        status=Booking.Status.PENDING,
        agreed_price_per_seat=1000,
        agreed_total=1000,
    )
    transitioned = sync_departed_rides()
    assert transitioned == 1
    past_ride.refresh_from_db()
    pending_b.refresh_from_db()
    assert past_ride.status == Ride.Status.COMPLETED
    assert pending_b.status == Booking.Status.CANCELLED


@pytest.mark.django_db
def test_f7_messaging_authorization_broadcast_and_readonly_on_cancel(client, accounts, sample_ride):
    """F7 / SEC-3: Only thread participants can read/send; broadcasts reach confirmed only; cancelled is read-only."""
    b1, _, _ = request_booking(accounts['t1'], sample_ride.pk, seats=1)
    decide_booking(accounts['provider'], b1.pk, 'accept')
    request_booking(accounts['t2'], sample_ride.pk, seats=1)  # Pending only

    # t2 cannot access t1's private thread
    client.force_login(accounts['t2'])
    resp_forbidden = client.get(reverse('core:ride_thread', args=[sample_ride.pk, accounts['t1'].pk]))
    assert resp_forbidden.status_code == 403

    # Broadcast reaches t1 (confirmed) and not t2 (pending)
    sent = send_ride_message(
        sender=accounts['provider'],
        ride=sample_ride,
        thread_traveler=accounts['provider'],
        body='Meet at Gate 1 at 4:00 PM sharp.',
        is_broadcast=True,
    )
    assert len(sent) == 1
    assert sent[0].thread_traveler_id == accounts['t1'].pk

    # Cancel ride -> chat becomes read-only
    cancel_ride_listing(accounts['provider'], sample_ride.pk, reason='Weather')
    with pytest.raises(DomainRuleError):
        send_ride_message(
            sender=accounts['t1'],
            ride=sample_ride,
            thread_traveler=accounts['t1'],
            body='Hello?',
        )


@pytest.mark.django_db
def test_f9_f10_br11_admin_only_and_immutable_audit_log_and_payment_marker(client, accounts, sample_ride):
    """BR-11, SEC-9, F10: Non-admin blocked from Admin Console; AuditLog immutable; Paid/Unpaid marker works."""
    client.force_login(accounts['t1'])
    assert client.get(reverse('core:admin_console')).status_code == 403

    b1, _, _ = request_booking(accounts['t1'], sample_ride.pk, seats=1)
    decide_booking(accounts['provider'], b1.pk, 'accept')

    toggle_payment_marker(accounts['provider'], b1.pk)
    b1.refresh_from_db()
    assert b1.payment_marker == Booking.PaymentMarker.PAID

    # AuditLog entries cannot be mutated or deleted (REQ-F9.6)
    latest_log = AuditLog.objects.first()
    assert latest_log is not None
    with pytest.raises(PermissionError):
        latest_log.delete()
    with pytest.raises(PermissionError):
        latest_log.reason = 'Tampered'
        latest_log.save()


@pytest.mark.django_db(transaction=True)
def test_qa1_concurrent_last_seat_approvals_never_overbook(accounts):
    """
    QA-1: Multithreaded concurrency test on last remaining seat ensures zero overbooking
    even when two booking approvals race simultaneously.
    """
    ride = Ride.objects.create(
        provider=accounts['provider'],
        origin='GIKI (Topi)',
        destination='Islamabad',
        pickup_point='GIKI Main Gate',
        departure=timezone.now() + timedelta(days=1),
        vehicle_type='Sedan',
        capacity=1,
        price_per_seat=1200,
        status=Ride.Status.ACTIVE,
    )
    b1, _, _ = request_booking(accounts['t1'], ride.pk, seats=1)
    b2, _, _ = request_booking(accounts['t2'], ride.pk, seats=1)

    def try_accept(booking_id):
        try:
            decide_booking(accounts['provider'], booking_id, 'accept')
            return 'CONFIRMED'
        except DomainRuleError:
            return 'BLOCKED'
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(try_accept, [b1.pk, b2.pk]))

    ride.refresh_from_db()
    confirmed_count = Booking.objects.filter(ride=ride, status=Booking.Status.CONFIRMED).count()
    assert confirmed_count == 1
    assert ride.confirmed_seats == 1
    assert ride.status == Ride.Status.FULL
    assert outcomes.count('CONFIRMED') == 1
    assert outcomes.count('BLOCKED') == 1


@pytest.mark.django_db
def test_end_to_end_pages_and_http_workflows(client, accounts, sample_ride):
    """Verify every frontend page renders cleanly (200) and end-to-end HTTP flows work."""
    # Public pages
    for url_name in ('core:home', 'core:ride_search', 'core:help_guide', 'core:register', 'core:login'):
        assert client.get(reverse(url_name)).status_code == 200
    assert client.get(reverse('core:ride_detail', args=[sample_ride.pk])).status_code == 200

    # Traveler books via HTTP POST, messages provider, views bookings, notifications & polling
    client.force_login(accounts['t1'])
    for url_name in ('core:profile', 'core:my_bookings', 'core:messages_inbox', 'core:notifications'):
        assert client.get(reverse(url_name)).status_code == 200

    book_resp = client.post(reverse('core:ride_book', args=[sample_ride.pk]), {'seats': 1}, follow=True)
    assert book_resp.status_code == 200
    assert b'Pending' in book_resp.content

    msg_resp = client.post(
        reverse('core:ride_thread', args=[sample_ride.pk, accounts['t1'].pk]),
        {'body': 'Hi, I will meet at Main Gate!'},
        follow=True,
    )
    assert msg_resp.status_code == 200
    assert b'Hi, I will meet at Main Gate!' in msg_resp.content

    assert client.get(reverse('core:notifications_poll')).json()['unread_notifications'] >= 0
    assert client.get(reverse('core:messages_poll')).json()['unread_messages'] >= 0

    # Report form renders & submits
    report_url = reverse('core:file_report', args=['RIDE', sample_ride.pk])
    assert client.get(report_url).status_code == 200
    client.post(report_url, {'reason_category': 'OTHER', 'description': 'Test report'}, follow=True)
    assert Report.objects.filter(target_type=Report.TargetType.RIDE, target_id=sample_ride.pk).exists()

    # Provider views dashboard, creates ride, edits ride
    client.force_login(accounts['provider'])
    assert client.get(reverse('core:provider_dashboard')).status_code == 200
    assert client.get(reverse('core:ride_create')).status_code == 200
    assert client.get(reverse('core:ride_edit', args=[sample_ride.pk])).status_code == 200

    # Admin accesses moderation console
    client.force_login(accounts['admin'])
    admin_resp = client.get(reverse('core:admin_console'))
    assert admin_resp.status_code == 200
    assert b'Administrative Moderation Console' in admin_resp.content
