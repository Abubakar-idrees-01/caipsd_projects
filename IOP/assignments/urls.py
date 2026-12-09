from django.urls import path

from . import views

urlpatterns = [
    path('my/assignments/', views.my_assignments, name='my-assignments'),
    path('my/assignments/<uuid:assignment_id>/respond/', views.offer_response, name='offer-response'),
    path('my/assignments/<uuid:assignment_id>/progress/', views.progress_update, name='progress-update'),
    path('lead/assignments/<uuid:assignment_id>/feedback/', views.completion_feedback, name='completion-feedback'),
    path('lead/assignments/<uuid:assignment_id>/reassign/', views.reassign_work, name='assignment-reassign'),
    path('my/notifications/', views.notification_inbox, name='notification-inbox'),
    path('my/notifications/<uuid:notification_id>/read/', views.mark_notification_read, name='notification-read'),
]
