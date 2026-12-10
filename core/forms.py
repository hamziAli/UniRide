"""
Validated forms for UniRide: Ride-Share Hub.

All forms follow SRS Section 3.1, 4.1-4.10, and QA-3 (visible labels, field-level errors).
"""

from django import forms
from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.utils import timezone

from core.models import ProviderProfile, Report, Ride, User


class RegistrationForm(forms.Form):
    """User registration supporting Traveler, Provider, or Dual roles (SRS 2.3, 4.1.3)."""

    ROLE_CHOICES = [
        ('traveler', 'Traveler — Find and book rides'),
        ('provider', 'Provider — Offer rides (requires GIKI Verified approval)'),
        ('both', 'Both Traveler & Provider'),
    ]

    name = forms.CharField(
        max_length=150,
        label='Full Name',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Ayesha Khan', 'autocomplete': 'name'}),
    )
    email = forms.EmailField(
        max_length=254,
        label='Email Address',
        widget=forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'you@giki.edu.pk or email', 'autocomplete': 'email'}),
    )
    role_choice = forms.ChoiceField(
        choices=ROLE_CHOICES,
        initial='traveler',
        label='Account Role',
        widget=forms.RadioSelect(attrs={'class': 'form-check-input'}),
    )
    contact_preference = forms.ChoiceField(
        choices=User.CONTACT_PREF_CHOICES,
        initial='In-App Messaging',
        label='Preferred Contact Method',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    password1 = forms.CharField(
        label='Password (minimum 8 characters)',
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': 'At least 8 characters', 'autocomplete': 'new-password'}),
    )
    password2 = forms.CharField(
        label='Confirm Password',
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': 'Re-enter password', 'autocomplete': 'new-password'}),
    )
    pilot_consent = forms.BooleanField(
        required=True,
        label='I acknowledge the safety notice above and consent to participate in UniRide.',
        error_messages={'required': 'You must acknowledge the responsibility & pilot notice to register.'},
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError('An account with this email address already exists.')
        return email

    def clean_password1(self):
        password = self.cleaned_data.get('password1', '')
        if len(password) < 8:
            raise ValidationError('Password must be at least 8 characters long.')
        validate_password(password)
        return password

    def clean(self):
        cleaned = super().clean()
        p1 = cleaned.get('password1')
        p2 = cleaned.get('password2')
        if p1 and p2 and p1 != p2:
            self.add_error('password2', 'Passwords do not match.')
        return cleaned


class LoginForm(forms.Form):
    """Email/password login form."""

    email = forms.EmailField(
        label='Email Address',
        widget=forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'you@giki.edu.pk', 'autocomplete': 'email'}),
    )
    password = forms.CharField(
        label='Password',
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': 'Enter your password', 'autocomplete': 'current-password'}),
    )


class ProfileUpdateForm(forms.Form):
    """Self-service profile edit (name, contact preference, optional Provider role opt-in)."""

    name = forms.CharField(
        max_length=150,
        label='Full Name',
        widget=forms.TextInput(attrs={'class': 'form-control'}),
    )
    contact_preference = forms.ChoiceField(
        choices=User.CONTACT_PREF_CHOICES,
        label='Preferred Contact Method',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    enable_provider_role = forms.BooleanField(
        required=False,
        label='Enable Provider role (lets you apply for "GIKI Verified" and post rides)',
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )


class ChangePasswordForm(forms.Form):
    """Password change requiring current password verification (SRS 4.1.3)."""

    current_password = forms.CharField(
        label='Current Password',
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'autocomplete': 'current-password'}),
    )
    new_password1 = forms.CharField(
        label='New Password (minimum 8 characters)',
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'autocomplete': 'new-password'}),
    )
    new_password2 = forms.CharField(
        label='Confirm New Password',
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'autocomplete': 'new-password'}),
    )

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_current_password(self):
        current = self.cleaned_data.get('current_password', '')
        if not self.user.check_password(current):
            raise ValidationError('Your current password is incorrect.')
        return current

    def clean_new_password1(self):
        password = self.cleaned_data.get('new_password1', '')
        if len(password) < 8:
            raise ValidationError('New password must be at least 8 characters long.')
        validate_password(password, user=self.user)
        return password

    def clean(self):
        cleaned = super().clean()
        p1 = cleaned.get('new_password1')
        p2 = cleaned.get('new_password2')
        if p1 and p2 and p1 != p2:
            self.add_error('new_password2', 'New passwords do not match.')
        return cleaned


class ProviderVerificationForm(forms.Form):
    """Community identity verification request form (SRS F2, SEC-7: no ID scans or reg numbers)."""

    provider_type = forms.ChoiceField(
        choices=ProviderProfile.ProviderType.choices,
        label='Provider Type',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    institutional_email = forms.EmailField(
        max_length=254,
        label='Work / Institutional Email',
        help_text='Use your @giki.edu.pk or service email. Never enter CNIC or student registration numbers.',
        widget=forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'provider@giki.edu.pk'}),
    )
    service_description = forms.CharField(
        max_length=255,
        required=False,
        label='Service Summary (Optional)',
        help_text='Briefly describe routes or transport type (e.g. "Weekend GIKI-Islamabad personal carpool").',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Weekend GIKI <-> Islamabad carpool'}),
    )


class RideFilterForm(forms.Form):
    """Persistent contextual search filter form (SRS F3)."""

    PICKUP_FILTER_CHOICES = [
        ('', 'All Campus Pickup Points'),
        ('GIKI Main Gate', 'GIKI Main Gate'),
        ('Academic Block', 'Academic Block'),
        ('Hostels', 'Hostels'),
        ('custom', 'Other / Custom Location'),
    ]

    SORT_CHOICES = [
        ('departure', 'Soonest Departure'),
        ('price', 'Lowest Price (Rs./seat)'),
    ]

    pickup_choice = forms.ChoiceField(
        choices=PICKUP_FILTER_CHOICES,
        required=False,
        label='Pickup Point',
        widget=forms.Select(attrs={'class': 'form-select', 'id': 'id_filter_pickup_choice'}),
    )
    pickup_custom = forms.CharField(
        max_length=120,
        required=False,
        label='Custom Pickup Location',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Enter pickup location', 'id': 'id_filter_pickup_custom'}),
    )
    origin = forms.CharField(
        max_length=120,
        required=False,
        label='Origin',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. GIKI (Topi)', 'list': 'city-suggestions'}),
    )
    destination = forms.CharField(
        max_length=120,
        required=False,
        label='Destination',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Islamabad, Lahore', 'list': 'city-suggestions'}),
    )
    date = forms.DateField(
        required=False,
        label='Departure Date (On/After)',
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
    )
    time = forms.TimeField(
        required=False,
        label='Departure Time (From)',
        widget=forms.TimeInput(attrs={'class': 'form-control', 'type': 'time'}),
    )
    max_price = forms.IntegerField(
        required=False,
        label='Max Price (Rs. / seat)',
        widget=forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 2000', 'step': '1'}),
    )
    include_full = forms.BooleanField(
        required=False,
        label='Include full rides (0 seats left)',
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )
    sort = forms.ChoiceField(
        choices=SORT_CHOICES,
        required=False,
        initial='departure',
        label='Sort By',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    def clean_date(self):
        val = self.cleaned_data.get('date')
        if val is not None:
            today_pkt = timezone.localdate()
            if val < today_pkt:
                raise ValidationError('Departure date filter cannot be in the past.')
        return val

    def clean_max_price(self):
        val = self.cleaned_data.get('max_price')
        if val is not None and val <= 0:
            raise ValidationError('Maximum price per seat must be greater than Rs. 0.')
        return val


class RideForm(forms.Form):
    """Create or amend a ride listing (SRS F4)."""

    PICKUP_CHOICES = [
        ('GIKI Main Gate', 'GIKI Main Gate'),
        ('Academic Block', 'Academic Block'),
        ('Hostels', 'Hostels'),
        ('custom', 'Other / Custom Location'),
    ]

    origin = forms.CharField(
        max_length=120,
        initial='GIKI (Topi)',
        label='Origin',
        widget=forms.TextInput(attrs={'class': 'form-control', 'list': 'city-suggestions', 'placeholder': 'e.g. GIKI (Topi)'}),
    )
    destination = forms.CharField(
        max_length=120,
        label='Destination',
        widget=forms.TextInput(attrs={'class': 'form-control', 'list': 'city-suggestions', 'placeholder': 'e.g. Islamabad, Lahore, Peshawar'}),
    )
    pickup_choice = forms.ChoiceField(
        choices=PICKUP_CHOICES,
        label='Campus / Specific Pickup Point',
        widget=forms.Select(attrs={'class': 'form-select', 'id': 'id_ride_pickup_choice'}),
    )
    pickup_custom = forms.CharField(
        max_length=120,
        required=False,
        label='Custom Pickup Point',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Specify pickup point', 'id': 'id_ride_pickup_custom'}),
    )
    departure = forms.DateTimeField(
        label='Departure Date & Time (PKT, UTC+5)',
        input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M'],
        widget=forms.DateTimeInput(
            format='%Y-%m-%dT%H:%M',
            attrs={'class': 'form-control', 'type': 'datetime-local'},
        ),
    )
    vehicle_type = forms.ChoiceField(
        choices=Ride.VEHICLE_CHOICES,
        label='Vehicle Type',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    capacity = forms.IntegerField(
        min_value=1,
        max_value=60,
        label='Total Seat Capacity',
        widget=forms.NumberInput(attrs={'class': 'form-control', 'min': '1', 'max': '60'}),
    )
    price_per_seat = forms.IntegerField(
        min_value=1,
        label='Price per Seat (Rs.)',
        widget=forms.NumberInput(attrs={'class': 'form-control', 'min': '1', 'step': '1', 'placeholder': 'Whole number in PKR'}),
    )
    notes = forms.CharField(
        max_length=255,
        required=False,
        label='Trip / Luggage Notes (Optional)',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 1 medium bag per passenger, AC available'}),
    )

    def clean_departure(self):
        dt = self.cleaned_data['departure']
        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt, timezone.get_current_timezone())
        if dt <= timezone.now():
            raise ValidationError('Departure date and time must be in the future (PKT).')
        return dt

    def clean_capacity(self):
        cap = self.cleaned_data['capacity']
        max_cap = getattr(settings, 'UNIRIDE_MAX_SEATS_CAPACITY', 60)
        if cap < 1 or cap > max_cap:
            raise ValidationError(f'Seat capacity must be between 1 and {max_cap}.')
        return cap

    def clean(self):
        cleaned = super().clean()
        pickup_choice = cleaned.get('pickup_choice')
        pickup_custom = (cleaned.get('pickup_custom') or '').strip()
        if pickup_choice == 'custom':
            if not pickup_custom:
                self.add_error('pickup_custom', 'Please enter a custom pickup point.')
            else:
                cleaned['pickup_point'] = pickup_custom
        else:
            cleaned['pickup_point'] = pickup_choice
        return cleaned


class BookingRequestForm(forms.Form):
    """Seat reservation request form (SRS F5)."""

    seats = forms.IntegerField(
        min_value=1,
        label='Seats to Request',
        widget=forms.NumberInput(attrs={'class': 'form-control', 'min': '1', 'value': '1'}),
    )

    def __init__(self, *args, max_seats=6, **kwargs):
        super().__init__(*args, **kwargs)
        cap_limit = min(max_seats, getattr(settings, 'UNIRIDE_MAX_SEATS_PER_BOOKING', 6))
        self.max_seats = max(1, cap_limit)
        self.fields['seats'].max_value = self.max_seats
        self.fields['seats'].widget.attrs['max'] = str(self.max_seats)

    def clean_seats(self):
        seats = self.cleaned_data['seats']
        if seats < 1 or seats > self.max_seats:
            raise ValidationError(f'Please choose between 1 and {self.max_seats} seat(s).')
        return seats


class MessageForm(forms.Form):
    """Ride-linked message / broadcast form (1-1000 chars, SRS F7)."""

    body = forms.CharField(
        min_length=1,
        max_length=1000,
        label='Message',
        widget=forms.Textarea(
            attrs={
                'class': 'form-control',
                'rows': 3,
                'maxlength': '1000',
                'placeholder': 'Write a message (1–1,000 characters) to coordinate pickup details...',
            }
        ),
    )

    def clean_body(self):
        text = self.cleaned_data['body'].strip()
        if not text:
            raise ValidationError('Message cannot be empty.')
        if len(text) > 1000:
            raise ValidationError('Message cannot exceed 1,000 characters.')
        return text


class ReportForm(forms.Form):
    """Abuse/safety report form for Ride, User, or Message (SRS F9)."""

    reason_category = forms.ChoiceField(
        choices=Report.ReasonCategory.choices,
        label='Reason Category',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    description = forms.CharField(
        required=False,
        max_length=1000,
        label='Additional Details (Optional)',
        widget=forms.Textarea(
            attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Provide context to help campus moderators review this report...',
            }
        ),
    )


class FareProposalForm(forms.Form):
    """Provider fare adjustment proposal form (SRS F6)."""

    proposed_price_per_seat = forms.IntegerField(
        min_value=1,
        label='New Price per Seat (Rs.)',
        widget=forms.NumberInput(attrs={'class': 'form-control form-control-sm', 'min': '1', 'step': '1'}),
    )
