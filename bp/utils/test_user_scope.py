from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from bp.utils import user_scope


class TestUserScope(UnitTestCase):
	def _limit(self, *companies):
		perms = {"Company": [frappe._dict(doc=c, applicable_for=None) for c in companies]}
		return patch.object(user_scope, "get_user_permissions", return_value=perms)

	def _default(self, company):
		return patch.object(user_scope.erpnext, "get_default_company", return_value=company)

	def test_user_without_limit(self):
		with self._limit(), self._default("A"):
			self.assertEqual(user_scope.resolve_company("B", "Sales Invoice"), "B")
			self.assertEqual(user_scope.resolve_company(None, "Sales Invoice"), "A")

	def test_limited_user_cannot_pick_another_company(self):
		with self._limit("B", "C"), self._default("C"):
			self.assertEqual(user_scope.resolve_company("B", "Sales Invoice"), "B")
			self.assertEqual(user_scope.resolve_company(None, "Sales Invoice"), "C")
			self.assertRaises(frappe.PermissionError, user_scope.resolve_company, "A", "Sales Invoice")

	def test_default_outside_the_limit_is_not_used(self):
		with self._limit("B"), self._default("A"):
			self.assertEqual(user_scope.resolve_company(None, "Sales Invoice"), "B")

	def test_limit_for_another_doctype_does_not_count(self):
		perms = {"Company": [frappe._dict(doc="B", applicable_for="Stock Entry")]}
		with patch.object(user_scope, "get_user_permissions", return_value=perms):
			self.assertEqual(user_scope.allowed_docs("Company", "Sales Invoice"), [])
