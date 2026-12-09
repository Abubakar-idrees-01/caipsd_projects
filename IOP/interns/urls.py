from django.urls import path

from . import views

urlpatterns = [
    path('my/profile/', views.profile_edit, name='intern-profile'),
    path('lead/skills/verification/', views.skill_verification_queue, name='skill-verification-queue'),
    path('lead/skills/<uuid:skill_id>/verify/', views.verify_intern_skill, name='skill-verify'),
]
