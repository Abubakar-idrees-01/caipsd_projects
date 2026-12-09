from django.urls import path

from . import views

urlpatterns = [
    path('my/profile/', views.profile_edit, name='intern-profile'),
]
