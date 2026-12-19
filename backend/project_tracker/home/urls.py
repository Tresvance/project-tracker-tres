from django.urls import path

from .views import github_webhook, public_projects

# Public, read-only project list for the React Projects page, plus the GitHub
# webhook. Everything else is managed in the Django admin.
urlpatterns = [
    path('home/', public_projects, name='public-projects'),
    path('github-webhook/', github_webhook, name='github-webhook'),
]
