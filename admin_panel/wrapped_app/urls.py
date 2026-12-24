from django.urls import path

from . import views

app_name = "wrapped_app"

urlpatterns = [path("<str:token>/", views.page, name="page")]
