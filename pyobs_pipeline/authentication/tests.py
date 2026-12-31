from io import StringIO

from django.conf import settings as django_settings
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings

from pyobs_pipeline.authentication.keycloak import resolve_user
from pyobs_pipeline.authentication.models import KeycloakIdentity


class ResolveUserTests(TestCase):
    def test_creates_a_new_user_on_first_login(self):
        user = resolve_user(
            {
                "sub": "sub-1",
                "email": "new@example.org",
                "preferred_username": "newperson",
            }
        )

        self.assertEqual(user.username, "newperson")
        self.assertEqual(user.email, "new@example.org")
        self.assertEqual(KeycloakIdentity.objects.get(user=user).keycloak_sub, "sub-1")

    def test_new_user_is_created_active(self):
        # Authorization is the PYOBS_AUTH['REQUIRED_GROUPS'] claims gate, not local activation -
        # see pyobs-core's specs/design/shared-authz-keycloak.md.
        user = resolve_user({"sub": "sub-2", "email": "pending@example.org"})
        self.assertTrue(user.is_active)

    def test_same_sub_resolves_to_the_same_user_on_a_later_login(self):
        first = resolve_user({"sub": "sub-3", "email": "person@example.org"})
        second = resolve_user({"sub": "sub-3", "email": "person@example.org"})

        self.assertEqual(first.pk, second.pk)
        self.assertEqual(User.objects.filter(email="person@example.org").count(), 1)

    def test_links_an_existing_user_by_email_on_first_keycloak_login(self):
        existing = User.objects.create(username="oldstyle", email="legacy@example.org")

        user = resolve_user({"sub": "sub-4", "email": "legacy@example.org"})

        self.assertEqual(user.pk, existing.pk)
        self.assertEqual(KeycloakIdentity.objects.get(user=existing).keycloak_sub, "sub-4")

    def test_links_an_existing_user_by_username_when_email_does_not_match(self):
        existing = User.objects.create(username="noemail")

        user = resolve_user(
            {
                "sub": "sub-5",
                "email": "noemail@example.org",
                "preferred_username": "noemail",
            }
        )

        self.assertEqual(user.pk, existing.pk)
        self.assertEqual(KeycloakIdentity.objects.get(user=existing).keycloak_sub, "sub-5")

    def test_falls_back_to_sub_as_username_without_preferred_username(self):
        user = resolve_user({"sub": "sub-6", "email": "no-username@example.org"})
        self.assertEqual(user.username, "sub-6")


# Enough for Keycloak to count as configured; nothing here talks to it.
_KEYCLOAK = {
    **django_settings.PYOBS_AUTH,
    "SERVER_URL": "https://keycloak.example.org",
    "REALM": "pyobs",
    "CLIENT_ID": "pipeline",
    "REDIRECT_URI": "https://pipeline.example.org/accounts/keycloak/callback/",
    "PASSWORD_LOGIN": "",
}


@override_settings(
    PYOBS_AUTH=_KEYCLOAK, ADMIN_USERNAME="test-admin", ADMIN_PASSWORD_HASH=make_password("secret")
)
class PasswordLoginTests(TestCase):
    """Local passwords are off once Keycloak is configured, see pyobs_auth.backends."""

    def setUp(self):
        self.admin = User.objects.create_superuser("test-admin", password="secret")
        self.credentials = {"username": "test-admin", "password": "secret"}

    def assertLoggedIn(self, expected, client=None):
        self.assertEqual("_auth_user_id" in (client or self.client).session, expected)

    def test_login_page_refuses_the_password_and_hides_the_form(self):
        self.client.post("/login/", self.credentials)
        self.assertLoggedIn(False)
        page = self.client.get("/login/")
        self.assertNotContains(page, 'name="password"')
        self.assertContains(page, "emergency_link")

    def test_login_page_accepts_the_password_without_keycloak(self):
        with override_settings(PYOBS_AUTH={**_KEYCLOAK, "SERVER_URL": ""}):
            self.assertContains(self.client.get("/login/"), 'name="password"')
            self.client.post("/login/", self.credentials)
        self.assertLoggedIn(True)

    def test_password_session_ends_when_keycloak_is_configured(self):
        with override_settings(PYOBS_AUTH={**_KEYCLOAK, "SERVER_URL": ""}):
            self.client.post("/login/", self.credentials)
            self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/").status_code, 302)

    def test_emergency_link_logs_in(self):
        out = StringIO()
        call_command("emergency_link", username="test-admin", stdout=out)
        path = "/accounts/keycloak/emergency/" + out.getvalue().split("/emergency/")[1].strip()
        self.client.post(path)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.post(path).status_code, 403)
