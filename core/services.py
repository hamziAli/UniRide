"""
Transactional domain services for UniRide: Ride-Share Hub.

Implements:
- Row-level locking (`SELECT ... FOR UPDATE`) and lock timeout handling (DB-3, PR-6)
- Idempotent booking requests (O4, F5)
- Atomic accept/reject/cancel with zero overbooking (QA-1, BR-4..BR-7)
- Schedule history & traveler alerts on ride updates (F4, F8)
- Fare proposal & explicit traveler agreement records (F6, BR-8)
- Admin verification, moderation, session invalidation, and immutable audit logging (F2, F9, SEC-9)
"""

from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.signing import BadSignature, SignatureExpired, TimestampSigner
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models import Q, Sum
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AuditLog,
    Booking,
    FareAgreementRecord,
    Message,
    Notification,
    ProviderProfile,
    Ride,
    RideScheduleHistory,
    User,
    UserBlock,
)


class DomainRuleError(Exception):
    """Raised when a domain/business rule prevents the requested operation."""


class LockTimeoutError(DomainRuleError):
    """Raised when a row-level lock times out under contention (SRS PR-6)."""


def format_pkt(dt) -> str:
    """Format a datetime consistently in PKT (DD Mon YYYY, hh:mm AM/PM PKT) per SRS 6.3."""
    if dt is None:
        return ''
    local_dt = timezone.localtime(dt)
    return f"{local_dt.strftime('%d %b %Y, %I:%M %p')} PKT"


def _actor_label(actor) -> str:
    if actor is None:
        return 'System'
    return f'{actor.name} ({actor.email})'


def record_audit(actor, action: str, target: str, reason: str = '') -> AuditLog:
    """Append an immutable entry to the AuditLog (SRS SEC-9, REQ-F9.6)."""
    return AuditLog.objects.create(
        actor=actor if (actor and getattr(actor, 'pk', None)) else None,
        actor_label=_actor_label(actor),
        action=action,
        target=target[:160],
        reason=reason,
    )


def create_notification(user, notif_type: str, text: str, link: str = '') -> Notification:
    """Create an in-app notification immediately alongside its triggering event (SRS 4.8.3)."""
    return Notification.objects.create(
        user=user,
        type=notif_type,
        text=text,
        link=link[:255],
    )


def _apply_pg_lock_timeout():
    """Apply a 5-second lock timeout inside PostgreSQL atomic blocks (SRS PR-6)."""
    if connection.vendor == 'postgresql':
        timeout_ms = int(getattr(settings, 'UNIRIDE_LOCK_TIMEOUT_MS', 5000))
        with connection.cursor() as cursor:
            cursor.execute(f"SET LOCAL lock_timeout = '{timeout_ms}ms'")


def _expire_single_ride_if_departed(ride: Ride) -> bool:
    """Transition a single ride past departure to Completed and expire pending requests (BR-10)."""
    now = timezone.now()
    if ride.status in {Ride.Status.ACTIVE, Ride.Status.FULL} and ride.departure <= now:
        ride.status = Ride.Status.COMPLETED
        ride.save(update_fields=['status', 'updated_at'])

        pending_bookings = list(
            Booking.objects.select_related('traveler')
            .filter(ride=ride, status=Booking.Status.PENDING)
        )
        for booking in pending_bookings:
            booking.status = Booking.Status.CANCELLED
            booking.cancellation_reason = 'Automatically expired when ride departure time passed.'
            booking.save(update_fields=['status', 'cancellation_reason', 'updated_at'])
            record_audit(
                None,
                'BOOKING_EXPIRE',
                f'Booking #{booking.pk}',
                reason='Ride departure time passed before provider decision.',
            )
            create_notification(
                booking.traveler,
                Notification.Type.BOOKING_CANCELLED,
                f'Your pending booking for {ride.origin} -> {ride.destination} ({format_pkt(ride.departure)}) expired because the ride departed.',
                link=reverse('core:my_bookings'),
            )
        return True
    return False


def sync_departed_rides() -> int:
    """
    Transition all departed Active/Full rides to Completed and expire pending bookings (BR-10).
    Returns number of transitioned rides.
    """
    now = timezone.now()
    departed_ids = list(
        Ride.objects.filter(
            status__in=[Ride.Status.ACTIVE, Ride.Status.FULL],
            departure__lte=now,
        ).values_list('id', flat=True)
    )
    count = 0
    for ride_id in departed_ids:
        with transaction.atomic():
            ride = Ride.objects.select_for_update().get(pk=ride_id)
            if _expire_single_ride_if_departed(ride):
                count += 1
    return count


def request_booking(traveler: User, ride_id: int, seats: int):
    """
    Idempotently create or return a Pending booking request for (traveler, ride) (SRS F5, O4, BR-6).
    Returns tuple: (booking, created_new: bool, message: str).
    """
    if not traveler or not traveler.is_authenticated or not traveler.is_active:
        raise DomainRuleError('You must be logged in with an active account to book a ride.')

    max_per_booking = int(getattr(settings, 'UNIRIDE_MAX_SEATS_PER_BOOKING', 6))
    if seats < 1 or seats > max_per_booking:
        raise DomainRuleError(f'You may request between 1 and {max_per_booking} seats per booking.')

    try:
        with transaction.atomic():
            _apply_pg_lock_timeout()
            try:
                ride = Ride.objects.select_for_update().select_related('provider').get(pk=ride_id)
            except Ride.DoesNotExist as exc:
                raise DomainRuleError('The selected ride does not exist.') from exc

            _expire_single_ride_if_departed(ride)

            if ride.provider_id == traveler.id:
                raise DomainRuleError('You cannot request a booking on your own ride listing (BR-6).')

            if not ride.provider.is_verified_provider:
                raise DomainRuleError('This ride is currently unavailable because its provider verification is inactive.')

            if ride.status == Ride.Status.CANCELLED:
                raise DomainRuleError('This ride has been cancelled and is no longer accepting requests.')

            if ride.status == Ride.Status.COMPLETED or ride.departure <= timezone.now():
                raise DomainRuleError('This ride has already departed and can no longer be booked.')

            existing = (
                Booking.objects.filter(
                    ride=ride,
                    traveler=traveler,
                    status__in=[Booking.Status.PENDING, Booking.Status.CONFIRMED],
                )
                .order_by('-created_at')
                .first()
            )
            if existing is not None:
                if existing.status == Booking.Status.PENDING:
                    return (
                        existing,
                        False,
                        f'You already have a pending request for {existing.seats} seat(s) on this ride (no duplicate created).',
                    )
                raise DomainRuleError('You already have a confirmed booking on this ride.')

            confirmed_seats = (
                Booking.objects.filter(ride=ride, status=Booking.Status.CONFIRMED)
                .aggregate(total=Sum('seats'))
                .get('total')
                or 0
            )
            remaining = max(0, ride.capacity - confirmed_seats)
            if remaining < seats or ride.status == Ride.Status.FULL:
                raise DomainRuleError(
                    f'Not enough seats available to request {seats} seat(s). Only {remaining} seat(s) remaining.'
                )

            try:
                booking = Booking.objects.create(
                    ride=ride,
                    traveler=traveler,
                    seats=seats,
                    status=Booking.Status.PENDING,
                    agreed_price_per_seat=ride.price_per_seat,
                    agreed_total=seats * ride.price_per_seat,
                )
            except IntegrityError:
                # Concurrent double-submission caught by partial unique index (DB-2)
                existing = Booking.objects.get(
                    ride=ride,
                    traveler=traveler,
                    status__in=[Booking.Status.PENDING, Booking.Status.CONFIRMED],
                )
                return (
                    existing,
                    False,
                    'Your existing pending booking request was returned (duplicate request prevented).',
                )

            record_audit(
                traveler,
                'BOOKING_REQUEST',
                f'Booking #{booking.pk} (Ride #{ride.pk})',
                reason=f'Requested {seats} seat(s) at Rs. {ride.price_per_seat}/seat.',
            )
            create_notification(
                ride.provider,
                Notification.Type.BOOKING_REQUEST,
                f'{traveler.name} requested {seats} seat(s) for {ride.origin} -> {ride.destination} ({format_pkt(ride.departure)}).',
                link=reverse('core:provider_dashboard'),
            )
            return (
                booking,
                True,
                f'Booking request submitted for {seats} seat(s) at Rs. {booking.agreed_total} total (pending provider approval).',
            )
    except OperationalError as exc:
        raise LockTimeoutError('The ride is temporarily busy with another request. Please try again in a moment.') from exc


def decide_booking(provider: User, booking_id: int, decision: str, reason: str = '') -> Booking:
    """
    Atomically accept or reject a Pending booking using row-level locking on the Ride (SRS F5, DB-3, PR-6).
    """
    if decision not in {'accept', 'reject'}:
        raise DomainRuleError('Invalid booking decision.')

    try:
        with transaction.atomic():
            _apply_pg_lock_timeout()
            try:
                booking = Booking.objects.select_for_update().select_related('ride', 'traveler').get(pk=booking_id)
                ride = Ride.objects.select_for_update().get(pk=booking.ride_id)
            except Booking.DoesNotExist as exc:
                raise DomainRuleError('Booking record not found.') from exc

            if ride.provider_id != provider.id:
                raise DomainRuleError('You can only decide booking requests on your own ride listings (BR-3).')

            if not provider.is_verified_provider:
                raise DomainRuleError('Only GIKI Verified providers may manage ride bookings (BR-2).')

            if _expire_single_ride_if_departed(ride):
                raise DomainRuleError('This ride has already departed; undecided requests have expired.')

            if ride.status == Ride.Status.CANCELLED:
                raise DomainRuleError('Cannot decide requests on a cancelled ride.')

            if booking.status != Booking.Status.PENDING:
                raise DomainRuleError(f'This booking is already {booking.get_status_display()} and cannot be changed.')

            if decision == 'reject':
                booking.status = Booking.Status.REJECTED
                booking.cancellation_reason = reason.strip()
                booking.save(update_fields=['status', 'cancellation_reason', 'updated_at'])
                record_audit(
                    provider,
                    'BOOKING_REJECT',
                    f'Booking #{booking.pk} (Ride #{ride.pk})',
                    reason=reason.strip() or 'Rejected by provider.',
                )
                msg = f'Your request for {booking.seats} seat(s) on {ride.origin} -> {ride.destination} ({format_pkt(ride.departure)}) was declined.'
                if reason.strip():
                    msg += f' Note: {reason.strip()}'
                create_notification(
                    booking.traveler,
                    Notification.Type.BOOKING_REJECTED,
                    msg,
                    link=reverse('core:my_bookings'),
                )
                return booking

            # Accept decision: compute confirmed seats under ride lock (QA-1, BR-5)
            confirmed_seats = (
                Booking.objects.filter(ride=ride, status=Booking.Status.CONFIRMED)
                .aggregate(total=Sum('seats'))
                .get('total')
                or 0
            )
            remaining = ride.capacity - confirmed_seats
            if booking.seats > remaining:
                raise DomainRuleError(
                    f'Cannot accept: {booking.seats} seat(s) requested, but only {max(0, remaining)} seat(s) remain. Booking stays Pending.'
                )

            booking.status = Booking.Status.CONFIRMED
            booking.agreed_price_per_seat = ride.price_per_seat
            booking.agreed_total = booking.seats * ride.price_per_seat
            booking.save(update_fields=['status', 'agreed_price_per_seat', 'agreed_total', 'updated_at'])

            if (confirmed_seats + booking.seats) >= ride.capacity:
                ride.status = Ride.Status.FULL
                ride.save(update_fields=['status', 'updated_at'])

            record_audit(
                provider,
                'BOOKING_CONFIRM',
                f'Booking #{booking.pk} (Ride #{ride.pk})',
                reason=f'Confirmed {booking.seats} seat(s) at Rs. {booking.agreed_price_per_seat}/seat (Total Rs. {booking.agreed_total}).',
            )
            create_notification(
                booking.traveler,
                Notification.Type.BOOKING_ACCEPTED,
                f'Confirmed! {booking.seats} seat(s) on {ride.origin} -> {ride.destination} ({format_pkt(ride.departure)}) at Rs. {booking.agreed_price_per_seat}/seat (Total: Rs. {booking.agreed_total}, offline payment).',
                link=reverse('core:my_bookings'),
            )
            return booking
    except OperationalError as exc:
        raise LockTimeoutError(
            'Lock wait timed out after 5 seconds under concurrent activity. Please retry.'
        ) from exc


def cancel_booking(actor: User, booking_id: int, reason: str = '') -> Booking:
    """
    Cancel a Pending or Confirmed booking before ride departure and free reserved seats (SRS F5, BR-4).
    Providers cancelling a Confirmed booking must specify a reason.
    """
    try:
        with transaction.atomic():
            _apply_pg_lock_timeout()
            try:
                booking = Booking.objects.select_for_update().select_related('ride', 'traveler').get(pk=booking_id)
                ride = Ride.objects.select_for_update().select_related('provider').get(pk=booking.ride_id)
            except Booking.DoesNotExist as exc:
                raise DomainRuleError('Booking record not found.') from exc

            is_traveler = actor.id == booking.traveler_id
            is_provider = actor.id == ride.provider_id
            if not (is_traveler or is_provider or actor.is_administrator):
                raise DomainRuleError('You do not have permission to cancel this booking.')

            if _expire_single_ride_if_departed(ride):
                raise DomainRuleError('This ride has already departed and bookings can no longer be cancelled.')

            if not booking.is_active_status:
                raise DomainRuleError(f'Booking is already {booking.get_status_display()}.')

            clean_reason = reason.strip()
            if is_provider and booking.status == Booking.Status.CONFIRMED and not clean_reason:
                raise DomainRuleError('Please provide a reason when cancelling a confirmed passenger booking.')

            was_confirmed = booking.status == Booking.Status.CONFIRMED
            booking.status = Booking.Status.CANCELLED
            booking.cancellation_reason = clean_reason or ('Cancelled by traveler.' if is_traveler else 'Cancelled by provider.')
            booking.save(update_fields=['status', 'cancellation_reason', 'updated_at'])

            if was_confirmed and ride.status == Ride.Status.FULL:
                confirmed_now = (
                    Booking.objects.filter(ride=ride, status=Booking.Status.CONFIRMED)
                    .aggregate(total=Sum('seats'))
                    .get('total')
                    or 0
                )
                if confirmed_now < ride.capacity:
                    ride.status = Ride.Status.ACTIVE
                    ride.save(update_fields=['status', 'updated_at'])

            record_audit(
                actor,
                'BOOKING_CANCEL',
                f'Booking #{booking.pk} (Ride #{ride.pk})',
                reason=booking.cancellation_reason,
            )

            if is_traveler:
                create_notification(
                    ride.provider,
                    Notification.Type.BOOKING_CANCELLED,
                    f'{booking.traveler.name} cancelled their {booking.seats}-seat booking on {ride.origin} -> {ride.destination} ({format_pkt(ride.departure)}).',
                    link=reverse('core:provider_dashboard'),
                )
            else:
                create_notification(
                    booking.traveler,
                    Notification.Type.BOOKING_CANCELLED,
                    f'Your booking on {ride.origin} -> {ride.destination} ({format_pkt(ride.departure)}) was cancelled by the provider. Reason: {booking.cancellation_reason}',
                    link=reverse('core:my_bookings'),
                )
            return booking
    except OperationalError as exc:
        raise LockTimeoutError('Booking update timed out due to concurrent traffic. Please retry.') from exc


def update_ride_listing(provider: User, ride_id: int, data: dict) -> Ride:
    """
    Update an owned Ride listing while preserving confirmed capacity and agreed fares (SRS F4, BR-3, BR-7, BR-8).
    Records schedule history and notifies affected travelers on schedule/pickup changes.
    """
    with transaction.atomic():
        _apply_pg_lock_timeout()
        ride = Ride.objects.select_for_update().get(pk=ride_id)
        if ride.provider_id != provider.id:
            raise DomainRuleError('You can only amend your own ride listings (BR-3).')
        if not provider.is_verified_provider:
            raise DomainRuleError('Only GIKI Verified providers can edit ride listings (BR-2).')
        if ride.status in {Ride.Status.CANCELLED, Ride.Status.COMPLETED}:
            raise DomainRuleError(f'Cannot amend a {ride.get_status_display().lower()} ride.')

        confirmed_seats = (
            Booking.objects.filter(ride=ride, status=Booking.Status.CONFIRMED)
            .aggregate(total=Sum('seats'))
            .get('total')
            or 0
        )
        new_capacity = int(data['capacity'])
        if new_capacity < confirmed_seats:
            raise DomainRuleError(
                f'Cannot reduce capacity to {new_capacity}: {confirmed_seats} seat(s) are already confirmed. Resolve existing bookings first (BR-7).'
            )

        old_departure = ride.departure
        old_pickup = ride.pickup_point
        old_price = ride.price_per_seat

        ride.origin = data['origin'].strip()
        ride.destination = data['destination'].strip()
        ride.pickup_point = data['pickup_point'].strip()
        ride.departure = data['departure']
        ride.vehicle_type = data['vehicle_type']
        ride.capacity = new_capacity
        ride.price_per_seat = int(data['price_per_seat'])
        ride.notes = data.get('notes', '').strip()
        ride.status = Ride.Status.FULL if confirmed_seats >= new_capacity else Ride.Status.ACTIVE
        ride.save()

        schedule_changed = (old_departure != ride.departure) or (old_pickup != ride.pickup_point)
        price_changed = old_price != ride.price_per_seat

        active_bookings = list(
            Booking.objects.select_related('traveler').filter(
                ride=ride,
                status__in=[Booking.Status.PENDING, Booking.Status.CONFIRMED],
            )
        )
        if active_bookings and (schedule_changed or price_changed):
            RideScheduleHistory.objects.create(
                ride=ride,
                changed_by=provider,
                old_departure=old_departure,
                new_departure=ride.departure,
                old_pickup_point=old_pickup,
                new_pickup_point=ride.pickup_point,
                old_price_per_seat=old_price,
                new_price_per_seat=ride.price_per_seat,
            )

        if active_bookings and schedule_changed:
            change_parts = []
            if old_departure != ride.departure:
                change_parts.append(f'Departure: {format_pkt(old_departure)} -> {format_pkt(ride.departure)}')
            if old_pickup != ride.pickup_point:
                change_parts.append(f'Pickup: {old_pickup} -> {ride.pickup_point}')
            change_summary = '; '.join(change_parts)
            for booking in active_bookings:
                create_notification(
                    booking.traveler,
                    Notification.Type.SCHEDULE_CHANGE,
                    f'Schedule update for {ride.origin} -> {ride.destination}: {change_summary}.',
                    link=reverse('core:ride_detail', args=[ride.pk]),
                )

        record_audit(
            provider,
            'RIDE_UPDATE',
            f'Ride #{ride.pk}',
            reason=f'Updated ride details. Price: Rs. {ride.price_per_seat}/seat, Capacity: {ride.capacity}.',
        )
        return ride


def cancel_ride_listing(actor: User, ride_id: int, reason: str = '', admin_override: bool = False) -> Ride:
    """
    Cancel a ride listing (without physical deletion per DB-4) and cancel all Pending/Confirmed bookings.
    """
    with transaction.atomic():
        _apply_pg_lock_timeout()
        ride = Ride.objects.select_for_update().select_related('provider').get(pk=ride_id)
        if not admin_override and ride.provider_id != actor.id:
            raise DomainRuleError('You can only cancel your own ride listings (BR-3).')
        if ride.status == Ride.Status.CANCELLED:
            raise DomainRuleError('This ride is already cancelled.')
        if ride.status == Ride.Status.COMPLETED:
            raise DomainRuleError('Completed rides cannot be cancelled.')

        clean_reason = reason.strip() or (
            'Disabled by administrator.' if admin_override else 'Cancelled by provider.'
        )
        ride.status = Ride.Status.CANCELLED
        ride.cancellation_reason = clean_reason
        ride.save(update_fields=['status', 'cancellation_reason', 'updated_at'])

        affected_bookings = list(
            Booking.objects.select_for_update()
            .select_related('traveler')
            .filter(ride=ride, status__in=[Booking.Status.PENDING, Booking.Status.CONFIRMED])
        )
        for booking in affected_bookings:
            booking.status = Booking.Status.CANCELLED
            booking.cancellation_reason = clean_reason
            booking.save(update_fields=['status', 'cancellation_reason', 'updated_at'])
            create_notification(
                booking.traveler,
                Notification.Type.RIDE_CANCELLED,
                f'Ride cancelled: {ride.origin} -> {ride.destination} ({format_pkt(ride.departure)}). Reason: {clean_reason}',
                link=reverse('core:my_bookings'),
            )

        if admin_override and ride.provider_id != actor.id:
            create_notification(
                ride.provider,
                Notification.Type.MODERATION_ACTION,
                f'Your ride listing ({ride.origin} -> {ride.destination}) was disabled by an administrator. Reason: {clean_reason}',
                link=reverse('core:provider_dashboard'),
            )

        record_audit(
            actor,
            'RIDE_DISABLE' if admin_override else 'RIDE_CANCEL',
            f'Ride #{ride.pk} ({ride.origin} -> {ride.destination})',
            reason=clean_reason,
        )
        return ride


def propose_fare_change(provider: User, booking_id: int, new_price_per_seat: int) -> FareAgreementRecord:
    """
    Propose a new per-seat fare on a Confirmed booking (SRS 4.6.2, 4.6.3, BR-8).
    Agreed fare remains unchanged until the traveler explicitly accepts.
    """
    if new_price_per_seat <= 0:
        raise DomainRuleError('Proposed price per seat must be greater than Rs. 0.')

    with transaction.atomic():
        booking = Booking.objects.select_for_update().select_related('ride', 'traveler').get(pk=booking_id)
        if booking.ride.provider_id != provider.id:
            raise DomainRuleError('You can only propose fare updates for your own rides.')
        if booking.status != Booking.Status.CONFIRMED:
            raise DomainRuleError('Fare adjustments can only be proposed for confirmed bookings.')
        if new_price_per_seat == booking.agreed_price_per_seat:
            raise DomainRuleError('Proposed fare matches the current agreed fare.')

        FareAgreementRecord.objects.filter(
            booking=booking,
            status=FareAgreementRecord.Status.PENDING,
        ).update(status=FareAgreementRecord.Status.DECLINED, responded_at=timezone.now())

        record = FareAgreementRecord.objects.create(
            booking=booking,
            previous_price_per_seat=booking.agreed_price_per_seat,
            new_price_per_seat=new_price_per_seat,
            proposed_by=provider,
        )
        booking.proposed_price_per_seat = new_price_per_seat
        booking.save(update_fields=['proposed_price_per_seat', 'updated_at'])

        record_audit(
            provider,
            'FARE_PROPOSE',
            f'Booking #{booking.pk}',
            reason=f'Proposed Rs. {new_price_per_seat}/seat (was Rs. {booking.agreed_price_per_seat}/seat).',
        )
        create_notification(
            booking.traveler,
            Notification.Type.FARE_PROPOSAL,
            f'Provider proposed updating fare on {booking.ride.origin} -> {booking.ride.destination} from Rs. {booking.agreed_price_per_seat}/seat to Rs. {new_price_per_seat}/seat. Please review in My Bookings.',
            link=reverse('core:my_bookings'),
        )
        return record


def respond_fare_change(traveler: User, booking_id: int, accept: bool) -> Booking:
    """
    Traveler explicitly accepts or declines a proposed fare adjustment (SRS 4.6.3, BR-8).
    """
    with transaction.atomic():
        booking = Booking.objects.select_for_update().select_related('ride', 'ride__provider').get(pk=booking_id)
        if booking.traveler_id != traveler.id:
            raise DomainRuleError('Only the booking traveler can respond to a fare change proposal.')
        if booking.status != Booking.Status.CONFIRMED or booking.proposed_price_per_seat is None:
            raise DomainRuleError('No pending fare change proposal exists for this booking.')

        record = (
            FareAgreementRecord.objects.filter(
                booking=booking,
                status=FareAgreementRecord.Status.PENDING,
            )
            .order_by('-proposed_at')
            .first()
        )
        now = timezone.now()
        if accept:
            old_price = booking.agreed_price_per_seat
            new_price = booking.proposed_price_per_seat
            booking.agreed_price_per_seat = new_price
            booking.agreed_total = booking.seats * new_price
            booking.proposed_price_per_seat = None
            booking.save(update_fields=['agreed_price_per_seat', 'agreed_total', 'proposed_price_per_seat', 'updated_at'])
            if record:
                record.status = FareAgreementRecord.Status.ACCEPTED
                record.accepted_by = traveler
                record.responded_at = now
                record.save(update_fields=['status', 'accepted_by', 'responded_at'])
            record_audit(
                traveler,
                'FARE_ACCEPT',
                f'Booking #{booking.pk}',
                reason=f'Traveler accepted fare change: Rs. {old_price}/seat -> Rs. {new_price}/seat.',
            )
            create_notification(
                booking.ride.provider,
                Notification.Type.FARE_PROPOSAL,
                f'{traveler.name} accepted your fare update to Rs. {new_price}/seat (Total: Rs. {booking.agreed_total}).',
                link=reverse('core:provider_dashboard'),
            )
        else:
            declined_price = booking.proposed_price_per_seat
            booking.proposed_price_per_seat = None
            booking.save(update_fields=['proposed_price_per_seat', 'updated_at'])
            if record:
                record.status = FareAgreementRecord.Status.DECLINED
                record.accepted_by = traveler
                record.responded_at = now
                record.save(update_fields=['status', 'accepted_by', 'responded_at'])
            record_audit(
                traveler,
                'FARE_DECLINE',
                f'Booking #{booking.pk}',
                reason=f'Traveler declined proposed Rs. {declined_price}/seat; kept Rs. {booking.agreed_price_per_seat}/seat.',
            )
            create_notification(
                booking.ride.provider,
                Notification.Type.FARE_PROPOSAL,
                f'{traveler.name} declined the proposed Rs. {declined_price}/seat update; original fare Rs. {booking.agreed_price_per_seat}/seat remains in effect.',
                link=reverse('core:provider_dashboard'),
            )
        return booking


def toggle_payment_marker(provider: User, booking_id: int) -> Booking:
    """
    Toggle manual Paid/Unpaid marker on a Confirmed booking (SRS F10).
    Marked strictly as 'Recorded by provider' for offline settlements (BR-9, BR-12).
    """
    with transaction.atomic():
        booking = Booking.objects.select_for_update().select_related('ride', 'traveler').get(pk=booking_id)
        if booking.ride.provider_id != provider.id:
            raise DomainRuleError('Only the ride provider can update payment markers.')
        if booking.status != Booking.Status.CONFIRMED:
            raise DomainRuleError('Payment status can only be recorded for Confirmed bookings (REQ-F10.1).')

        if booking.payment_marker == Booking.PaymentMarker.UNPAID:
            booking.payment_marker = Booking.PaymentMarker.PAID
        else:
            booking.payment_marker = Booking.PaymentMarker.UNPAID
        booking.payment_marked_at = timezone.now()
        booking.save(update_fields=['payment_marker', 'payment_marked_at', 'updated_at'])

        record_audit(
            provider,
            'PAYMENT_MARKER_UPDATE',
            f'Booking #{booking.pk}',
            reason=f'Marked {booking.get_payment_marker_display()} (Recorded by provider).',
        )
        return booking


def terminate_user_sessions(user: User) -> int:
    """Delete all active Django sessions belonging to a disabled user (SRS 4.9.3, 4.2.3)."""
    removed = 0
    active_sessions = Session.objects.filter(expire_date__gt=timezone.now())
    target_uid = str(user.pk)
    for session in active_sessions:
        data = session.get_decoded()
        if str(data.get('_auth_user_id')) == target_uid:
            session.delete()
            removed += 1
    return removed


def admin_decide_verification(admin_user: User, profile_id: int, action: str, check_method: str, reason: str = '') -> ProviderProfile:
    """
    Approve, Reject, or Revoke a Provider's 'GIKI Verified' profile (SRS F2, F9, BR-2, BR-11).
    Revoking immediately hides/deactivates active listings and logs in AuditLog.
    """
    if not admin_user.is_administrator:
        raise DomainRuleError('Administrator privileges required (BR-11).')
    if action not in {'approve', 'reject', 'revoke'}:
        raise DomainRuleError('Invalid verification action.')

    with transaction.atomic():
        profile = ProviderProfile.objects.select_for_update().select_related('user').get(pk=profile_id)
        now = timezone.now()

        if action == 'approve':
            profile.verification_status = ProviderProfile.VerificationStatus.APPROVED
            profile.verified_by = admin_user
            profile.verified_at = now
            profile.check_method = check_method.strip() or 'Manual Admin Check'
            profile.decision_reason = reason.strip()
            profile.save()
            profile.user.role_provider = True
            profile.user.save(update_fields=['role_provider'])

            record_audit(
                admin_user,
                'VERIFY_APPROVE',
                f'ProviderProfile #{profile.pk} ({profile.user.email})',
                reason=f'Method: {profile.check_method}. {reason.strip()}'.strip(),
            )
            create_notification(
                profile.user,
                Notification.Type.VERIFICATION_DECISION,
                'Congratulations! Your "GIKI Verified" community badge has been approved. You can now post ride listings.',
                link=reverse('core:provider_dashboard'),
            )
        elif action == 'reject':
            if not reason.strip():
                raise DomainRuleError('Please provide a clear reason when rejecting a verification request.')
            profile.verification_status = ProviderProfile.VerificationStatus.REJECTED
            profile.verified_by = admin_user
            profile.verified_at = now
            profile.check_method = check_method.strip() or 'Manual Admin Check'
            profile.decision_reason = reason.strip()
            profile.save()

            record_audit(
                admin_user,
                'VERIFY_REJECT',
                f'ProviderProfile #{profile.pk} ({profile.user.email})',
                reason=reason.strip(),
            )
            create_notification(
                profile.user,
                Notification.Type.VERIFICATION_DECISION,
                f'Your provider verification request was declined. Reason: {reason.strip()}',
                link=reverse('core:provider_verification'),
            )
        else:  # revoke
            clean_reason = reason.strip() or 'Verification revoked by administrator.'
            profile.verification_status = ProviderProfile.VerificationStatus.REVOKED
            profile.verified_by = admin_user
            profile.verified_at = now
            profile.decision_reason = clean_reason
            profile.save()

            # Cancel active/full future listings so they leave search immediately (4.2.3)
            active_rides = list(
                Ride.objects.filter(
                    provider=profile.user,
                    status__in=[Ride.Status.ACTIVE, Ride.Status.FULL],
                )
            )
            for ride in active_rides:
                cancel_ride_listing(
                    admin_user,
                    ride.pk,
                    reason=f'Provider verification revoked: {clean_reason}',
                    admin_override=True,
                )

            record_audit(
                admin_user,
                'VERIFY_REVOKE',
                f'ProviderProfile #{profile.pk} ({profile.user.email})',
                reason=clean_reason,
            )
            create_notification(
                profile.user,
                Notification.Type.VERIFICATION_DECISION,
                f'Your "GIKI Verified" status has been revoked and active listings hidden. Reason: {clean_reason}',
                link=reverse('core:provider_verification'),
            )
        return profile


def admin_toggle_user_active(admin_user: User, target_user_id: int, activate: bool, reason: str = '') -> User:
    """
    Disable or re-enable a user account (SRS F9, 4.9.3, BR-11).
    Disabling terminates active sessions and cancels active listings.
    """
    if not admin_user.is_administrator:
        raise DomainRuleError('Administrator privileges required (BR-11).')
    if admin_user.id == target_user_id and not activate:
        raise DomainRuleError('You cannot disable your own administrator account.')

    with transaction.atomic():
        target = User.objects.select_for_update().get(pk=target_user_id)
        clean_reason = reason.strip() or ('Re-enabled by administrator.' if activate else 'Disabled by administrator.')
        target.is_active = activate
        target.save(update_fields=['is_active'])

        if not activate:
            terminate_user_sessions(target)
            for ride in Ride.objects.filter(
                provider=target,
                status__in=[Ride.Status.ACTIVE, Ride.Status.FULL],
            ):
                cancel_ride_listing(
                    admin_user,
                    ride.pk,
                    reason=f'Provider account disabled: {clean_reason}',
                    admin_override=True,
                )

        record_audit(
            admin_user,
            'ACCOUNT_ENABLE' if activate else 'ACCOUNT_DISABLE',
            f'User #{target.pk} ({target.email})',
            reason=clean_reason,
        )
        create_notification(
            target,
            Notification.Type.MODERATION_ACTION,
            f'Your account has been {"re-enabled" if activate else "disabled"} by an administrator. Note: {clean_reason}',
            link=reverse('core:profile'),
        )
        return target


def is_messaging_blocked(user_a: User, user_b: User) -> bool:
    """Return True if either participant has blocked the other (SRS 4.7.3)."""
    return UserBlock.objects.filter(
        Q(blocker=user_a, blocked=user_b) | Q(blocker=user_b, blocked=user_a)
    ).exists()


def send_ride_message(sender: User, ride: Ride, thread_traveler: User, body: str, is_broadcast: bool = False):
    """
    Send a contextual ride-linked message or broadcast (SRS F7, 4.7.3).
    Enforces participant authorization, read-only state, 1-1000 char length, and user blocks.
    """
    clean_body = (body or '').strip()
    if len(clean_body) < 1 or len(clean_body) > 1000:
        raise DomainRuleError('Message must be between 1 and 1,000 characters.')

    sync_departed_rides()
    ride.refresh_from_db()
    if ride.is_chat_read_only:
        raise DomainRuleError('This ride is completed or cancelled. Its conversation is read-only.')

    if is_broadcast:
        if sender.id != ride.provider_id:
            raise DomainRuleError('Only the ride provider can send a broadcast message to passengers.')
        confirmed_bookings = list(
            Booking.objects.select_related('traveler').filter(
                ride=ride,
                status=Booking.Status.CONFIRMED,
            )
        )
        if not confirmed_bookings:
            raise DomainRuleError('There are no confirmed passengers on this ride yet to receive a broadcast.')

        created_msgs = []
        for booking in confirmed_bookings:
            if is_messaging_blocked(sender, booking.traveler):
                continue
            msg = Message.objects.create(
                ride=ride,
                thread_traveler=booking.traveler,
                sender=sender,
                recipient=booking.traveler,
                is_broadcast=True,
                body=clean_body,
            )
            created_msgs.append(msg)
            create_notification(
                booking.traveler,
                Notification.Type.NEW_MESSAGE,
                f'Broadcast from {sender.name} on {ride.origin} -> {ride.destination}: "{clean_body[:80]}"',
                link=reverse('core:ride_thread', args=[ride.pk, booking.traveler_id]),
            )
        if not created_msgs:
            raise DomainRuleError('No confirmed passengers could receive the broadcast due to message blocks.')
        return created_msgs

    if sender.id not in {ride.provider_id, thread_traveler.id}:
        raise DomainRuleError('Access denied: only the ride provider and thread traveler may message here (SEC-3).')

    recipient = thread_traveler if sender.id == ride.provider_id else ride.provider
    if sender.id == recipient.id:
        raise DomainRuleError('You cannot message yourself.')
    if is_messaging_blocked(sender, recipient):
        raise DomainRuleError('Messaging is blocked between you and this participant.')

    msg = Message.objects.create(
        ride=ride,
        thread_traveler=thread_traveler,
        sender=sender,
        recipient=recipient,
        is_broadcast=False,
        body=clean_body,
    )
    create_notification(
        recipient,
        Notification.Type.NEW_MESSAGE,
        f'New message from {sender.name} about {ride.origin} -> {ride.destination}: "{clean_body[:80]}"',
        link=reverse('core:ride_thread', args=[ride.pk, thread_traveler.id]),
    )
    return msg


def generate_institutional_email_token(profile: ProviderProfile) -> str:
    """Create a signed token for optional @giki.edu.pk verification (SRS TBD-4)."""
    signer = TimestampSigner(salt='uniride-giki-email')
    return signer.sign(f'{profile.pk}:{profile.institutional_email.lower()}')


def verify_institutional_email_token(token: str) -> ProviderProfile:
    """Validate optional @giki.edu.pk token within configured expiry window."""
    signer = TimestampSigner(salt='uniride-giki-email')
    max_age = int(getattr(settings, 'EMAIL_VERIFICATION_EXPIRY_HOURS', 24)) * 3600
    try:
        raw = signer.unsign(token, max_age=max_age)
        profile_id_str, expected_email = raw.split(':', 1)
        profile = ProviderProfile.objects.get(pk=int(profile_id_str))
        if profile.institutional_email.lower() != expected_email:
            raise DomainRuleError('Email verification link does not match your current verification email.')
        profile.email_verified = True
        profile.email_verified_at = timezone.now()
        profile.save(update_fields=['email_verified', 'email_verified_at', 'updated_at'])
        return profile
    except SignatureExpired as exc:
        raise DomainRuleError('This email verification link has expired. Please request a new one.') from exc
    except (BadSignature, ValueError, ProviderProfile.DoesNotExist) as exc:
        raise DomainRuleError('Invalid email verification link.') from exc
