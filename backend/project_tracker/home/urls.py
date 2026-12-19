from django.urls import path

from .views import github_webhook, public_projects
from .work_views import developer_home, task_page

# Public, read-only project list for the React Projects page, the GitHub webhook,
# and the developers' task pages opened from the task email (under /api/ so the
# existing nginx proxy reaches Django). Everything else is in the Django admin.
urlpatterns = [
    path('home/', public_projects, name='public-projects'),
    path('github-webhook/', github_webhook, name='github-webhook'),
    path('work/me/<str:token>/', developer_home, name='work-home'),
    path('work/<str:token>/', task_page, name='work-task'),
]
