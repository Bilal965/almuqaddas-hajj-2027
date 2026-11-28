"""Custom authentication backend allowing login with either username or email."""
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q

UserModel = get_user_model()


class EmailOrUsernameBackend(ModelBackend):
    """Authenticates a user by matching username or case-insensitive email address."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get(UserModel.USERNAME_FIELD)
        if not username or not password:
            return None

        identifier = username.strip()
        try:
            user = UserModel.objects.filter(
                Q(username__iexact=identifier) | Q(email__iexact=identifier)
            ).order_by('id').first()
        except UserModel.DoesNotExist:
            return None

        if user and user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
