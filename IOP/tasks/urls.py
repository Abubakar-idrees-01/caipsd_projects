from django.urls import path

from . import views

urlpatterns = [
    path('lead/tasks/', views.task_list, name='task-list'),
    path('lead/tasks/new/', views.task_create, name='task-create'),
    path('lead/tasks/<uuid:task_id>/edit/', views.task_edit, name='task-edit'),
    path('lead/tasks/<uuid:task_id>/cancel/', views.task_cancel, name='task-cancel'),
    path('lead/tasks/<uuid:task_id>/allocation/', views.task_allocation, name='task-allocation'),
    path('lead/recommendations/<uuid:recommendation_id>/approve/', views.recommendation_approve, name='recommendation-approve'),
    path('lead/recommendations/<uuid:recommendation_id>/reject/', views.recommendation_reject, name='recommendation-reject'),
]
