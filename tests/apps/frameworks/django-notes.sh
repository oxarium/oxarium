# A table of its own, and a page that writes to it in a transaction.
pipx install django >/dev/null; (cd "$made/$name" && django-admin startproject shop .)
echo Django | put requirements.txt
put notes/__init__.py </dev/null
put notes/models.py <<'P'
from django.db import models


class Note(models.Model):
    text = models.CharField(max_length=50)
P
put notes/migrations/__init__.py </dev/null
put notes/migrations/0001_initial.py <<'P'
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [
        migrations.CreateModel(
            name="Note",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("text", models.CharField(max_length=50)),
            ],
        ),
    ]
P
put shop/urls.py <<'P'
from django.contrib import admin
from django.db import transaction
from django.http import JsonResponse
from django.urls import path

from notes.models import Note


def home(request):
    with transaction.atomic():
        Note.objects.create(text="one")
        return JsonResponse({"notes": Note.objects.filter(text="one").count() > 0})


urlpatterns = [path("", home), path("admin/", admin.site.urls)]
P
sed -i "s/^INSTALLED_APPS = \[/&\n    'notes',/" "$made/$name/shop/settings.py"
text='"notes": true' also=("/admin/login/ 200 Django administration" "/nothing 404")
