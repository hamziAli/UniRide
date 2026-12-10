"""
Database models and relational integrity constraints for UniRide (GIKI Ride-Share Hub).

Implements entities from SRS Appendix B.3 and enforces constraints from Section 6.1 (DB-1..DB-6):
- User, ProviderProfile, Ride, RideScheduleHistory
- Booking, FareAgreementRecord
- Message, UserBlock
- Notification, Report, AuditLog
"""

from datetime import timedelta

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q, Sum
from django.utils import timezone


class UserManager(BaseUserManager):
    """Custom manager using email as the unique login identifier."""

    def create_user(self, email, name, password=None, **extra_fields):
        if not email:
            raise ValueError('An email address is required.')
        if not name:
            raise ValueError('A full name is required.')
        normalized_email = self.normalize_email(email).strip().lower()
        user = self.model(email=normalized_email, name=name.strip(), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, name, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)
        extra_fields.setdefault('role_admin', True)
        extra_fields.setdefault('role_traveler', True)
        extra_fields.setdefault('pilot_consent', True)
        if extra_fields.get('is_staff') is not True:
            raise ValueError('Superuser must have is_staff=True.')
        if extra_fields.get('is_superuser') is not True:
            raise ValueError('Superuser must have is_superuser=True.')
        return self.create_user(email, name, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    """
    Platform account supporting Traveler, Provider, and Administrator roles (SRS F1, Section 2.3).
    Note: No ID cards, registration numbers, or personal phone numbers are stored (SRS SEC-7).
    """

    CONTACT_PREF_CHOICES = [
        ('In-App Messaging', 'In-App Messaging (Recommended)'),
        ('Institutional Email', 'Institutional Email'),
        ('Campus Meetup Point Notes', 'Campus Meetup Point Notes'),
    ]

    email = models.EmailField(unique=True, max_length=254)
    name = models.CharField(max_length=150)
    role_traveler = models.BooleanField(default=True)
    role_provider = models.BooleanField(default=False)
    role_admin = models.BooleanField(default=False)
    is_staff = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    contact_preference = models.CharField(
        max_length=120,
        choices=CONTACT_PREF_CHOICES,
        default='In-App Messaging',
    )
    pilot_consent = models.BooleanField(default=False)
    deletion_requested_at = models.DateTimeField(null=True, blank=True)

    # Brute-force protection (SRS 4.1.3 / TBD-3: 5 failures within 15 minutes -> 15 min lockout)
    failed_login_attempts = models.PositiveSmallIntegerField(default=0)
    first_failed_login_at = models.DateTimeField(null=True, blank=True)
    locked_until = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    objects = UserManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['name']

    class Meta:
        ordering = ['name', 'email']

    def __str__(self):
        return f'{self.name} ({self.email})'

    @property
    def roles(self):
        """Return active role labels for the user."""
        assigned = []
        if self.role_traveler:
            assigned.append('Traveler')
        if self.role_provider:
            assigned.append('Provider')
        if self.role_admin or self.is_superuser:
            assigned.append('Administrator')
        return assigned

    @property
    def is_administrator(self):
        return bool(self.role_admin or self.is_superuser)

    @property
    def is_verified_provider(self):
        """True only when user holds Provider role and an Approved ProviderProfile (BR-2)."""
        if not self.role_provider or not self.is_active:
            return False
        profile = getattr(self, 'provider_profile', None)
        return bool(profile and profile.verification_status == ProviderProfile.VerificationStatus.APPROVED)

    @property
    def is_locked_out(self):
        return bool(self.locked_until and self.locked_until > timezone.now())

    def record_failed_login(self):
        """Track failed logins within 15 minutes and lock after 5 failed tries."""
        now = timezone.now()
        window = timedelta(minutes=getattr(settings, 'UNIRIDE_LOGIN_LOCKOUT_MINUTES', 15))
        max_attempts = getattr(settings, 'UNIRIDE_MAX_FAILED_LOGINS', 5)

        if self.first_failed_login_at is None or (now - self.first_failed_login_at) > window:
            self.first_failed_login_at = now
            self.failed_login_attempts = 1
            self.locked_until = None
        else:
            self.failed_login_attempts += 1
            if self.failed_login_attempts >= max_attempts:
                self.locked_until = now + window
        self.save(update_fields=['failed_login_attempts', 'first_failed_login_at', 'locked_until'])

    def clear_failed_logins(self):
        """Reset failed login counter upon successful authentication."""
        if self.failed_login_attempts or self.first_failed_login_at or self.locked_until:
            self.failed_login_attempts = 0
            self.first_failed_login_at = None
            self.locked_until = None
            self.save(update_fields=['failed_login_attempts', 'first_failed_login_at', 'locked_until'])


class ProviderProfile(models.Model):
    """
    Provider verification record for the "GIKI Verified" community badge (SRS F2, Appendix B.3).
    Never stores ID documents or student registration numbers (SEC-7).
    """

    class ProviderType(models.TextChoices):
        CARPOOL = 'CARPOOL', 'Personal Carpool'
        TRANSPORT_SERVICE = 'TRANSPORT_SERVICE', 'Student Transport Service'

    class VerificationStatus(models.TextChoices):
        PENDING = 'PENDING', 'Pending Review'
        APPROVED = 'APPROVED', 'GIKI Verified'
        REJECTED = 'REJECTED', 'Rejected'
        REVOKED = 'REVOKED', 'Revoked'

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='provider_profile',
    )
    provider_type = models.CharField(
        max_length=30,
        choices=ProviderType.choices,
        default=ProviderType.CARPOOL,
    )
    institutional_email = models.EmailField(
        max_length=254,
        blank=True,
        help_text='Work or @giki.edu.pk email used for community identity verification.',
    )
    service_description = models.CharField(
        max_length=255,
        blank=True,
        help_text='Brief summary of routes or service (no ID or registration numbers).',
    )
    verification_status = models.CharField(
        max_length=20,
        choices=VerificationStatus.choices,
        default=VerificationStatus.PENDING,
        db_index=True,
    )
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='verified_provider_profiles',
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    check_method = models.CharField(max_length=100, blank=True)
    decision_reason = models.TextField(blank=True)
    email_verified = models.BooleanField(default=False)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']

    def __str__(self):
        return f'{self.user.name} — {self.get_verification_status_display()}'

    @property
    def is_verified(self):
        return self.verification_status == self.VerificationStatus.APPROVED


class Ride(models.Model):
    """
    A scheduled ride listing offered by a GIKI Verified provider (SRS F3, F4, Appendix B.3).
    """

    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', 'Active'
        FULL = 'FULL', 'Full'
        CANCELLED = 'CANCELLED', 'Cancelled'
        COMPLETED = 'COMPLETED', 'Completed'

    CAMPUS_PICKUP_OPTIONS = [
        'GIKI Main Gate',
        'Academic Block',
        'Hostels',
    ]

    VEHICLE_CHOICES = [
        ('Sedan', 'Sedan'),
        ('Hatchback', 'Hatchback'),
        ('SUV / Crossover', 'SUV / Crossover'),
        ('Hiace Van', 'Hiace Van'),
        ('Coaster / Bus', 'Coaster / Bus'),
    ]

    provider = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='rides',
    )
    origin = models.CharField(max_length=120, default='GIKI (Topi)')
    destination = models.CharField(max_length=120)
    pickup_point = models.CharField(max_length=120)
    departure = models.DateTimeField(db_index=True)
    vehicle_type = models.CharField(max_length=80, choices=VEHICLE_CHOICES, default='Sedan')
    capacity = models.PositiveIntegerField()
    price_per_seat = models.PositiveIntegerField()
    notes = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )
    cancellation_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['departure']
        constraints = [
            models.CheckConstraint(
                condition=Q(capacity__gt=0) & Q(capacity__lte=60),
                name='ride_capacity_between_1_and_60',
            ),
            models.CheckConstraint(
                condition=Q(price_per_seat__gt=0),
                name='ride_price_per_seat_positive',
            ),
        ]
        indexes = [
            models.Index(fields=['status', 'departure'], name='ride_status_dep_idx'),
            models.Index(fields=['destination', 'departure'], name='ride_dest_dep_idx'),
            models.Index(fields=['pickup_point', 'departure'], name='ride_pickup_dep_idx'),
        ]

    def __str__(self):
        return f'{self.origin} -> {self.destination} ({self.pickup_point})'

    def clean(self):
        max_cap = getattr(settings, 'UNIRIDE_MAX_SEATS_CAPACITY', 60)
        if self.capacity is not None and (self.capacity < 1 or self.capacity > max_cap):
            raise ValidationError({'capacity': f'Seat capacity must be between 1 and {max_cap}.'})
        if self.price_per_seat is not None and self.price_per_seat <= 0:
            raise ValidationError({'price_per_seat': 'Price per seat must be greater than Rs. 0.'})

    @property
    def confirmed_seats(self):
        annotated = getattr(self, 'annotated_confirmed_seats', None)
        if annotated is not None:
            return int(annotated)
        return (
            self.bookings.filter(status=Booking.Status.CONFIRMED)
            .aggregate(total=Sum('seats'))
            .get('total')
            or 0
        )

    @property
    def pending_seats(self):
        annotated = getattr(self, 'annotated_pending_seats', None)
        if annotated is not None:
            return int(annotated)
        return (
            self.bookings.filter(status=Booking.Status.PENDING)
            .aggregate(total=Sum('seats'))
            .get('total')
            or 0
        )

    @property
    def remaining_seats(self):
        return max(0, self.capacity - self.confirmed_seats)

    @property
    def is_bookable(self):
        return (
            self.status == self.Status.ACTIVE
            and self.departure > timezone.now()
            and self.remaining_seats > 0
            and self.provider.is_verified_provider
        )

    @property
    def is_chat_read_only(self):
        return self.status in {self.Status.CANCELLED, self.Status.COMPLETED} or self.departure <= timezone.now()


class RideScheduleHistory(models.Model):
    """
    Preserves prior schedule/pickup details whenever a provider updates a ride with existing bookings (SRS 4.4.3).
    """

    ride = models.ForeignKey(Ride, on_delete=models.CASCADE, related_name='schedule_history')
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    old_departure = models.DateTimeField()
    new_departure = models.DateTimeField()
    old_pickup_point = models.CharField(max_length=120)
    new_pickup_point = models.CharField(max_length=120)
    old_price_per_seat = models.PositiveIntegerField()
    new_price_per_seat = models.PositiveIntegerField()
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-changed_at']


class Booking(models.Model):
    """
    Seat reservation on a Ride with database-enforced single active booking per (ride, traveler) (SRS F5, F6, F10).
    """

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        CONFIRMED = 'CONFIRMED', 'Confirmed'
        REJECTED = 'REJECTED', 'Rejected'
        CANCELLED = 'CANCELLED', 'Cancelled'

    class PaymentMarker(models.TextChoices):
        UNPAID = 'UNPAID', 'Unpaid'
        PAID = 'PAID', 'Paid'

    ride = models.ForeignKey(Ride, on_delete=models.PROTECT, related_name='bookings')
    traveler = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='bookings',
    )
    seats = models.PositiveIntegerField(default=1)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    agreed_price_per_seat = models.PositiveIntegerField()
    agreed_total = models.PositiveIntegerField()
    proposed_price_per_seat = models.PositiveIntegerField(null=True, blank=True)
    payment_marker = models.CharField(
        max_length=10,
        choices=PaymentMarker.choices,
        default=PaymentMarker.UNPAID,
    )
    payment_marked_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(condition=Q(seats__gt=0), name='booking_seats_positive'),
            models.CheckConstraint(condition=Q(agreed_price_per_seat__gt=0), name='booking_price_positive'),
            models.UniqueConstraint(
                fields=['ride', 'traveler'],
                condition=Q(status__in=['PENDING', 'CONFIRMED']),
                name='unique_active_booking_per_ride_traveler',
            ),
        ]

    def __str__(self):
        return f'Booking #{self.pk} ({self.traveler.name} - {self.seats} seat(s) - {self.status})'

    @property
    def is_active_status(self):
        return self.status in {self.Status.PENDING, self.Status.CONFIRMED}

    @property
    def is_late_cancellation(self):
        cutoff = timedelta(hours=getattr(settings, 'UNIRIDE_CANCELLATION_CUTOFF_HOURS', 2))
        return self.status == self.Status.CONFIRMED and (self.ride.departure - timezone.now()) < cutoff


class FareAgreementRecord(models.Model):
    """
    Records proposed and traveler-accepted fare changes on a booking (SRS 4.6.3, BR-8).
    """

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending Traveler Confirmation'
        ACCEPTED = 'ACCEPTED', 'Accepted by Traveler'
        DECLINED = 'DECLINED', 'Declined by Traveler'

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name='fare_records')
    previous_price_per_seat = models.PositiveIntegerField()
    new_price_per_seat = models.PositiveIntegerField()
    proposed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='proposed_fare_records',
    )
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='accepted_fare_records',
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    proposed_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-proposed_at']


class Message(models.Model):
    """
    Ride-linked contextual message between provider and traveler (SRS F7, Appendix B.3).
    """

    ride = models.ForeignKey(Ride, on_delete=models.CASCADE, related_name='messages')
    thread_traveler = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='ride_message_threads',
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='sent_messages',
    )
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='received_messages',
    )
    is_broadcast = models.BooleanField(default=False)
    body = models.TextField(max_length=1000)
    sent_at = models.DateTimeField(auto_now_add=True, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['sent_at', 'id']
        indexes = [
            models.Index(fields=['ride', 'thread_traveler', 'sent_at'], name='msg_ride_thread_idx'),
        ]

    def __str__(self):
        return f'Message #{self.pk} on Ride #{self.ride_id} by {self.sender.name}'


class UserBlock(models.Model):
    """Allows a user to block messages from another participant (SRS 4.7.3, SR-3)."""

    blocker = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='blocks_initiated',
    )
    blocked = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='blocks_received',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['blocker', 'blocked'], name='unique_user_block'),
        ]


class Notification(models.Model):
    """In-app schedule, booking, messaging, and moderation notifications (SRS F8, Appendix B.3)."""

    class Type(models.TextChoices):
        BOOKING_REQUEST = 'BOOKING_REQUEST', 'Booking Request'
        BOOKING_ACCEPTED = 'BOOKING_ACCEPTED', 'Booking Confirmed'
        BOOKING_REJECTED = 'BOOKING_REJECTED', 'Booking Rejected'
        BOOKING_CANCELLED = 'BOOKING_CANCELLED', 'Booking Cancelled'
        SCHEDULE_CHANGE = 'SCHEDULE_CHANGE', 'Schedule / Pickup Updated'
        RIDE_CANCELLED = 'RIDE_CANCELLED', 'Ride Cancelled'
        NEW_MESSAGE = 'NEW_MESSAGE', 'New Message'
        FARE_PROPOSAL = 'FARE_PROPOSAL', 'Fare Change Proposal'
        VERIFICATION_DECISION = 'VERIFICATION_DECISION', 'Verification Update'
        MODERATION_ACTION = 'MODERATION_ACTION', 'Moderation Notice'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='notifications',
    )
    type = models.CharField(max_length=40, choices=Type.choices)
    text = models.TextField()
    link = models.CharField(max_length=255, blank=True)
    is_read = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'Notification({self.type}) for {self.user.email}'


class Report(models.Model):
    """Abuse/safety report filed by a user against a Ride, User, or Message (SRS F9, Appendix B.3)."""

    class TargetType(models.TextChoices):
        RIDE = 'RIDE', 'Ride Listing'
        USER = 'USER', 'User Profile'
        MESSAGE = 'MESSAGE', 'Message'

    class ReasonCategory(models.TextChoices):
        SAFETY = 'SAFETY', 'Safety Concern'
        HARASSMENT = 'HARASSMENT', 'Harassment or Abusive Language'
        SPAM = 'SPAM', 'Spam or Misleading Listing'
        NO_SHOW = 'NO_SHOW', 'No-Show or Unreliable Conduct'
        PRICING = 'PRICING', 'Pricing / Payment Dispute'
        OTHER = 'OTHER', 'Other'

    class Status(models.TextChoices):
        OPEN = 'OPEN', 'Open'
        RESOLVED = 'RESOLVED', 'Resolved'
        DISMISSED = 'DISMISSED', 'Dismissed'

    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='filed_reports',
    )
    target_type = models.CharField(max_length=20, choices=TargetType.choices)
    target_id = models.PositiveIntegerField()
    reason_category = models.CharField(max_length=30, choices=ReasonCategory.choices)
    description = models.TextField(blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
        db_index=True,
    )
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='resolved_reports',
    )
    resolution_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']


class AuditLog(models.Model):
    """
    Immutable append-only audit log for booking transitions and administrative actions (SRS SEC-9, REQ-F9.6).
    """

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='audit_logs',
    )
    actor_label = models.CharField(max_length=150)
    action = models.CharField(max_length=60, db_index=True)
    target = models.CharField(max_length=160)
    reason = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-timestamp', '-id']

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise PermissionError('AuditLog entries are immutable and cannot be modified.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError('AuditLog entries are immutable and cannot be deleted.')

    def __str__(self):
        return f'[{self.timestamp}] {self.actor_label} -> {self.action} ({self.target})'
