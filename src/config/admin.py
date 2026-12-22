"""Changes to the admin of other packages. Imported by `config.apps.AdminConfig`."""

from typing import TYPE_CHECKING, Any

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import User
from django.http import HttpRequest
from django.utils.text import capfirst
from rest_framework.authtoken.models import Token, TokenProxy

from webhooks.admin import GuardedAdmin

# The stubs want a type argument, which the class does not accept at runtime.
if TYPE_CHECKING:
    _UserAdmin = UserAdmin[User]
else:
    _UserAdmin = UserAdmin


class GuardedUserAdmin(GuardedAdmin, _UserAdmin):
    # The key of a user's API token is its primary key, which Django lets the user list filter by.
    hidden_lookups = frozenset({"auth_token", "password"})

    def get_deleted_objects(self, objs: Any, request: HttpRequest) -> Any:
        # The delete confirmation names everything that goes with a user, and a token's name
        # is its key.
        deleted, *rest = super().get_deleted_objects(objs, request)
        return _without_token_keys(deleted), *rest


def _without_token_keys(names: list[Any]) -> list[Any]:
    """Blank the token lines of the nested list of names on a delete confirmation."""
    prefix = f"{capfirst(Token._meta.verbose_name)}: "
    hidden: list[Any] = []
    for name in names:
        if isinstance(name, list):
            hidden.append(_without_token_keys(name))
        else:
            hidden.append(f"{prefix}(hidden)" if name.startswith(prefix) else name)
    return hidden


admin.site.unregister(User)
admin.site.register(User, GuardedUserAdmin)
# Its list shows every key in full. Tokens are made with `manage.py drf_create_token`.
admin.site.unregister(TokenProxy)
