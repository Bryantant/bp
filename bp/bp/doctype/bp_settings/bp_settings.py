import frappe
from frappe import _
from frappe.model.document import Document


class BPSettings(Document):
	def validate(self):
		self.validate_print_lock_formats()
		self.validate_nd6_income_account()

	def validate_nd6_income_account(self):
		account = self.get("nd6_income_account")
		if not account:
			return
		company = frappe.defaults.get_global_default("company")
		currency = frappe.get_cached_value("Company", company, "default_currency") if company else None
		filters = {"name": account, "root_type": "Income", "is_group": 0}
		if company:
			filters.update(company=company, account_currency=currency)
		if not frappe.db.exists("Account", filters):
			frappe.throw(
				_("Income Account Nestle {0} must be an Income ledger (not a group) of {1} in {2}.").format(
					account, company, currency
				)
			)

	def validate_print_lock_formats(self):
		for row in self.get("print_lock_formats") or []:
			doc_type = frappe.db.get_value("Print Format", row.print_format, "doc_type")
			if doc_type != "Sales Invoice":
				frappe.throw(
					_("Row {0}: Print Format {1} is not a Sales Invoice format.").format(
						row.idx, frappe.bold(row.print_format)
					)
				)
