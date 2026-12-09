from django.urls import path

from . import views

urlpatterns = [
    path('my/availability/', views.availability_manage, name='intern-availability'),
    path('my/availability/exceptions/<uuid:exception_id>/delete/', views.delete_exception, name='availability-exception-delete'),
    path('my/availability/capacity/<uuid:override_id>/delete/', views.delete_override, name='capacity-override-delete'),
]
