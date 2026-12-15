"""Signals to ensure UserProfile exists and group membership stays synced."""

from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import RoleChoices, UserProfile


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def ensure_user_profile(sender, instance, created, **kwargs):
    if created:
        default_role = (
            RoleChoices.SUPER_ADMIN
            if instance.is_superuser
            else RoleChoices.PASTOR_COMMITTEE
        )
        UserProfile.objects.get_or_create(user=instance, defaults={"role": default_role})
