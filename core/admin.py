from django.contrib import admin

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
    UserBlock,
)

admin.site.register(User)
admin.site.register(ProviderProfile)
admin.site.register(Ride)
admin.site.register(RideScheduleHistory)
admin.site.register(Booking)
admin.site.register(FareAgreementRecord)
admin.site.register(Message)
admin.site.register(UserBlock)
admin.site.register(Notification)
admin.site.register(Report)
admin.site.register(AuditLog)
