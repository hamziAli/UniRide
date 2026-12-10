"""
Views for UniRide: Ride-Share Hub (GIKI Ride-Share Hub).

Implements all screens in SRS Section 3.1 and features F1-F10 with server-side RBAC,
CSRF protection, atomic transactions, persistent search filters, and clean error handling.
"""

from datetime import datetime

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, F, IntegerField, Prefetch, Q, Sum, Value, When
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.decorators import admin_required, provider_role_required, verified_provider_required
from core.forms import (
    BookingRequestForm,
    ChangePasswordForm,
    FareProposalForm,
    LoginForm,
    MessageForm,
    ProfileUpdateForm,
    ProviderVerificationForm,
    RegistrationForm,
    ReportForm,
    RideFilterForm,
    RideForm,
)
from core.models import (
    AuditLog,
    Booking,
    FareAgreementRecord,
    Message,
    Notification,
    ProviderProfile,
    Report,
    Ride,
    User,
    UserBlock,
)
from core.services import (
    DomainRuleError,
    LockTimeoutError,
    admin_decide_verification,
    admin_toggle_user_active,
    cancel_booking,
    cancel_ride_listing,
    create_notification,
    decide_booking,
    generate_institutional_email_token,
    is_messaging_blocked,
    propose_fare_change,
    record_audit,
    request_booking,
    respond_fare_change,
    send_ride_message,
    sync_departed_rides,
    toggle_payment_marker,
    update_ride_listing,
    verify_institutional_email_token,
)

COMMON_LOCATIONS = [
    'GIKI (Topi)',
    'Islamabad',
    'Rawalpindi',
    'Lahore',
    'Peshawar',
    'Faisalabad',
    'Multan',
    'Karachi',
    'Abbottabad',
    'Swabi',
]


def _rides_annotated_queryset():
    """Return Ride queryset annotated with confirmed and pending seat sums."""
    return Ride.objects.select_related('provider', 'provider__provider_profile').annotate(
        annotated_confirmed_seats=Coalesce(
            Sum('bookings__seats', filter=Q(bookings__status=Booking.Status.CONFIRMED)),
            Value(0),
            output_field=IntegerField(),
        ),
        annotated_pending_seats=Coalesce(
            Sum('bookings__seats', filter=Q(bookings__status=Booking.Status.PENDING)),
            Value(0),
            output_field=IntegerField(),
        ),
    )


def home_view(request):
    """Home page emphasizing 'Join a Ride' and 'Post a Ride' workflows (SRS 3.1)."""
    sync_departed_rides()
    now = timezone.now()
    upcoming_rides = (
        _rides_annotated_queryset()
        .filter(
            status=Ride.Status.ACTIVE,
            departure__gt=now,
            provider__is_active=True,
            provider__provider_profile__verification_status=ProviderProfile.VerificationStatus.APPROVED,
        )
        .order_by('departure')[:4]
    )

    my_upcoming_bookings = []
    provider_pending_count = 0
    if request.user.is_authenticated:
        my_upcoming_bookings = (
            Booking.objects.select_related('ride', 'ride__provider')
            .filter(
                traveler=request.user,
                status__in=[Booking.Status.PENDING, Booking.Status.CONFIRMED],
                ride__departure__gt=now,
            )
            .order_by('ride__departure')[:3]
        )
        if request.user.role_provider:
            provider_pending_count = Booking.objects.filter(
                ride__provider=request.user,
                status=Booking.Status.PENDING,
                ride__departure__gt=now,
            ).count()

    return render(
        request,
        'core/home.html',
        {
            'upcoming_rides': upcoming_rides,
            'my_upcoming_bookings': my_upcoming_bookings,
            'provider_pending_count': provider_pending_count,
            'common_locations': COMMON_LOCATIONS,
        },
    )


def register_view(request):
    """Register as Traveler, Provider, or Both (SRS F1, SR-1, LG-1)."""
    if request.user.is_authenticated:
        return redirect('core:home')

    if request.method == 'POST':
        form = RegistrationForm(request.POST)
        if form.is_valid():
            role_choice = form.cleaned_data['role_choice']
            is_traveler = role_choice in {'traveler', 'both'}
            is_provider = role_choice in {'provider', 'both'}

            user = User.objects.create_user(
                email=form.cleaned_data['email'],
                name=form.cleaned_data['name'],
                password=form.cleaned_data['password1'],
                role_traveler=is_traveler,
                role_provider=is_provider,
                contact_preference=form.cleaned_data['contact_preference'],
                pilot_consent=True,
            )
            record_audit(
                user,
                'USER_REGISTER',
                f'User #{user.pk} ({user.email})',
                reason=f'Roles: {", ".join(user.roles)}',
            )
            login(request, user)
            request.session['_last_activity_ts'] = int(timezone.now().timestamp())
            messages.success(
                request,
                f'Welcome to UniRide, {user.name}! Your account has been created.',
            )
            if is_provider:
                messages.info(
                    request,
                    'Complete your "GIKI Verified" identity verification request to publish ride listings.',
                )
                return redirect('core:provider_verification')
            return redirect('core:home')
    else:
        form = RegistrationForm()

    return render(request, 'core/register.html', {'form': form})


def login_view(request):
    """Email/password authentication with 5-attempt lockout & disabled-account notice (SRS F1)."""
    if request.user.is_authenticated:
        return redirect('core:home')

    if request.method == 'POST':
        form = LoginForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data['email'].strip().lower()
            password = form.cleaned_data['password']
            user_obj = User.objects.filter(email__iexact=email).first()

            if user_obj is not None and not user_obj.is_active:
                form.add_error(
                    None,
                    'This account has been disabled by an administrator. Contact campus moderation for assistance.',
                )
            elif user_obj is not None and user_obj.is_locked_out:
                remaining_mins = max(
                    1,
                    int((user_obj.locked_until - timezone.now()).total_seconds() // 60) + 1,
                )
                form.add_error(
                    None,
                    f'Too many failed login attempts. This account is temporarily locked for about {remaining_mins} minute(s).',
                )
            else:
                authed = authenticate(request, username=email, password=password)
                if authed is not None:
                    authed.clear_failed_logins()
                    login(request, authed)
                    request.session['_last_activity_ts'] = int(timezone.now().timestamp())
                    next_url = request.POST.get('next') or request.GET.get('next')
                    if next_url and next_url.startswith('/'):
                        return redirect(next_url)
                    return redirect('core:home')

                if user_obj is not None:
                    user_obj.record_failed_login()
                    if user_obj.is_locked_out:
                        form.add_error(
                            None,
                            'Too many failed login attempts (5 within 15 minutes). Account temporarily locked for 15 minutes.',
                        )
                    else:
                        form.add_error(None, 'Invalid email or password.')
                else:
                    form.add_error(None, 'Invalid email or password.')
    else:
        form = LoginForm()

    return render(
        request,
        'core/login.html',
        {'form': form, 'next': request.GET.get('next', '')},
    )


@require_POST
def logout_view(request):
    """Log out user and clear session cleanly (SRS 4.1.2)."""
    if request.user.is_authenticated:
        logout(request)
        messages.info(request, 'You have been logged out safely.')
    return redirect('core:login')


@login_required
def profile_view(request):
    """View/edit profile, change password, or request account deletion (SRS 4.1.3, LG-3)."""
    user = request.user
    profile_form = ProfileUpdateForm(
        initial={
            'name': user.name,
            'contact_preference': user.contact_preference,
            'enable_provider_role': user.role_provider,
        }
    )
    password_form = ChangePasswordForm(user)

    if request.method == 'POST':
        action = request.POST.get('action', '')
        if action == 'update_profile':
            profile_form = ProfileUpdateForm(request.POST)
            if profile_form.is_valid():
                user.name = profile_form.cleaned_data['name'].strip()
                user.contact_preference = profile_form.cleaned_data['contact_preference']
                if profile_form.cleaned_data['enable_provider_role']:
                    user.role_provider = True
                user.save(update_fields=['name', 'contact_preference', 'role_provider'])
                messages.success(request, 'Your profile settings were updated.')
                return redirect('core:profile')
        elif action == 'change_password':
            password_form = ChangePasswordForm(user, request.POST)
            if password_form.is_valid():
                user.set_password(password_form.cleaned_data['new_password1'])
                user.save(update_fields=['password'])
                update_session_auth_hash(request, user)
                record_audit(user, 'PASSWORD_CHANGE', f'User #{user.pk}', reason='User changed password.')
                messages.success(request, 'Your password has been changed successfully.')
                return redirect('core:profile')
        elif action == 'delete_account':
            with transaction.atomic():
                for ride in Ride.objects.filter(
                    provider=user,
                    status__in=[Ride.Status.ACTIVE, Ride.Status.FULL],
                ):
                    cancel_ride_listing(user, ride.pk, reason='Provider requested account deletion.')
                for booking in Booking.objects.filter(
                    traveler=user,
                    status__in=[Booking.Status.PENDING, Booking.Status.CONFIRMED],
                ):
                    cancel_booking(user, booking.pk, reason='Traveler requested account deletion.')
                old_email = user.email
                user.deletion_requested_at = timezone.now()
                user.name = f'Deleted User #{user.pk}'
                user.email = f'deleted-{user.pk}@anonymized.local'
                user.is_active = False
                user.set_unusable_password()
                user.save()
                record_audit(
                    None,
                    'ACCOUNT_DELETE_REQUEST',
                    f'User #{user.pk} ({old_email})',
                    reason='User requested account & personal data deletion (LG-3).',
                )
            logout(request)
            messages.info(request, 'Your account has been deactivated and personal details anonymized.')
            return redirect('core:login')

    provider_profile = getattr(user, 'provider_profile', None)
    return render(
        request,
        'core/profile.html',
        {
            'profile_form': profile_form,
            'password_form': password_form,
            'provider_profile': provider_profile,
        },
    )


@provider_role_required
def provider_verification_view(request):
    """Submit or inspect 'GIKI Verified' verification request (SRS F2, SEC-7)."""
    existing = getattr(request.user, 'provider_profile', None)

    if request.method == 'POST':
        if request.POST.get('action') == 'send_email_link' and existing:
            if not existing.institutional_email.lower().endswith('@giki.edu.pk'):
                messages.warning(request, 'Institutional email verification link applies only to @giki.edu.pk addresses.')
                return redirect('core:provider_verification')
            if not getattr(settings, 'EMAIL_VERIFICATION_ENABLED', False):
                messages.info(request, 'Institutional SMTP email verification is disabled; an administrator will verify your request manually.')
                return redirect('core:provider_verification')

            token = generate_institutional_email_token(existing)
            verify_url = request.build_absolute_uri(reverse('core:verify_email_token', args=[token]))
            send_mail(
                subject='UniRide Institutional Email Confirmation',
                message=f'Click to confirm your @giki.edu.pk email for UniRide provider verification:\n\n{verify_url}',
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[existing.institutional_email],
                fail_silently=True,
            )
            messages.success(
                request,
                f'Verification email dispatched to {existing.institutional_email}. Check your inbox (or dev console) and click the link.',
            )
            return redirect('core:provider_verification')

        form = ProviderVerificationForm(request.POST)
        if form.is_valid():
            inst_email = form.cleaned_data['institutional_email'].strip().lower()
            profile, _created = ProviderProfile.objects.update_or_create(
                user=request.user,
                defaults={
                    'provider_type': form.cleaned_data['provider_type'],
                    'institutional_email': inst_email,
                    'service_description': form.cleaned_data['service_description'].strip(),
                    'verification_status': ProviderProfile.VerificationStatus.PENDING,
                    'decision_reason': '',
                    'email_verified': False,
                    'email_verified_at': None,
                },
            )
            record_audit(
                request.user,
                'VERIFY_REQUEST',
                f'ProviderProfile #{profile.pk} ({request.user.email})',
                reason=f'Type: {profile.get_provider_type_display()}',
            )
            for admin_user in User.objects.filter(Q(role_admin=True) | Q(is_superuser=True), is_active=True):
                create_notification(
                    admin_user,
                    Notification.Type.VERIFICATION_DECISION,
                    f'New provider verification request from {request.user.name} ({profile.get_provider_type_display()}).',
                    link=reverse('core:admin_console'),
                )
            messages.success(
                request,
                'Your "GIKI Verified" request has been submitted to campus administrators for review.',
            )
            return redirect('core:provider_verification')
    else:
        initial = {}
        if existing:
            initial = {
                'provider_type': existing.provider_type,
                'institutional_email': existing.institutional_email or request.user.email,
                'service_description': existing.service_description,
            }
        else:
            initial = {'institutional_email': request.user.email}
        form = ProviderVerificationForm(initial=initial)

    return render(
        request,
        'core/provider_verification.html',
        {
            'form': form,
            'provider_profile': existing,
        },
    )


def verify_email_token_view(request, token):
    """Confirm timed @giki.edu.pk link when optional SMTP verification is enabled (SRS TBD-4)."""
    try:
        profile = verify_institutional_email_token(token)
        messages.success(
            request,
            f'Email confirmed for {profile.institutional_email}. Your request remains queued for administrator badge approval.',
        )
    except DomainRuleError as exc:
        messages.error(request, str(exc))
    return redirect('core:provider_verification' if request.user.is_authenticated else 'core:login')


def ride_search_view(request):
    """
    Contextual Ride Discovery and Persistent Filtering ("Join a Ride", SRS F3, O2).
    Preserves filters across navigation using Django session storage.
    """
    sync_departed_rides()

    if request.GET.get('clear') == '1':
        request.session.pop('ride_search_filters', None)
        return redirect('core:ride_search')

    filter_keys = [
        'pickup_choice',
        'pickup_custom',
        'origin',
        'destination',
        'date',
        'time',
        'max_price',
        'include_full',
        'sort',
    ]
    has_query_filters = any(k in request.GET for k in filter_keys)

    if has_query_filters:
        form = RideFilterForm(request.GET)
        if form.is_valid():
            saved_data = {
                'pickup_choice': form.cleaned_data.get('pickup_choice') or '',
                'pickup_custom': form.cleaned_data.get('pickup_custom') or '',
                'origin': form.cleaned_data.get('origin') or '',
                'destination': form.cleaned_data.get('destination') or '',
                'date': form.cleaned_data['date'].isoformat() if form.cleaned_data.get('date') else '',
                'time': form.cleaned_data['time'].strftime('%H:%M') if form.cleaned_data.get('time') else '',
                'max_price': str(form.cleaned_data['max_price']) if form.cleaned_data.get('max_price') is not None else '',
                'include_full': bool(form.cleaned_data.get('include_full')),
                'sort': form.cleaned_data.get('sort') or 'departure',
            }
            request.session['ride_search_filters'] = saved_data
        else:
            saved_data = None
    else:
        saved = request.session.get('ride_search_filters')
        if saved:
            form = RideFilterForm(initial=saved)
            form.is_valid()
            saved_data = saved
        else:
            form = RideFilterForm()
            saved_data = None

    now = timezone.now()
    rides_qs = _rides_annotated_queryset().filter(
        departure__gt=now,
        provider__is_active=True,
        provider__provider_profile__verification_status=ProviderProfile.VerificationStatus.APPROVED,
    )

    include_full = False
    sort_by = 'departure'

    if form.is_bound and not form.errors:
        cleaned = form.cleaned_data
    elif saved_data:
        cleaned = {
            'pickup_choice': saved_data.get('pickup_choice', ''),
            'pickup_custom': saved_data.get('pickup_custom', ''),
            'origin': saved_data.get('origin', ''),
            'destination': saved_data.get('destination', ''),
            'date': datetime.fromisoformat(saved_data['date']).date() if saved_data.get('date') else None,
            'time': datetime.strptime(saved_data['time'], '%H:%M').time() if saved_data.get('time') else None,
            'max_price': int(saved_data['max_price']) if saved_data.get('max_price') else None,
            'include_full': bool(saved_data.get('include_full')),
            'sort': saved_data.get('sort') or 'departure',
        }
    else:
        cleaned = {}

    if not form.errors:
        include_full = bool(cleaned.get('include_full'))
        sort_by = cleaned.get('sort') or 'departure'

        if include_full:
            rides_qs = rides_qs.filter(status__in=[Ride.Status.ACTIVE, Ride.Status.FULL])
        else:
            rides_qs = rides_qs.filter(status=Ride.Status.ACTIVE, annotated_confirmed_seats__lt=F('capacity'))

        pickup_choice = (cleaned.get('pickup_choice') or '').strip()
        pickup_custom = (cleaned.get('pickup_custom') or '').strip()
        if pickup_choice == 'custom' and pickup_custom:
            rides_qs = rides_qs.filter(pickup_point__icontains=pickup_custom)
        elif pickup_choice and pickup_choice != 'custom':
            rides_qs = rides_qs.filter(pickup_point__iexact=pickup_choice)
        elif pickup_custom:
            rides_qs = rides_qs.filter(pickup_point__icontains=pickup_custom)

        if cleaned.get('origin'):
            rides_qs = rides_qs.filter(origin__icontains=cleaned['origin'].strip())

        if cleaned.get('destination'):
            rides_qs = rides_qs.filter(destination__icontains=cleaned['destination'].strip())

        filter_date = cleaned.get('date')
        filter_time = cleaned.get('time')
        if filter_date and filter_time:
            dt_from = timezone.make_aware(
                datetime.combine(filter_date, filter_time),
                timezone.get_current_timezone(),
            )
            rides_qs = rides_qs.filter(departure__gte=dt_from)
        elif filter_date:
            start_day = timezone.make_aware(
                datetime.combine(filter_date, datetime.min.time()),
                timezone.get_current_timezone(),
            )
            rides_qs = rides_qs.filter(departure__gte=start_day)
        elif filter_time:
            # Filter rides departing at or after selected time of day in PKT (consistent across SQLite & PostgreSQL)
            matching_ids = [
                r.id
                for r in rides_qs
                if timezone.localtime(r.departure).time() >= filter_time
            ]
            rides_qs = rides_qs.filter(id__in=matching_ids)

        if cleaned.get('max_price') is not None:
            rides_qs = rides_qs.filter(price_per_seat__lte=cleaned['max_price'])
    else:
        rides_qs = rides_qs.none()

    if sort_by == 'price':
        rides_qs = rides_qs.order_by('price_per_seat', 'departure')
    else:
        rides_qs = rides_qs.order_by('departure')

    paginator = Paginator(rides_qs, getattr(settings, 'UNIRIDE_RIDES_PER_PAGE', 20))
    page_obj = paginator.get_page(request.GET.get('page'))

    active_session_filters = request.session.get('ride_search_filters') or {}
    has_active_filters = any(
        bool(v) for k, v in active_session_filters.items() if k != 'sort'
    ) or (active_session_filters.get('sort') not in (None, '', 'departure'))

    return render(
        request,
        'core/ride_search.html',
        {
            'form': form,
            'page_obj': page_obj,
            'total_results': paginator.count,
            'has_active_filters': has_active_filters,
            'common_locations': COMMON_LOCATIONS,
        },
    )


def ride_detail_view(request, ride_id):
    """Display full ride details, verification modal, booking form, and message/report links (SRS F3, F5, F6)."""
    sync_departed_rides()
    ride = get_object_or_404(
        _rides_annotated_queryset().prefetch_related('schedule_history'),
        pk=ride_id,
    )

    existing_booking = None
    is_owner = False
    if request.user.is_authenticated:
        is_owner = request.user.id == ride.provider_id
        existing_booking = (
            Booking.objects.filter(
                ride=ride,
                traveler=request.user,
                status__in=[Booking.Status.PENDING, Booking.Status.CONFIRMED],
            )
            .first()
        )

    max_bookable = max(1, min(ride.remaining_seats or 1, getattr(settings, 'UNIRIDE_MAX_SEATS_PER_BOOKING', 6)))
    booking_form = BookingRequestForm(max_seats=max_bookable)

    return render(
        request,
        'core/ride_detail.html',
        {
            'ride': ride,
            'booking_form': booking_form,
            'existing_booking': existing_booking,
            'is_owner': is_owner,
            'schedule_history': ride.schedule_history.all()[:5],
        },
    )


@login_required
@require_POST
def ride_book_view(request, ride_id):
    """Idempotent 'Request to Book' endpoint (SRS F5, O4)."""
    ride = get_object_or_404(_rides_annotated_queryset(), pk=ride_id)
    max_bookable = max(1, min(ride.remaining_seats or 1, getattr(settings, 'UNIRIDE_MAX_SEATS_PER_BOOKING', 6)))
    form = BookingRequestForm(request.POST, max_seats=max_bookable)

    if not form.is_valid():
        for err_list in form.errors.values():
            for err in err_list:
                messages.error(request, err)
        return redirect('core:ride_detail', ride_id=ride_id)

    try:
        booking, created_new, feedback = request_booking(
            request.user,
            ride_id=ride_id,
            seats=form.cleaned_data['seats'],
        )
        if created_new:
            messages.success(request, feedback)
        else:
            messages.info(request, feedback)
        return redirect('core:my_bookings')
    except LockTimeoutError as exc:
        messages.warning(request, str(exc))
    except DomainRuleError as exc:
        messages.error(request, str(exc))
    return redirect('core:ride_detail', ride_id=ride_id)


@login_required
def my_bookings_view(request):
    """Traveler view of upcoming and past bookings with agreed fare & cancellation (SRS F5, F6, F10)."""
    sync_departed_rides()
    now = timezone.now()
    all_bookings = list(
        Booking.objects.select_related('ride', 'ride__provider', 'ride__provider__provider_profile')
        .prefetch_related('fare_records')
        .filter(traveler=request.user)
        .order_by('-created_at')
    )
    upcoming_bookings = [
        b for b in all_bookings
        if b.ride.departure > now and b.status in {Booking.Status.PENDING, Booking.Status.CONFIRMED}
    ]
    past_or_closed_bookings = [b for b in all_bookings if b not in upcoming_bookings]

    return render(
        request,
        'core/my_bookings.html',
        {
            'upcoming_bookings': upcoming_bookings,
            'past_bookings': past_or_closed_bookings,
        },
    )


@login_required
@require_POST
def booking_cancel_view(request, booking_id):
    """Cancel a Pending or Confirmed booking (SRS F5)."""
    reason = request.POST.get('reason', '')
    redirect_target = request.POST.get('next') or 'core:my_bookings'
    try:
        cancel_booking(request.user, booking_id=booking_id, reason=reason)
        messages.success(request, 'Booking cancelled and seat availability updated.')
    except (DomainRuleError, LockTimeoutError) as exc:
        messages.error(request, str(exc))

    if redirect_target == 'provider_dashboard':
        return redirect('core:provider_dashboard')
    return redirect('core:my_bookings')


@login_required
@require_POST
def booking_fare_response_view(request, booking_id):
    """Traveler accepts or declines a proposed fare adjustment (SRS 4.6.3, BR-8)."""
    decision = request.POST.get('decision', '')
    if decision not in {'accept', 'decline'}:
        messages.error(request, 'Invalid fare response option.')
        return redirect('core:my_bookings')
    try:
        booking = respond_fare_change(request.user, booking_id=booking_id, accept=(decision == 'accept'))
        if decision == 'accept':
            messages.success(
                request,
                f'Agreed fare updated to Rs. {booking.agreed_price_per_seat:,} / seat (Total: Rs. {booking.agreed_total:,}).',
            )
        else:
            messages.info(
                request,
                f'Fare proposal declined. Your original agreed fare of Rs. {booking.agreed_price_per_seat:,} / seat remains locked.',
            )
    except DomainRuleError as exc:
        messages.error(request, str(exc))
    return redirect('core:my_bookings')


@verified_provider_required
def provider_dashboard_view(request):
    """Multi-listing Provider Dashboard with passenger requests, confirmed roster, and controls (SRS F4, F5, F6, F10)."""
    sync_departed_rides()
    rides = list(
        _rides_annotated_queryset()
        .filter(provider=request.user)
        .prefetch_related(
            Prefetch(
                'bookings',
                queryset=Booking.objects.select_related('traveler').order_by(
                    Case(
                        When(status=Booking.Status.PENDING, then=0),
                        When(status=Booking.Status.CONFIRMED, then=1),
                        default=2,
                        output_field=IntegerField(),
                    ),
                    '-created_at',
                ),
            )
        )
        .order_by('-created_at')
    )
    active_rides = [r for r in rides if r.status in {Ride.Status.ACTIVE, Ride.Status.FULL}]
    history_rides = [r for r in rides if r.status in {Ride.Status.COMPLETED, Ride.Status.CANCELLED}]

    return render(
        request,
        'core/provider_dashboard.html',
        {
            'active_rides': active_rides,
            'history_rides': history_rides,
            'fare_form': FareProposalForm(),
            'broadcast_form': MessageForm(),
        },
    )


@verified_provider_required
def ride_create_view(request):
    """Post a new ride listing (SRS F4, BR-2)."""
    if request.method == 'POST':
        form = RideForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            ride = Ride.objects.create(
                provider=request.user,
                origin=data['origin'].strip(),
                destination=data['destination'].strip(),
                pickup_point=data['pickup_point'],
                departure=data['departure'],
                vehicle_type=data['vehicle_type'],
                capacity=data['capacity'],
                price_per_seat=data['price_per_seat'],
                notes=data.get('notes', '').strip(),
                status=Ride.Status.ACTIVE,
            )
            record_audit(
                request.user,
                'RIDE_CREATE',
                f'Ride #{ride.pk} ({ride.origin} -> {ride.destination})',
                reason=f'Capacity {ride.capacity}, Rs. {ride.price_per_seat}/seat.',
            )
            messages.success(request, 'Ride listing published and now visible in Join a Ride search!')
            return redirect('core:provider_dashboard')
    else:
        form = RideForm()

    return render(
        request,
        'core/ride_form.html',
        {
            'form': form,
            'is_edit': False,
            'common_locations': COMMON_LOCATIONS,
        },
    )


@verified_provider_required
def ride_edit_view(request, ride_id):
    """Amend an owned ride listing (SRS F4, BR-3, BR-7)."""
    ride = get_object_or_404(_rides_annotated_queryset(), pk=ride_id)
    if ride.provider_id != request.user.id:
        raise PermissionDenied('You can only edit your own ride listings (BR-3).')

    if request.method == 'POST':
        form = RideForm(request.POST)
        if form.is_valid():
            try:
                update_ride_listing(request.user, ride.pk, form.cleaned_data)
                messages.success(
                    request,
                    'Ride listing updated. Affected passengers were notified of any schedule or pickup changes.',
                )
                return redirect('core:provider_dashboard')
            except DomainRuleError as exc:
                form.add_error(None, str(exc))
    else:
        if ride.pickup_point in Ride.CAMPUS_PICKUP_OPTIONS:
            pickup_choice = ride.pickup_point
            pickup_custom = ''
        else:
            pickup_choice = 'custom'
            pickup_custom = ride.pickup_point

        local_dep = timezone.localtime(ride.departure)
        form = RideForm(
            initial={
                'origin': ride.origin,
                'destination': ride.destination,
                'pickup_choice': pickup_choice,
                'pickup_custom': pickup_custom,
                'departure': local_dep.strftime('%Y-%m-%dT%H:%M'),
                'vehicle_type': ride.vehicle_type,
                'capacity': ride.capacity,
                'price_per_seat': ride.price_per_seat,
                'notes': ride.notes,
            }
        )

    return render(
        request,
        'core/ride_form.html',
        {
            'form': form,
            'ride': ride,
            'is_edit': True,
            'common_locations': COMMON_LOCATIONS,
        },
    )


@verified_provider_required
@require_POST
def ride_cancel_view(request, ride_id):
    """Cancel an owned ride listing and notify all passengers (SRS F4)."""
    reason = request.POST.get('reason', '')
    try:
        cancel_ride_listing(request.user, ride_id=ride_id, reason=reason)
        messages.success(request, 'Ride cancelled and all affected passengers have been notified.')
    except DomainRuleError as exc:
        messages.error(request, str(exc))
    return redirect('core:provider_dashboard')


@verified_provider_required
@require_POST
def booking_decide_view(request, booking_id):
    """Provider Accept/Reject action using row-level locking (SRS F5, DB-3)."""
    decision = request.POST.get('decision', '')
    reason = request.POST.get('reason', '')
    try:
        booking = decide_booking(request.user, booking_id=booking_id, decision=decision, reason=reason)
        if decision == 'accept':
            messages.success(
                request,
                f'Confirmed {booking.seats} seat(s) for {booking.traveler.name} at Rs. {booking.agreed_total:,}.',
            )
        else:
            messages.info(request, f'Booking request from {booking.traveler.name} rejected.')
    except LockTimeoutError as exc:
        messages.warning(request, str(exc))
    except DomainRuleError as exc:
        messages.error(request, str(exc))
    return redirect('core:provider_dashboard')


@verified_provider_required
@require_POST
def booking_payment_marker_view(request, booking_id):
    """Provider manual Paid/Unpaid toggle (SRS F10)."""
    try:
        booking = toggle_payment_marker(request.user, booking_id=booking_id)
        messages.success(
            request,
            f'Payment status for {booking.traveler.name} set to {booking.get_payment_marker_display()} (Recorded by provider).',
        )
    except DomainRuleError as exc:
        messages.error(request, str(exc))
    return redirect('core:provider_dashboard')


@verified_provider_required
@require_POST
def booking_propose_fare_view(request, booking_id):
    """Provider proposes a new per-seat fare on a confirmed booking (SRS F6, BR-8)."""
    form = FareProposalForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'Please enter a valid positive whole rupee amount.')
        return redirect('core:provider_dashboard')
    try:
        record = propose_fare_change(
            request.user,
            booking_id=booking_id,
            new_price_per_seat=form.cleaned_data['proposed_price_per_seat'],
        )
        messages.success(
            request,
            f'Proposed Rs. {record.new_price_per_seat:,}/seat sent to traveler for confirmation.',
        )
    except DomainRuleError as exc:
        messages.error(request, str(exc))
    return redirect('core:provider_dashboard')


@login_required
def messages_inbox_view(request):
    """List all ride-linked conversation threads the user participates in (SRS F7)."""
    sync_departed_rides()
    user = request.user
    raw_messages = (
        Message.objects.select_related('ride', 'ride__provider', 'thread_traveler', 'sender')
        .filter(Q(thread_traveler=user) | Q(ride__provider=user))
        .order_by('-sent_at', '-id')
    )

    threads_map = {}
    for msg in raw_messages:
        key = (msg.ride_id, msg.thread_traveler_id)
        if key not in threads_map:
            threads_map[key] = {
                'ride': msg.ride,
                'traveler': msg.thread_traveler,
                'last_message': msg,
                'unread_count': 0,
            }
        is_unread_for_user = (
            msg.read_at is None
            and msg.sender_id != user.id
            and (msg.recipient_id == user.id or (msg.is_broadcast and msg.thread_traveler_id == user.id))
        )
        if is_unread_for_user:
            threads_map[key]['unread_count'] += 1

    return render(
        request,
        'core/messages_inbox.html',
        {'threads': list(threads_map.values())},
    )


@login_required
def ride_message_start_view(request, ride_id):
    """Open or start a traveler's private ride-linked message thread with the provider (SRS F7)."""
    ride = get_object_or_404(Ride, pk=ride_id)
    if ride.provider_id == request.user.id:
        messages.info(request, 'Use the Messages inbox or Provider Dashboard to message specific passengers or broadcast.')
        return redirect('core:messages_inbox')
    return redirect('core:ride_thread', ride_id=ride.pk, traveler_id=request.user.id)


@login_required
def ride_thread_view(request, ride_id, traveler_id):
    """
    Private ride-linked conversation between ride.provider and thread_traveler (SRS F7, SEC-3, SEC-4).
    Strictly authorized on the server; switches to read-only if ride is Cancelled or Completed.
    """
    sync_departed_rides()
    ride = get_object_or_404(_rides_annotated_queryset(), pk=ride_id)
    thread_traveler = get_object_or_404(User, pk=traveler_id)

    if request.user.id not in {ride.provider_id, thread_traveler.id}:
        raise PermissionDenied('Only the ride provider and thread traveler may view this conversation.')
    if ride.provider_id == thread_traveler.id:
        raise PermissionDenied('Invalid ride conversation participant.')

    other_user = thread_traveler if request.user.id == ride.provider_id else ride.provider

    if request.method == 'POST':
        form = MessageForm(request.POST)
        if form.is_valid():
            try:
                send_ride_message(
                    sender=request.user,
                    ride=ride,
                    thread_traveler=thread_traveler,
                    body=form.cleaned_data['body'],
                    is_broadcast=False,
                )
                return redirect('core:ride_thread', ride_id=ride.pk, traveler_id=thread_traveler.id)
            except DomainRuleError as exc:
                form.add_error(None, str(exc))
    else:
        form = MessageForm()

    # Mark incoming messages in this thread as read
    Message.objects.filter(
        ride=ride,
        thread_traveler=thread_traveler,
        read_at__isnull=True,
    ).filter(
        Q(recipient=request.user) | Q(is_broadcast=True, thread_traveler=request.user)
    ).exclude(sender=request.user).update(read_at=timezone.now())

    thread_messages = (
        Message.objects.select_related('sender')
        .filter(ride=ride, thread_traveler=thread_traveler)
        .order_by('sent_at', 'id')
    )

    user_has_blocked_other = UserBlock.objects.filter(blocker=request.user, blocked=other_user).exists()
    blocked_either_way = is_messaging_blocked(request.user, other_user)

    return render(
        request,
        'core/ride_thread.html',
        {
            'ride': ride,
            'thread_traveler': thread_traveler,
            'other_user': other_user,
            'thread_messages': thread_messages,
            'form': form,
            'user_has_blocked_other': user_has_blocked_other,
            'blocked_either_way': blocked_either_way,
        },
    )


@verified_provider_required
@require_POST
def ride_broadcast_view(request, ride_id):
    """Provider broadcast message to all confirmed passengers on a ride (SRS F7)."""
    ride = get_object_or_404(Ride, pk=ride_id)
    if ride.provider_id != request.user.id:
        raise PermissionDenied('Only the ride provider can send ride broadcasts.')

    form = MessageForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'Broadcast message must be between 1 and 1,000 characters.')
        return redirect('core:provider_dashboard')

    try:
        sent_list = send_ride_message(
            sender=request.user,
            ride=ride,
            thread_traveler=request.user,
            body=form.cleaned_data['body'],
            is_broadcast=True,
        )
        messages.success(
            request,
            f'Broadcast sent to {len(sent_list)} confirmed passenger(s).',
        )
    except DomainRuleError as exc:
        messages.error(request, str(exc))
    return redirect('core:provider_dashboard')


@login_required
@require_POST
def toggle_block_user_view(request, user_id):
    """Block or unblock messages from another user (SRS 4.7.3, SR-3)."""
    target = get_object_or_404(User, pk=user_id)
    if target.id == request.user.id:
        messages.error(request, 'You cannot block yourself.')
        return redirect('core:messages_inbox')

    existing = UserBlock.objects.filter(blocker=request.user, blocked=target)
    if existing.exists():
        existing.delete()
        messages.info(request, f'Unblocked messages from {target.name}.')
    else:
        UserBlock.objects.create(blocker=request.user, blocked=target)
        messages.warning(request, f'Blocked messages from {target.name}. Neither party can send messages to the other.')

    next_url = request.POST.get('next')
    if next_url and next_url.startswith('/'):
        return redirect(next_url)
    return redirect('core:messages_inbox')


@login_required
def messages_poll_view(request):
    """Lightweight polling endpoint for unread message counts & live thread updates (SRS TBD-2, PR-5)."""
    unread_messages = (
        Message.objects.filter(read_at__isnull=True)
        .filter(
            Q(recipient=request.user)
            | (Q(is_broadcast=True) & Q(thread_traveler=request.user) & ~Q(sender=request.user))
        )
        .count()
    )
    payload = {'unread_messages': unread_messages}

    ride_id = request.GET.get('ride_id')
    traveler_id = request.GET.get('traveler_id')
    last_id = request.GET.get('last_id')
    if ride_id and traveler_id:
        try:
            ride = Ride.objects.get(pk=int(ride_id))
            t_id = int(traveler_id)
            if request.user.id in {ride.provider_id, t_id}:
                qs = Message.objects.select_related('sender').filter(
                    ride=ride,
                    thread_traveler_id=t_id,
                )
                if last_id and last_id.isdigit():
                    qs = qs.filter(id__gt=int(last_id))
                payload['new_messages'] = [
                    {
                        'id': m.id,
                        'sender_name': m.sender.name,
                        'is_self': m.sender_id == request.user.id,
                        'is_broadcast': m.is_broadcast,
                        'body': m.body,
                        'sent_at': timezone.localtime(m.sent_at).strftime('%d %b %Y, %I:%M %p PKT'),
                    }
                    for m in qs.order_by('sent_at', 'id')
                ]
        except (ValueError, Ride.DoesNotExist):
            pass

    return JsonResponse(payload)


@login_required
def notifications_view(request):
    """List newest-first notifications with read/unread indicators and controls (SRS F8)."""
    notifications = list(Notification.objects.filter(user=request.user).order_by('-created_at', '-id')[:100])
    unread_total = sum(1 for n in notifications if not n.is_read)
    return render(
        request,
        'core/notifications.html',
        {'notifications': notifications, 'unread_total': unread_total},
    )


@login_required
def notification_mark_read_view(request, notif_id):
    """Mark a single notification as read and navigate to its target link if requested."""
    notif = get_object_or_404(Notification, pk=notif_id, user=request.user)
    if not notif.is_read:
        notif.is_read = True
        notif.save(update_fields=['is_read'])
    if request.GET.get('go') == '1' and notif.link and notif.link.startswith('/'):
        return redirect(notif.link)
    return redirect('core:notifications')


@login_required
@require_POST
def notifications_mark_all_read_view(request):
    """Mark all unread notifications for the user as read."""
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    messages.success(request, 'All notifications marked as read.')
    return redirect('core:notifications')


@login_required
def notifications_poll_view(request):
    """Polling endpoint for navbar unread notification badge (SRS F8, TBD-2, PR-5)."""
    unread = Notification.objects.filter(user=request.user, is_read=False).count()
    return JsonResponse({'unread_notifications': unread})


@login_required
def file_report_view(request, target_type, target_id):
    """File a moderation report against a Ride, User, or Message (SRS F9, SR-3)."""
    normalized_type = target_type.upper()
    if normalized_type not in {Report.TargetType.RIDE, Report.TargetType.USER, Report.TargetType.MESSAGE}:
        raise PermissionDenied('Invalid report target type.')

    target_summary = ''
    back_url = reverse('core:home')
    if normalized_type == Report.TargetType.RIDE:
        target_obj = get_object_or_404(Ride, pk=target_id)
        target_summary = f'Ride #{target_obj.pk}: {target_obj.origin} -> {target_obj.destination} by {target_obj.provider.name}'
        back_url = reverse('core:ride_detail', args=[target_obj.pk])
    elif normalized_type == Report.TargetType.USER:
        target_obj = get_object_or_404(User, pk=target_id)
        target_summary = f'User: {target_obj.name}'
        back_url = reverse('core:ride_search')
    else:
        target_obj = get_object_or_404(Message, pk=target_id)
        if request.user.id not in {target_obj.ride.provider_id, target_obj.thread_traveler_id}:
            raise PermissionDenied('You can only report messages from conversations you participate in.')
        target_summary = f'Message #{target_obj.pk} by {target_obj.sender.name} on Ride #{target_obj.ride_id}'
        back_url = reverse('core:ride_thread', args=[target_obj.ride_id, target_obj.thread_traveler_id])

    if request.method == 'POST':
        form = ReportForm(request.POST)
        if form.is_valid():
            report = Report.objects.create(
                reporter=request.user,
                target_type=normalized_type,
                target_id=target_id,
                reason_category=form.cleaned_data['reason_category'],
                description=form.cleaned_data['description'].strip(),
            )
            record_audit(
                request.user,
                'REPORT_FILE',
                f'Report #{report.pk} ({normalized_type} #{target_id})',
                reason=report.get_reason_category_display(),
            )
            for admin_user in User.objects.filter(Q(role_admin=True) | Q(is_superuser=True), is_active=True):
                create_notification(
                    admin_user,
                    Notification.Type.MODERATION_ACTION,
                    f'New {report.get_target_type_display()} report ({report.get_reason_category_display()}) submitted by {request.user.name}.',
                    link=reverse('core:admin_console'),
                )
            messages.success(request, 'Your report has been submitted to campus moderators for review.')
            return redirect(back_url)
    else:
        form = ReportForm()

    return render(
        request,
        'core/file_report.html',
        {
            'form': form,
            'target_type': normalized_type,
            'target_summary': target_summary,
            'back_url': back_url,
        },
    )


def _enrich_report_context(report: Report) -> dict:
    """Attach targeted item details and surrounding message context for admin review (SRS 4.9.3, SEC-3)."""
    context_info = {
        'report': report,
        'summary': '',
        'target_user_id': None,
        'target_ride_id': None,
        'thread_context': [],
    }
    if report.target_type == Report.TargetType.RIDE:
        ride = Ride.objects.select_related('provider').filter(pk=report.target_id).first()
        if ride:
            context_info['summary'] = f'Ride #{ride.pk}: {ride.origin} -> {ride.destination} by {ride.provider.name} ({ride.get_status_display()})'
            context_info['target_ride_id'] = ride.pk
            context_info['target_user_id'] = ride.provider_id
    elif report.target_type == Report.TargetType.USER:
        u = User.objects.filter(pk=report.target_id).first()
        if u:
            context_info['summary'] = f'User #{u.pk}: {u.name} ({u.email}) — {"Active" if u.is_active else "Disabled"}'
            context_info['target_user_id'] = u.pk
    elif report.target_type == Report.TargetType.MESSAGE:
        msg = Message.objects.select_related('sender', 'ride').filter(pk=report.target_id).first()
        if msg:
            context_info['summary'] = f'Message #{msg.pk} from {msg.sender.name} on Ride #{msg.ride_id}: "{msg.body}"'
            context_info['target_user_id'] = msg.sender_id
            context_info['target_ride_id'] = msg.ride_id
            # Surrounding thread messages only (SEC-3 minimal view)
            surrounding = list(
                Message.objects.select_related('sender')
                .filter(ride_id=msg.ride_id, thread_traveler_id=msg.thread_traveler_id)
                .order_by('sent_at', 'id')[:15]
            )
            context_info['thread_context'] = surrounding
    return context_info


@admin_required
def admin_console_view(request):
    """Administrative Moderation Console (SRS F2, F9, BR-11)."""
    sync_departed_rides()

    verif_status = request.GET.get('verif_status', 'PENDING').upper()
    verif_qs = ProviderProfile.objects.select_related('user', 'verified_by').order_by('-updated_at')
    if verif_status in {
        ProviderProfile.VerificationStatus.PENDING,
        ProviderProfile.VerificationStatus.APPROVED,
        ProviderProfile.VerificationStatus.REJECTED,
        ProviderProfile.VerificationStatus.REVOKED,
    }:
        verif_qs = verif_qs.filter(verification_status=verif_status)

    report_status = request.GET.get('report_status', 'OPEN').upper()
    reports_qs = Report.objects.select_related('reporter', 'resolved_by').order_by('-created_at')
    if report_status in {Report.Status.OPEN, Report.Status.RESOLVED, Report.Status.DISMISSED}:
        reports_qs = reports_qs.filter(status=report_status)

    user_q = request.GET.get('user_q', '').strip()
    users_qs = User.objects.select_related('provider_profile').order_by('-created_at')
    if user_q:
        users_qs = users_qs.filter(Q(name__icontains=user_q) | Q(email__icontains=user_q))

    ride_q = request.GET.get('ride_q', '').strip()
    rides_qs = _rides_annotated_queryset().order_by('-created_at')
    if ride_q:
        rides_qs = rides_qs.filter(
            Q(origin__icontains=ride_q)
            | Q(destination__icontains=ride_q)
            | Q(provider__name__icontains=ride_q)
            | Q(provider__email__icontains=ride_q)
        )

    audit_logs = AuditLog.objects.all()[:50]

    return render(
        request,
        'core/admin_console.html',
        {
            'verif_status': verif_status,
            'verifications': verif_qs[:50],
            'report_status': report_status,
            'report_items': [_enrich_report_context(r) for r in reports_qs[:40]],
            'user_q': user_q,
            'users': users_qs[:30],
            'ride_q': ride_q,
            'rides': rides_qs[:30],
            'audit_logs': audit_logs,
            'pending_verif_count': ProviderProfile.objects.filter(
                verification_status=ProviderProfile.VerificationStatus.PENDING
            ).count(),
            'open_reports_count': Report.objects.filter(status=Report.Status.OPEN).count(),
        },
    )


@admin_required
@require_POST
def admin_verification_action_view(request, profile_id):
    """Approve, Reject, or Revoke provider verification (SRS F2, F9)."""
    action = request.POST.get('action', '')
    check_method = request.POST.get('check_method', 'Manual Admin Check')
    reason = request.POST.get('reason', '')
    try:
        profile = admin_decide_verification(
            request.user,
            profile_id=profile_id,
            action=action,
            check_method=check_method,
            reason=reason,
        )
        messages.success(
            request,
            f'Verification for {profile.user.name} updated to {profile.get_verification_status_display()}.',
        )
    except DomainRuleError as exc:
        messages.error(request, str(exc))
    return redirect('core:admin_console')


@admin_required
@require_POST
def admin_report_action_view(request, report_id):
    """Resolve or Dismiss an abuse report with optional account/ride deactivation (SRS F9)."""
    report = get_object_or_404(Report, pk=report_id)
    action = request.POST.get('action', '')
    note = request.POST.get('resolution_note', '').strip()

    if action not in {'resolve', 'dismiss', 'resolve_disable_ride', 'resolve_disable_user'}:
        messages.error(request, 'Invalid moderation action.')
        return redirect('core:admin_console')

    try:
        with transaction.atomic():
            if action == 'resolve_disable_ride':
                ride_id = report.target_id if report.target_type == Report.TargetType.RIDE else None
                if not ride_id and report.target_type == Report.TargetType.MESSAGE:
                    msg = Message.objects.filter(pk=report.target_id).first()
                    ride_id = msg.ride_id if msg else None
                if ride_id:
                    cancel_ride_listing(
                        request.user,
                        ride_id=ride_id,
                        reason=note or f'Moderation Report #{report.pk} resolved.',
                        admin_override=True,
                    )
            elif action == 'resolve_disable_user':
                target_uid = None
                if report.target_type == Report.TargetType.USER:
                    target_uid = report.target_id
                elif report.target_type == Report.TargetType.RIDE:
                    ride = Ride.objects.filter(pk=report.target_id).first()
                    target_uid = ride.provider_id if ride else None
                elif report.target_type == Report.TargetType.MESSAGE:
                    msg = Message.objects.filter(pk=report.target_id).first()
                    target_uid = msg.sender_id if msg else None
                if target_uid:
                    admin_toggle_user_active(
                        request.user,
                        target_user_id=target_uid,
                        activate=False,
                        reason=note or f'Moderation Report #{report.pk} resolved.',
                    )

            report.status = (
                Report.Status.DISMISSED if action == 'dismiss' else Report.Status.RESOLVED
            )
            report.resolved_by = request.user
            report.resolution_note = note
            report.resolved_at = timezone.now()
            report.save()

            record_audit(
                request.user,
                'REPORT_DISMISS' if action == 'dismiss' else 'REPORT_RESOLVE',
                f'Report #{report.pk} ({report.target_type} #{report.target_id})',
                reason=note or f'Action: {action}',
            )
            create_notification(
                report.reporter,
                Notification.Type.MODERATION_ACTION,
                f'Your moderation report #{report.pk} has been reviewed and marked as {report.get_status_display()}.',
                link=reverse('core:notifications'),
            )
        messages.success(request, f'Report #{report.pk} updated to {report.get_status_display()}.')
    except DomainRuleError as exc:
        messages.error(request, str(exc))

    return redirect('core:admin_console')


@admin_required
@require_POST
def admin_toggle_user_view(request, user_id):
    """Enable or Disable a user account from Admin Console (SRS F9)."""
    activate = request.POST.get('activate') == '1'
    reason = request.POST.get('reason', '')
    try:
        user = admin_toggle_user_active(request.user, target_user_id=user_id, activate=activate, reason=reason)
        messages.success(
            request,
            f'Account for {user.name} has been {"enabled" if user.is_active else "disabled"}.',
        )
    except DomainRuleError as exc:
        messages.error(request, str(exc))
    return redirect('core:admin_console')


@admin_required
@require_POST
def admin_disable_ride_view(request, ride_id):
    """Disable a ride listing and notify affected passengers (SRS F9)."""
    reason = request.POST.get('reason', '')
    try:
        ride = cancel_ride_listing(request.user, ride_id=ride_id, reason=reason, admin_override=True)
        messages.success(request, f'Ride #{ride.pk} disabled and affected passengers notified.')
    except DomainRuleError as exc:
        messages.error(request, str(exc))
    return redirect('core:admin_console')


def help_guide_view(request):
    """One-page user documentation & verification disclosure (SRS Section 2.6, SR-1, SR-2)."""
    return render(request, 'core/help_guide.html')


def custom_403_view(request, exception=None):
    return render(request, '403.html', {'error_message': str(exception) if exception else ''}, status=403)


def custom_404_view(request, exception=None):
    return render(request, '404.html', status=404)


def custom_500_view(request):
    return render(request, '500.html', status=500)
