from django.urls import path

from . import views

urlpatterns = [
    path('lead/teams/<uuid:team_id>/roster/', views.team_roster, name='team-roster'),
    path('lead/teams/<uuid:team_id>/availability/', views.team_availability, name='team-availability'),
    path('lead/teams/<uuid:team_id>/reports/', views.team_reports, name='team-reports'),
    path('lead/teams/<uuid:team_id>/roster/<uuid:membership_id>/remove/', views.remove_team_intern, name='team-intern-remove'),
]
