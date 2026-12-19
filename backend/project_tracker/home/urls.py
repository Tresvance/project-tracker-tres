from django.urls import path

from .views import github_webhook

# Only the GitHub webhook is exposed; everything else is managed in the Django admin.
urlpatterns = [
    path('github-webhook/', github_webhook, name='github-webhook'),
]
