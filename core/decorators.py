"""Role-based access control decorators enforcing server-side verification (SRS SEC-2, BR-1..BR-11)."""

from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect


def admin_required(view_func):
    """Allow access only to authenticated Administrators (BR-11, SEC-2)."""

    @login_required
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_administrator:
            raise PermissionDenied('Administrator privileges are required to access the Moderation Console.')
        return view_func(request, *args, **kwargs)

    return _wrapped


def provider_role_required(view_func):
    """Allow access to users holding the Provider role (redirecting non-providers with guidance)."""

    @login_required
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.role_provider:
            messages.warning(
                request,
                'Provider role is required for this section. You can enable it in your Profile.',
            )
            return redirect('core:profile')
        return view_func(request, *args, **kwargs)

    return _wrapped


def verified_provider_required(view_func):
    """Allow ride creation/management only for GIKI Verified providers (BR-2, SEC-2)."""

    @login_required
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.role_provider:
            messages.warning(
                request,
                'Enable the Provider role in your Profile and complete GIKI Verification before posting rides.',
            )
            return redirect('core:profile')
        if not request.user.is_verified_provider:
            messages.warning(
                request,
                'Only GIKI Verified providers can publish or manage ride listings (BR-2). Submit or check your verification status below.',
            )
            return redirect('core:provider_verification')
        return view_func(request, *args, **kwargs)

    return _wrapped
