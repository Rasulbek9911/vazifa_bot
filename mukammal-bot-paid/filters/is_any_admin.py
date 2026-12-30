from aiogram.dispatcher.filters import BoundFilter

from utils.permissions import is_any_admin


class IsAnyAdmin(BoundFilter):
    """Superadmin (ADMINS) yoki istalgan kursning o'z admini"""

    async def check(self, obj) -> bool:
        return await is_any_admin(obj.from_user.id)
