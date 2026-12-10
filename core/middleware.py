"""
Custom middleware for enforcing disabled-account termination and 2-hour inactivity timeout (SRS 4.1.3, TBD-3).
"""

import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.shortcuts import redirect


class ActiveUserAndInactivityMiddleware:
    """
    Ensures:
    1. Disabled accounts are immediately logged out on any request with a clear message.
    2. Authenticated sessions expire after 2 hours (7200s) of inactivity (SRS 4.1.3).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            if not request.user.is_active:
                logout(request)
                messages.error(
                    request,
                    'Your account has been disabled by an administrator. Please contact campus moderation for details.',
                )
                return redirect('core:login')

            now_ts = int(time.time())
            last_ts = request.session.get('_last_activity_ts')
            timeout_seconds = getattr(settings, 'SESSION_COOKIE_AGE', 7200)
            if last_ts is not None and (now_ts - int(last_ts)) > timeout_seconds:
                logout(request)
                messages.warning(
                    request,
                    'Your session expired after 2 hours of inactivity. Please log in again.',
                )
                return redirect('core:login')

            request.session['_last_activity_ts'] = now_ts

        return self.get_response(request)
