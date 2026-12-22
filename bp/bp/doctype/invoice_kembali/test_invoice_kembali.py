"""Invoice Kembali (HT-42) against real submitted invoices of the site.

Plain unittest.TestCase, not IntegrationTestCase: the latter's setup makes
ERPNext test records in the site (dev lessons #67/#69). Every test rolls back,
so the invoices it marks and the IK counter are left as they were.
Run from a bench execute runner, not bench run-tests.
"""

import unittest

import frappe

from bp.bp.doctype.invoice_kembali.invoice_kembali import find_invoice, resolve_invoice


def _tracked_invoices(count):
	return frappe.get_all(
		"Sales Invoice",
		filters={"docstatus": 1, "is_return": 0, "bp_invoice_kembali": 0, "custom_nd_invoice_no": ["is", "not set"]},
		fields=["name", "company"],
		order_by="posting_date desc",
		limit=count,
	)


def _new(invoices, company):
	return frappe.get_doc(
		{
			"doctype": "Invoice Kembali",
			"company": company,
			"invoices": [{"sales_invoice": name} for name in invoices],
		}
	)


class TestInvoiceKembali(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.invoices = _tracked_invoices(2)
		if len(self.invoices) < 2:
			self.skipTest("needs two submitted Sales Invoices not yet returned")
		self.company = self.invoices[0].company

	def tearDown(self):
		frappe.db.rollback()

	def test_submit_marks_and_cancel_clears(self):
		names = [i.name for i in self.invoices]
		doc = _new(names, self.company).insert()
		self.assertTrue(doc.name.startswith("IK-"))
		self.assertEqual(doc.total_invoices, 2)
		self.assertTrue(doc.invoices[0].customer)

		doc.submit()
		for name in names:
			si = frappe.db.get_value(
				"Sales Invoice", name, ["bp_invoice_kembali", "bp_kembali_by", "bp_kembali_ref", "bp_kembali_at"], as_dict=True
			)
			self.assertEqual((si.bp_invoice_kembali, si.bp_kembali_by, si.bp_kembali_ref), (1, "Administrator", doc.name))
			self.assertTrue(si.bp_kembali_at)

		doc.cancel()
		for name in names:
			self.assertEqual(frappe.db.get_value("Sales Invoice", name, ["bp_invoice_kembali", "bp_kembali_ref"]), (0, None))

	def test_already_returned_invoice_is_rejected(self):
		name = self.invoices[0].name
		_new([name], self.company).insert().submit()
		self.assertIn("already returned", resolve_invoice(name)["error"])
		with self.assertRaises(frappe.ValidationError):
			_new([name], self.company).insert()

	def test_duplicate_row_is_rejected(self):
		name = self.invoices[0].name
		with self.assertRaises(frappe.ValidationError):
			_new([name, name], self.company).insert()

	def test_resolve_returns_row_values(self):
		name = self.invoices[0].name
		row = resolve_invoice(f"  {name.lower()} ")
		self.assertEqual(row["sales_invoice"], name)
		self.assertIn("customer_name", row)

	def test_resolve_rejects_untracked_invoices(self):
		self.assertIn("not found", resolve_invoice("NO-SUCH-INVOICE")["error"])
		ret = frappe.db.get_value("Sales Invoice", {"docstatus": 1, "is_return": 1}, "name")
		if ret:
			self.assertIn("return", resolve_invoice(ret)["error"])
		amended = frappe.get_all("Sales Invoice", {"amended_from": ["is", "set"]}, pluck="amended_from")
		cancelled = frappe.db.get_value("Sales Invoice", {"docstatus": 2, "name": ["not in", amended or [""]]}, "name")
		if cancelled:
			self.assertIn("cancelled", resolve_invoice(cancelled)["error"])

	def _amended_pair(self):
		"""(cancelled invoice, its submitted replacement), replacement tracked, not returned, never printed."""
		for new in frappe.get_all(
			"Sales Invoice",
			filters={
				"docstatus": 1,
				"is_return": 0,
				"bp_invoice_kembali": 0,
				"custom_nd_invoice_no": ["is", "not set"],
				"amended_from": ["is", "set"],
			},
			fields=["name", "amended_from", "company"],
		):
			if frappe.db.get_value("Sales Invoice", new.amended_from, "docstatus") == 2:
				frappe.db.delete("BP Invoice Print Log", {"sales_invoice": new.name})  # rolled back
				return new.amended_from, new.name, new.company
		self.skipTest("needs an amended Sales Invoice not yet returned")

	def _log_print(self, name, event_type="Printed"):
		frappe.get_doc(
			{
				"doctype": "BP Invoice Print Log",
				"sales_invoice": name,
				"event_type": event_type,
				"user": "Administrator",
				"timestamp": frappe.utils.now_datetime(),
			}
		).insert(ignore_permissions=True)

	def test_old_paper_counts_for_unprinted_replacement(self):
		old, new, company = self._amended_pair()
		self._log_print(new, "Blocked")  # not a print
		row = resolve_invoice(old, company)
		self.assertEqual((row.get("sales_invoice"), row.get("replaces")), (new, old))
		self.assertNotIn("replaces", resolve_invoice(new, company))

	def test_old_paper_is_rejected_once_replacement_is_printed(self):
		old, new, company = self._amended_pair()
		self._log_print(new)
		self.assertIn("Scan kertas yang baru", resolve_invoice(old, company)["error"])
		self.assertEqual(resolve_invoice(new, company)["sales_invoice"], new)

	def test_old_paper_with_draft_replacement(self):
		old, new, company = self._amended_pair()
		frappe.db.set_value("Sales Invoice", new, "docstatus", 0)
		self.assertIn("belum di-Submit", resolve_invoice(old, company)["error"])

	def test_old_paper_of_returned_replacement(self):
		old, new, company = self._amended_pair()
		_new([new], company).insert().submit()
		self.assertIn("already returned", resolve_invoice(old, company)["error"])

	def test_amended_twice_resolves_to_the_last(self):
		old, middle, company = self._amended_pair()
		last = next(i.name for i in self.invoices if i.name not in (old, middle))
		frappe.db.set_value("Sales Invoice", middle, "docstatus", 2)
		frappe.db.set_value("Sales Invoice", last, "amended_from", middle)
		frappe.db.delete("BP Invoice Print Log", {"sales_invoice": last})
		self.assertEqual(resolve_invoice(old)["sales_invoice"], last)

	def test_cancel_clears_mark_carried_over_by_amend(self):
		_old, new, _company = self._amended_pair()
		name = next(i.name for i in self.invoices if i.name != new)
		doc = _new([name], self.company).insert()
		doc.submit()
		mark = frappe.db.get_value(
			"Sales Invoice", name, ["bp_invoice_kembali", "bp_kembali_at", "bp_kembali_by", "bp_kembali_ref"], as_dict=True
		)
		frappe.db.set_value("Sales Invoice", new, mark)  # what Amend does

		doc.cancel()  # LinkExistsError while `new` still points here
		for si in (name, new):
			self.assertEqual(
				frappe.db.get_value("Sales Invoice", si, ["docstatus", "bp_invoice_kembali", "bp_kembali_ref"]), (1, 0, None)
			)

	def test_find_by_legacy_number(self):
		row = frappe.db.get_value(
			"Sales Invoice",
			{"docstatus": 1, "custom_legacy_no": ["is", "set"]},
			["name", "custom_legacy_no"],
			as_dict=True,
		)
		if not row or frappe.db.exists("Sales Invoice", row.custom_legacy_no):
			self.skipTest("no legacy number that differs from every invoice name")
		self.assertEqual(find_invoice(row.custom_legacy_no), row.name)
