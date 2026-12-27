"""Company and territory limits for our own SQL, from the user's User Permissions.

Reports and pages that read tables directly skip Frappe's permission query, so they must
apply these limits themselves. A user without such User Permissions is not limited.
"""

import erpnext
import frappe
from frappe import _
from frappe.core.doctype.user_permission.user_permission import get_user_permissions
from frappe.permissions import get_allowed_docs_for_doctype


def allowed_docs(allow, doctype):
	"""Names of ``allow`` the user is limited to in ``doctype``; an empty list means no limit."""
	return get_allowed_docs_for_doctype(get_user_permissions(frappe.session.user).get(allow) or [], doctype)


def check_company(company, doctype):
	"""Refuse a company outside the user's limit."""
	allowed = allowed_docs("Company", doctype)
	if company and allowed and company not in allowed:
		frappe.throw(_("You do not have access to company {0}.").format(company), frappe.PermissionError)


def resolve_company(company, doctype):
	"""The chosen company when allowed; without a choice the user's default company."""
	if company:
		check_company(company, doctype)
		return company
	allowed = allowed_docs("Company", doctype)
	company = erpnext.get_default_company()
	if allowed and company not in allowed:
		company = allowed[0]
	if not company:
		frappe.throw(_("No default company is configured. Set one in Global Defaults."))
	return company
