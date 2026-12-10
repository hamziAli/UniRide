"""URL routes for UniRide: Ride-Share Hub."""

from django.urls import path

from core import views

app_name = 'core'

urlpatterns = [
    path('', views.home_view, name='home'),
    path('register/', views.register_view, name='register'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('profile/', views.profile_view, name='profile'),
    path('help/', views.help_guide_view, name='help_guide'),

    # Provider Verification (F2)
    path('provider/verification/', views.provider_verification_view, name='provider_verification'),
    path('provider/verify-email/<str:token>/', views.verify_email_token_view, name='verify_email_token'),

    # Ride Discovery & Details (F3)
    path('rides/', views.ride_search_view, name='ride_search'),
    path('rides/<int:ride_id>/', views.ride_detail_view, name='ride_detail'),
    path('rides/<int:ride_id>/book/', views.ride_book_view, name='ride_book'),

    # Traveler Bookings (F5, F6)
    path('bookings/', views.my_bookings_view, name='my_bookings'),
    path('bookings/<int:booking_id>/cancel/', views.booking_cancel_view, name='booking_cancel'),
    path('bookings/<int:booking_id>/fare-response/', views.booking_fare_response_view, name='booking_fare_response'),

    # Provider Dashboard & Multi-Listing Management (F4, F5, F6, F10)
    path('provider/dashboard/', views.provider_dashboard_view, name='provider_dashboard'),
    path('provider/rides/new/', views.ride_create_view, name='ride_create'),
    path('provider/rides/<int:ride_id>/edit/', views.ride_edit_view, name='ride_edit'),
    path('provider/rides/<int:ride_id>/cancel/', views.ride_cancel_view, name='ride_cancel'),
    path('provider/bookings/<int:booking_id>/decide/', views.booking_decide_view, name='booking_decide'),
    path('provider/bookings/<int:booking_id>/payment-marker/', views.booking_payment_marker_view, name='booking_payment_marker'),
    path('provider/bookings/<int:booking_id>/propose-fare/', views.booking_propose_fare_view, name='booking_propose_fare'),

    # Contextual Ride-Linked Messaging (F7)
    path('messages/', views.messages_inbox_view, name='messages_inbox'),
    path('messages/ride/<int:ride_id>/start/', views.ride_message_start_view, name='ride_message_start'),
    path('messages/ride/<int:ride_id>/thread/<int:traveler_id>/', views.ride_thread_view, name='ride_thread'),
    path('messages/ride/<int:ride_id>/broadcast/', views.ride_broadcast_view, name='ride_broadcast'),
    path('messages/poll/', views.messages_poll_view, name='messages_poll'),
    path('users/<int:user_id>/block/', views.toggle_block_user_view, name='toggle_block_user'),

    # In-App Schedule Notifications (F8)
    path('notifications/', views.notifications_view, name='notifications'),
    path('notifications/<int:notif_id>/read/', views.notification_mark_read_view, name='notification_mark_read'),
    path('notifications/mark-all-read/', views.notifications_mark_all_read_view, name='notifications_mark_all_read'),
    path('notifications/poll/', views.notifications_poll_view, name='notifications_poll'),

    # Reporting & Administrative Moderation Console (F9)
    path('reports/file/<str:target_type>/<int:target_id>/', views.file_report_view, name='file_report'),
    path('moderation/', views.admin_console_view, name='admin_console'),
    path('moderation/verification/<int:profile_id>/', views.admin_verification_action_view, name='admin_verification_action'),
    path('moderation/reports/<int:report_id>/', views.admin_report_action_view, name='admin_report_action'),
    path('moderation/users/<int:user_id>/toggle/', views.admin_toggle_user_view, name='admin_toggle_user'),
    path('moderation/rides/<int:ride_id>/disable/', views.admin_disable_ride_view, name='admin_disable_ride'),
]
