from flask_login import UserMixin


class User(UserMixin):
    def __init__(self, row):
        self.id = str(row["id"])
        self.full_name = row["full_name"]
        self.email = row["email"]
        self.role = row["role"]
        self._active = bool(row["is_active"])

    @property
    def is_active(self):
        return self._active

    @property
    def is_admin(self):
        return self.role == "admin"
