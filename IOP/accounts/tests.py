from django.test import TestCase
from django.urls import reverse

from .models import User


class AccountFoundationTests(TestCase):
	def test_homepage_is_public(self):
		response = self.client.get(reverse('home'))
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'Make good work')

	def test_dashboard_requires_login(self):
		response = self.client.get(reverse('dashboard'))
		self.assertRedirects(response, f"{reverse('login')}?next={reverse('dashboard')}")

	def test_email_is_the_login_identifier(self):
		user = User.objects.create_user(email='intern@example.com', password='strong-test-pass-92')
		self.assertEqual(user.get_username(), 'intern@example.com')
		self.assertTrue(self.client.login(username='intern@example.com', password='strong-test-pass-92'))
		response = self.client.get(reverse('dashboard'))
		self.assertEqual(response.status_code, 200)
